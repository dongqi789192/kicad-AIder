"""后台 LLM 工作线程（流式响应 + 代理工具循环）。

工作线程只负责网络请求与消息组织；所有界面更新与 pcbnew/wx 工具执行都通过
回调回到 UI 线程（面板用 ``wx.CallAfter`` 包装回调，工具通过 ``run_on_ui_thread`` 执行）。
"""

from __future__ import annotations

import json
import logging
import threading
import time

from ..config import get_config
from ..core.loop_control import resolve_turn_outcome, should_continue_loop
from ..llm.client import LLMError, create_client, should_strip_thinking

logger = logging.getLogger(__name__)


class ChatWorker(threading.Thread):
    """一次用户消息触发的后台对话线程。"""

    def __init__(
        self,
        conversation,
        system_prompt: str,
        *,
        registry=None,
        filter_names: set[str] | None = None,
        strip_images: bool = False,
        max_tool_turns: int | None = None,
        on_token=None,
        on_thinking=None,
        on_tool_start=None,
        on_tool_end=None,
        on_finished=None,
        on_error=None,
        execute_tool=None,
    ):
        super().__init__(daemon=True)
        self.conversation = conversation
        self.work = conversation.fork_for_turn()
        self.system_prompt = system_prompt
        self.registry = registry
        self.filter_names = filter_names
        self.strip_images = strip_images
        self.max_tool_turns = (
            max_tool_turns if max_tool_turns is not None else get_config().max_tool_turns
        )
        self.on_token = on_token
        self.on_thinking = on_thinking
        self.on_tool_start = on_tool_start
        self.on_tool_end = on_tool_end
        self.on_finished = on_finished
        self.on_error = on_error
        self.execute_tool = execute_tool
        self._cancelled = threading.Event()
        self.full_response = ""
        self.tool_rounds: list[dict] = []
        self.response_truncated = False

    def cancel(self):
        self._cancelled.set()

    @property
    def cancelled(self) -> bool:
        return self._cancelled.is_set()

    def _emit(self, callback, *args):
        if callback is not None:
            try:
                callback(*args)
            except Exception:
                logger.exception("worker 回调失败")

    def run(self):
        try:
            cfg = get_config()
            client = create_client(cfg)
            if self.registry is not None:
                self._tool_loop(client, cfg)
            else:
                self._simple_stream(client, cfg)
        except LLMError as exc:
            self._emit(self.on_error, str(exc))
        except Exception as exc:  # 未预期错误也返回给界面
            logger.exception("对话线程异常")
            self._emit(self.on_error, f"{type(exc).__name__}: {exc}")

    def _render_messages(self, client, cfg) -> list[dict]:
        return self.work.get_messages_for_api(
            api_style=client.api_style,
            strip_images=self.strip_images,
            strip_thinking=should_strip_thinking(client.model, cfg.strip_thinking_history),
        )

    def _tools_schema(self, client):
        if self.registry is None:
            return None
        if client.api_style == "anthropic":
            return self.registry.to_anthropic_schema(self.filter_names)
        return self.registry.to_openai_schema(self.filter_names)

    def _simple_stream(self, client, cfg):
        messages = self._render_messages(client, cfg)
        tools = self._tools_schema(client)
        try:
            for event in client.stream_with_tools(
                messages, system=self.system_prompt, tools=tools
            ):
                if self.cancelled:
                    break
                if event.type == "text_delta":
                    self.full_response += event.text
                    self._emit(self.on_token, event.text)
                elif event.type == "thinking_delta":
                    self._emit(self.on_thinking, event.text)
                elif event.type == "done":
                    break
        except Exception:
            if not self.cancelled:
                raise
        if self.cancelled:
            self.full_response += "\n\n_⏹ 已被用户停止_"
        self.response_truncated = client.response_truncated
        self._emit(self.on_finished, self.full_response, self.tool_rounds, self.response_truncated)

    def _tool_loop(self, client, cfg):
        turn = 0
        while should_continue_loop(self.max_tool_turns, turn, self.cancelled):
            text_parts: list[str] = []
            thinking_parts: list[str] = []
            tool_calls = []
            messages = self._render_messages(client, cfg)
            tools = self._tools_schema(client)
            try:
                for event in client.stream_with_tools(
                    messages, system=self.system_prompt, tools=tools
                ):
                    if self.cancelled:
                        break
                    if event.type == "text_delta":
                        text_parts.append(event.text)
                        self.full_response += event.text
                        self._emit(self.on_token, event.text)
                    elif event.type == "thinking_delta":
                        thinking_parts.append(event.text)
                        self._emit(self.on_thinking, event.text)
                    elif event.type == "tool_call_start" and event.tool_call:
                        self._emit(self.on_tool_start, event.tool_call.name, event.tool_call.id)
                    elif event.type == "tool_call_end" and event.tool_call:
                        tool_calls.append(event.tool_call)
                    elif event.type == "done":
                        break
            except Exception:
                if not self.cancelled:
                    raise

            turn_text = "".join(text_parts)
            turn_thinking = "".join(thinking_parts)
            outcome = resolve_turn_outcome(
                client.response_truncated, tool_calls, self.cancelled
            )
            if outcome in ("stopped", "truncated", "done"):
                if turn_text or turn_thinking:
                    self.tool_rounds.append(
                        {
                            "assistant_text": turn_text,
                            "reasoning": turn_thinking,
                            "tool_calls": [],
                            "results": [],
                            "images": [],
                        }
                    )
                if outcome == "stopped":
                    self.full_response += "\n\n_⏹ 已被用户停止_"
                    self._emit(self.on_finished, self.full_response, self.tool_rounds, False)
                elif outcome == "truncated":
                    self.response_truncated = True
                    self._emit(self.on_finished, self.full_response, self.tool_rounds, True)
                else:
                    self._emit(self.on_finished, self.full_response, self.tool_rounds, False)
                return

            tc_dicts = [
                {"id": tc.id, "name": tc.name, "arguments": tc.arguments} for tc in tool_calls
            ]
            self.work.add_assistant_message(
                turn_text,
                tool_calls=tc_dicts,
                reasoning_content=turn_thinking or None,
            )

            round_record = {
                "assistant_text": turn_text,
                "reasoning": turn_thinking,
                "tool_calls": tc_dicts,
                "results": [],
                "images": [],
            }
            for tc in tool_calls:
                if self.cancelled:
                    break
                t0 = time.time()
                try:
                    if self.execute_tool is not None:
                        result = self.execute_tool(tc.name, tc.arguments)
                    elif self.registry is not None:
                        tr = self.registry.execute(tc.name, tc.arguments)
                        result = {
                            "success": tr.success,
                            "output": tr.output,
                            "error": tr.error,
                            "images": tr.images,
                        }
                    else:
                        result = {"success": False, "output": "", "error": "没有工具执行器"}
                except Exception as exc:
                    result = {"success": False, "output": "", "error": str(exc)}
                elapsed = time.time() - t0
                success = bool(result.get("success"))
                output = result.get("output", "") or ""
                error = result.get("error", "") or ""
                result_text = output if success else f"Error: {error}"
                self._emit(self.on_tool_end, tc.name, tc.id, success, result_text, elapsed)
                self.work.add_tool_result(tc.id, result_text)
                round_record["results"].append(
                    {"tool_call_id": tc.id, "content": result_text}
                )
                images = result.get("images") or []
                if images:
                    # 把工具返回的图片（如截图）作为下一条用户消息的视觉块
                    blocks = [{"type": "text", "text": f"[工具 {tc.name} 返回的图片]"}]
                    for image in images:
                        blocks.append(
                            {
                                "type": "image",
                                "source": "base64",
                                "media_type": image.get("mimeType", "image/png"),
                                "data": image.get("data", ""),
                            }
                        )
                    self.work.add_user_message("", images=blocks[1:])
                    round_record["images"].append(
                        {"text": f"[工具 {tc.name} 返回的图片]", "images": blocks[1:]}
                    )
            self.tool_rounds.append(round_record)
            turn += 1

        if self.cancelled:
            self.full_response += "\n\n_⏹ 已被用户停止_"
        else:
            limit_msg = f"\n\n[已达到最大工具调用轮数 {self.max_tool_turns}]"
            self.full_response += limit_msg
            self._emit(self.on_token, limit_msg)
        self._emit(self.on_finished, self.full_response, self.tool_rounds, False)


def compact_conversation(conversation, client=None) -> str | None:
    """调用 LLM 对较早消息生成摘要并压缩会话；返回摘要文本。"""
    from ..core.conversation import Conversation

    if client is None:
        client = create_client()
    transcript = []
    for msg in conversation.messages:
        role = msg.get("role")
        content = msg.get("content")
        if isinstance(content, list):
            content = "\n".join(
                b.get("text", "[图片]") for b in content if isinstance(b, dict)
            )
        if role == "tool_result":
            transcript.append(f"[工具结果] {content}")
        elif role == "assistant" and msg.get("tool_calls"):
            names = ", ".join(tc.get("name", "?") for tc in msg["tool_calls"])
            transcript.append(f"[助手调用工具 {names}] {content or ''}")
        else:
            transcript.append(f"[{role}] {content}")
    text = "\n".join(transcript)[-24000:]
    prompt = (
        "请把下面的 KiCad AI 对话压缩成简洁的中文摘要，保留关键设计决策、"
        "已完成的修改、坐标/网络/位号等重要信息与未完成事项：\n\n" + text
    )
    summary = client.send([{"role": "user", "content": prompt}], system="你是对话摘要助手。")
    if summary:
        conversation.compact(summary)
    return summary
