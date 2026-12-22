"""LLM 客户端：仅使用 Python 标准库，支持流式 SSE、工具调用与图片输入。

支持两类 API：
- ``openai``：OpenAI 兼容的 ``/chat/completions``（Ollama、LM Studio、llama.cpp、
  vLLM、OpenAI、DeepSeek、通义、OpenRouter 等）；
- ``anthropic``：Anthropic 原生 ``/v1/messages``。

消息体由 ``core.conversation.Conversation.get_messages_for_api()`` 预先转换成对应
API 的格式。
"""

from __future__ import annotations

import json
import logging
import random
import re
import ssl
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Generator

from ..utils.secret_source import SecretSourceError, resolve_secret
from .providers import get_api_style

logger = logging.getLogger(__name__)

ANTHROPIC_API_VERSION = "2023-06-01"

try:
    import ssl as _ssl  # noqa: F401

    _HAS_SSL = True
except ImportError:  # pragma: no cover
    _HAS_SSL = False


@dataclass
class ToolCall:
    """LLM 请求调用的一次工具。"""

    id: str
    name: str
    arguments: dict = field(default_factory=dict)


@dataclass
class LLMResponse:
    """非流式响应。"""

    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    stop_reason: str = "end_turn"


@dataclass
class LLMStreamEvent:
    """流式响应中的一个事件。"""

    type: str  # text_delta / thinking_delta / tool_call_start / tool_call_delta / tool_call_end / done
    text: str = ""
    tool_call: ToolCall | None = None
    argument_delta: str = ""


class LLMError(Exception):
    """LLM 通信错误。

    ``kind``: ``"unreachable"``（网络/超时/5xx/429）或 ``"config"``（4xx/配置错误）。
    """

    def __init__(self, message: str, status=None, kind: str = "config"):
        super().__init__(message)
        self.status = status
        self.kind = kind


def _omits_parameter(value) -> bool:
    return value is None or value == ""


def _generate_probe_image() -> tuple[int, bytes]:
    """生成一张带随机三位数字的小 PNG，用于视觉能力探测。"""
    number = random.randint(100, 999)
    try:
        import wx

        app = wx.App.GetInstance()
        if app is None:
            raise RuntimeError("no wx app")
        bmp = wx.Bitmap(128, 64)
        dc = wx.MemoryDC(bmp)
        dc.SetBackground(wx.Brush(wx.WHITE))
        dc.Clear()
        dc.SetTextForeground(wx.BLACK)
        font = wx.Font(32, wx.FONTFAMILY_SWISS, wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_BOLD)
        dc.SetFont(font)
        text = str(number)
        tw, th = dc.GetTextExtent(text)
        dc.DrawText(text, (128 - tw) // 2, (64 - th) // 2)
        dc.SelectObject(wx.NullBitmap)
        img = bmp.ConvertToImage()
        import os
        import tempfile

        fd, path = tempfile.mkstemp(suffix=".png")
        os.close(fd)
        try:
            img.SaveFile(path, wx.BITMAP_TYPE_PNG)
            with open(path, "rb") as f:
                return number, f.read()
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass
    except Exception:
        # 无 wx 时退化为最小 1x1 白色 PNG
        import struct
        import zlib

        def _chunk(kind: bytes, data: bytes) -> bytes:
            crc = zlib.crc32(kind + data) & 0xFFFFFFFF
            return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", crc)

        ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
        raw = zlib.compress(b"\x00\xff\xff\xff")
        return number, (
            b"\x89PNG\r\n\x1a\n"
            + _chunk(b"IHDR", ihdr)
            + _chunk(b"IDAT", raw)
            + _chunk(b"IEND", b"")
        )


class LLMClient:
    """多供应商统一客户端。"""

    _MAX_RETRIES = 3
    _BASE_BACKOFF = 1.5

    def __init__(
        self,
        provider_name: str,
        base_url: str,
        api_key: str,
        model: str,
        max_tokens: int = 4096,
        temperature: float = 0.3,
        thinking: str = "off",
        model_params: dict | None = None,
        context_window: int = 0,
    ):
        self.provider_name = provider_name
        self.base_url = (base_url or "").rstrip("/")
        self.api_key = api_key or ""
        self.model = model
        self.max_tokens = max_tokens
        self.temperature = temperature
        self.thinking = thinking or "off"
        self.model_params = dict(model_params or {})
        self.api_style = get_api_style(provider_name)
        self.context_window = context_window
        self.response_truncated = False
        self.last_usage = None

        if _HAS_SSL:
            try:
                self._ssl_ctx = ssl.create_default_context()
            except Exception:  # pragma: no cover
                self._ssl_ctx = ssl._create_unverified_context()
        else:
            self._ssl_ctx = None

    # ── 密钥解析 ────────────────────────────────────────────────

    def _resolve_api_key(self) -> str:
        if not self.api_key:
            return ""
        try:
            return resolve_secret(self.api_key)
        except SecretSourceError as exc:
            logger.error("API key: %s", exc)
            return ""

    # ── 公开接口 ────────────────────────────────────────────────

    def send(self, messages: list[dict], system: str = "") -> str:
        """非流式请求，返回完整文本。"""
        if self.api_style == "anthropic":
            return self._send_anthropic(messages, system)
        return self._send_openai(messages, system)

    def send_with_tools(
        self, messages: list[dict], system: str = "", tools: list[dict] | None = None
    ) -> LLMResponse:
        self.response_truncated = False
        if self.api_style == "anthropic":
            return self._send_anthropic_tools(messages, system, tools)
        return self._send_openai_tools(messages, system, tools)

    def stream_with_tools(
        self, messages: list[dict], system: str = "", tools: list[dict] | None = None
    ) -> Generator[LLMStreamEvent, None, None]:
        self.response_truncated = False
        if self.api_style == "anthropic":
            yield from self._stream_anthropic_tools(messages, system, tools)
        else:
            yield from self._stream_openai_tools(messages, system, tools)

    def test_connection(self) -> str:
        """发送一条最小请求验证连通性。"""
        return self.send(
            [{"role": "user", "content": "Say 'hello' in one word."}],
            system="Respond briefly.",
        )

    # ── 能力探测 ────────────────────────────────────────────────

    def _root_url(self) -> str:
        return self.base_url[:-3] if self.base_url.endswith("/v1") else self.base_url

    def _ollama_capabilities(self) -> set[str] | None:
        """查询 Ollama ``/api/show`` 返回的 capabilities 集合。"""
        if self.provider_name != "ollama":
            return None
        if hasattr(self, "_ollama_caps_cache"):
            return self._ollama_caps_cache
        url = f"{self._root_url()}/api/show"
        try:
            data = self._http_post(
                url, {"Content-Type": "application/json"}, {"model": self.model}
            )
        except Exception:
            self._ollama_caps_cache = None
            return None
        caps = data.get("capabilities")
        result = {str(c).lower() for c in caps} if isinstance(caps, list) else None
        self._ollama_caps_cache = result
        return result

    def detect_capabilities(self) -> dict:
        """探测当前模型的视觉 / 工具能力。

        返回 ``{"vision": bool|None, "tools": bool|None, "context": int|None}``，
        无法判断的字段为 ``None``。
        """
        result: dict = {"vision": None, "tools": None, "context": None}
        caps = self._ollama_capabilities()
        if caps is not None:
            result["vision"] = "vision" in caps
            result["tools"] = "tools" in caps
            return result
        if self.provider_name == "lmstudio":
            try:
                data = self._http_get_json(f"{self._root_url()}/api/v0/models", {})
                for item in data.get("data") or []:
                    if item.get("id") == self.model:
                        model_type = str(item.get("type", "")).lower()
                        if model_type:
                            result["vision"] = model_type in ("vlm", "vision")
                        ctx = item.get("max_context_length")
                        if isinstance(ctx, int):
                            result["context"] = ctx
                        break
            except Exception:
                pass
        return result

    def vision_probe(self) -> bool:
        """发送一张带数字的图片，检查模型能否读出数字。"""
        number, png = _generate_probe_image()
        import base64

        b64 = base64.b64encode(png).decode("ascii")
        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "What number is shown in this image? Reply with only the number."},
                ],
            }
        ]
        if self.api_style == "anthropic":
            messages[0]["content"].append(
                {
                    "type": "image",
                    "source": {"type": "base64", "media_type": "image/png", "data": b64},
                }
            )
        else:
            messages[0]["content"].append(
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}}
            )
        try:
            reply = self.send(messages, system="Answer with only the number.")
            return str(number) in (reply or "")
        except Exception:
            return False

    # ── OpenAI 兼容 API ─────────────────────────────────────────

    def _openai_url(self) -> str:
        return f"{self.base_url}/chat/completions"

    def _openai_headers(self) -> dict:
        headers = {
            "Content-Type": "application/json",
            "User-Agent": "KiCad-AI",
        }
        key = self._resolve_api_key()
        if key:
            headers["Authorization"] = f"Bearer {key}"
        return headers

    def _openai_body(
        self, messages: list[dict], system: str, stream: bool, tools: list[dict] | None = None
    ) -> dict:
        msgs = []
        if system:
            sys_content = system
            # Ollama 的思考开关标签（不支持时会被当作普通文本忽略）
            if self.provider_name == "ollama":
                if self.thinking == "off":
                    sys_content += "\n/no_think"
                elif self.thinking == "on":
                    sys_content += "\n/think"
            msgs.append({"role": "system", "content": sys_content})
        msgs.extend(messages)

        body = {
            "model": self.model,
            "messages": msgs,
            "stream": stream,
            "max_tokens": self.max_tokens,
        }
        temperature = self.model_params.get("temperature", self.temperature)
        if not _omits_parameter(temperature):
            body["temperature"] = temperature

        reserved = {"model", "messages", "stream", "max_tokens", "temperature", "tools", "tool_choice"}
        for key, value in self.model_params.items():
            if key not in reserved:
                body[key] = value

        if tools:
            body["tools"] = tools
            body["tool_choice"] = "auto"

        if self.thinking in ("on", "extended") and not tools and self.provider_name == "openai":
            body["reasoning_effort"] = "medium" if self.thinking == "on" else "high"

        # OpenAI o 系列 / GPT-5+ 使用 max_completion_tokens 且不接受 temperature
        model = (self.model or "").lower()
        gpt = re.match(r"^gpt-(\d+)(?:[.-]|$)", model)
        reasoning_model = bool(re.match(r"^o\d+(?:-|$)", model)) or (
            gpt is not None and int(gpt.group(1)) >= 5
        )
        if self.provider_name == "openai" and reasoning_model:
            body.pop("temperature", None)
            if "max_tokens" in body:
                body["max_completion_tokens"] = body.pop("max_tokens")
        if "max_completion_tokens" in body:
            body.pop("max_tokens", None)
        return body

    def _send_openai(self, messages: list[dict], system: str) -> str:
        body = self._openai_body(messages, system, stream=False)
        data = self._http_post(self._openai_url(), self._openai_headers(), body)
        try:
            return data["choices"][0]["message"].get("content") or ""
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError(f"响应格式异常: {exc}\n{json.dumps(data, indent=2)[:2000]}")

    def _send_openai_tools(
        self, messages: list[dict], system: str, tools: list[dict] | None
    ) -> LLMResponse:
        body = self._openai_body(messages, system, stream=False, tools=tools)
        data = self._http_post(self._openai_url(), self._openai_headers(), body)
        try:
            choice = data["choices"][0]
            msg = choice["message"]
            text = msg.get("content") or ""
            finish = choice.get("finish_reason", "stop")
            tool_calls = []
            for tc in msg.get("tool_calls") or []:
                args = tc["function"].get("arguments", "{}")
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except json.JSONDecodeError:
                        args = {}
                tool_calls.append(
                    ToolCall(id=tc.get("id", ""), name=tc["function"]["name"], arguments=args)
                )
            if finish == "length":
                self.response_truncated = True
            stop_reason = "tool_use" if (finish == "tool_calls" or tool_calls) else "end_turn"
            return LLMResponse(text=text, tool_calls=tool_calls, stop_reason=stop_reason)
        except (KeyError, IndexError, TypeError, AttributeError) as exc:
            raise LLMError(f"响应格式异常: {exc}\n{json.dumps(data, indent=2)[:2000]}")

    def _stream_openai_tools(
        self, messages: list[dict], system: str, tools: list[dict] | None
    ) -> Generator[LLMStreamEvent, None, None]:
        body = self._openai_body(messages, system, stream=True, tools=tools)
        pending: dict[int, dict] = {}
        stream = self._http_stream(self._openai_url(), self._openai_headers(), body)
        for chunk in stream:
            try:
                error = chunk.get("error")
                if error:
                    raise LLMError(f"流式错误: {error}")
                choices = chunk.get("choices") or []
                if not choices:
                    continue
                choice = choices[0]
                delta = choice.get("delta") or {}
                finish = choice.get("finish_reason")

                reasoning = delta.get("reasoning_content") or delta.get("reasoning")
                if reasoning:
                    yield LLMStreamEvent(type="thinking_delta", text=reasoning)

                content = delta.get("content")
                if content:
                    yield LLMStreamEvent(type="text_delta", text=content)

                for tc_delta in delta.get("tool_calls") or []:
                    idx = tc_delta.get("index", 0)
                    if idx not in pending:
                        pending[idx] = {"id": "", "name": "", "arguments_json": ""}
                    pt = pending[idx]
                    if tc_delta.get("id"):
                        pt["id"] = tc_delta["id"]
                    func = tc_delta.get("function") or {}
                    if func.get("name"):
                        pt["name"] = func["name"]
                        yield LLMStreamEvent(
                            type="tool_call_start",
                            tool_call=ToolCall(id=pt["id"], name=pt["name"], arguments={}),
                        )
                    arg_chunk = func.get("arguments", "")
                    if arg_chunk:
                        pt["arguments_json"] += arg_chunk
                        yield LLMStreamEvent(type="tool_call_delta", argument_delta=arg_chunk)

                if finish == "length":
                    self.response_truncated = True
                    yield LLMStreamEvent(type="done")
                    return

                if finish in ("tool_calls", "stop"):
                    if pending:
                        for _idx, pt in sorted(pending.items()):
                            try:
                                args = json.loads(pt["arguments_json"]) if pt["arguments_json"] else {}
                            except json.JSONDecodeError:
                                args = {}
                            yield LLMStreamEvent(
                                type="tool_call_end",
                                tool_call=ToolCall(id=pt["id"], name=pt["name"], arguments=args),
                            )
                    yield LLMStreamEvent(type="done")
                    return
            except (KeyError, IndexError):
                continue
        yield LLMStreamEvent(type="done")

    # ── Anthropic API ───────────────────────────────────────────

    def _anthropic_url(self) -> str:
        if self.base_url.endswith("/v1"):
            return f"{self.base_url}/messages"
        return f"{self.base_url}/v1/messages"

    def _anthropic_headers(self) -> dict:
        return {
            "Content-Type": "application/json",
            "User-Agent": "KiCad-AI",
            "x-api-key": self._resolve_api_key(),
            "anthropic-version": ANTHROPIC_API_VERSION,
        }

    def _anthropic_body(
        self, messages: list[dict], system: str, stream: bool, tools: list[dict] | None = None
    ) -> dict:
        body = {
            "model": self.model,
            "messages": messages,
            "max_tokens": self.max_tokens,
            "stream": stream,
        }
        temperature = self.model_params.get("temperature", self.temperature)
        if not _omits_parameter(temperature):
            body["temperature"] = temperature
        if self.thinking in ("on", "extended"):
            budget = 4096 if self.thinking == "on" else 16384
            body["temperature"] = 1
            body["thinking"] = {"type": "enabled", "budget_tokens": budget}
        if system:
            body["system"] = system
        if tools:
            body["tools"] = tools
        return body

    def _send_anthropic(self, messages: list[dict], system: str) -> str:
        body = self._anthropic_body(messages, system, stream=False)
        data = self._http_post(self._anthropic_url(), self._anthropic_headers(), body)
        try:
            return "".join(
                block.get("text", "")
                for block in (data.get("content") or [])
                if block.get("type") == "text"
            )
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError(f"响应格式异常: {exc}")

    def _send_anthropic_tools(
        self, messages: list[dict], system: str, tools: list[dict] | None
    ) -> LLMResponse:
        body = self._anthropic_body(messages, system, stream=False, tools=tools)
        data = self._http_post(self._anthropic_url(), self._anthropic_headers(), body)
        try:
            text = ""
            tool_calls = []
            for block in data.get("content") or []:
                if block.get("type") == "text":
                    text += block.get("text", "")
                elif block.get("type") == "tool_use":
                    tool_calls.append(
                        ToolCall(
                            id=block.get("id", ""),
                            name=block.get("name", ""),
                            arguments=block.get("input") or {},
                        )
                    )
            stop_reason = data.get("stop_reason") or "end_turn"
            if stop_reason == "max_tokens":
                self.response_truncated = True
            return LLMResponse(text=text, tool_calls=tool_calls, stop_reason=stop_reason)
        except (KeyError, IndexError, TypeError, AttributeError) as exc:
            raise LLMError(f"响应格式异常: {exc}")

    def _stream_anthropic_tools(
        self, messages: list[dict], system: str, tools: list[dict] | None
    ) -> Generator[LLMStreamEvent, None, None]:
        body = self._anthropic_body(messages, system, stream=True, tools=tools)
        current_id = ""
        current_name = ""
        current_json = ""
        for chunk in self._http_stream(self._anthropic_url(), self._anthropic_headers(), body):
            event_type = chunk.get("type") or ""
            if event_type == "error":
                raise LLMError(f"流式错误: {chunk.get('error')}")
            if event_type == "content_block_start":
                block = chunk.get("content_block") or {}
                if block.get("type") == "tool_use":
                    current_id = block.get("id", "")
                    current_name = block.get("name", "")
                    current_json = ""
                    yield LLMStreamEvent(
                        type="tool_call_start",
                        tool_call=ToolCall(id=current_id, name=current_name, arguments={}),
                    )
            elif event_type == "content_block_delta":
                delta = chunk.get("delta") or {}
                dtype = delta.get("type")
                if dtype == "text_delta":
                    text = delta.get("text", "")
                    if text:
                        yield LLMStreamEvent(type="text_delta", text=text)
                elif dtype == "thinking_delta":
                    text = delta.get("thinking", "")
                    if text:
                        yield LLMStreamEvent(type="thinking_delta", text=text)
                elif dtype == "input_json_delta":
                    chunk_json = delta.get("partial_json", "")
                    if chunk_json:
                        current_json += chunk_json
                        yield LLMStreamEvent(type="tool_call_delta", argument_delta=chunk_json)
            elif event_type == "content_block_stop":
                if current_name:
                    try:
                        args = json.loads(current_json) if current_json else {}
                    except json.JSONDecodeError:
                        args = {}
                    yield LLMStreamEvent(
                        type="tool_call_end",
                        tool_call=ToolCall(id=current_id, name=current_name, arguments=args),
                    )
                    current_id = current_name = current_json = ""
            elif event_type == "message_delta":
                delta = chunk.get("delta") or {}
                if delta.get("stop_reason") == "max_tokens":
                    self.response_truncated = True
            elif event_type == "message_stop":
                yield LLMStreamEvent(type="done")
                return
        yield LLMStreamEvent(type="done")

    # ── HTTP 辅助 ───────────────────────────────────────────────

    def _check_ssl(self, url: str) -> None:
        if url.startswith("https") and not _HAS_SSL:
            raise LLMError("HTTPS 不可用（缺少 Python ssl 模块），请使用本地 HTTP 模型。")

    def _get_retry_delay(self, error: urllib.error.HTTPError, attempt: int) -> float:
        retry_after = error.headers.get("Retry-After") if error.headers else None
        if retry_after:
            try:
                return max(float(retry_after), 1.0)
            except ValueError:
                pass
        return self._BASE_BACKOFF * (2**attempt) + random.uniform(0, 1)

    def _http_post(self, url: str, headers: dict, body: dict) -> dict:
        self._check_ssl(url)
        payload = json.dumps(body).encode("utf-8")
        timeout = 300 if self.provider_name in ("ollama", "lmstudio", "llamacpp", "vllm") else 120
        ctx = self._ssl_ctx if url.startswith("https") else None
        for attempt in range(self._MAX_RETRIES + 1):
            req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
            try:
                with urllib.request.urlopen(req, context=ctx, timeout=timeout) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                if exc.code == 429 and attempt < self._MAX_RETRIES:
                    time.sleep(self._get_retry_delay(exc, attempt))
                    continue
                raise self._classify_error(exc)
            except Exception as exc:
                raise self._classify_error(exc)
        raise LLMError("请求失败：重试次数已用尽", kind="unreachable")

    def _http_get_json(self, url: str, headers: dict) -> dict:
        ctx = self._ssl_ctx if url.startswith("https") else None
        req = urllib.request.Request(url, headers=headers or {"User-Agent": "KiCad-AI"})
        try:
            with urllib.request.urlopen(req, context=ctx, timeout=10) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            raise self._classify_error(exc)

    def _http_stream(
        self, url: str, headers: dict, body: dict
    ) -> Generator[dict, None, None]:
        self._check_ssl(url)
        payload = json.dumps(body).encode("utf-8")
        timeout = 300 if self.provider_name in ("ollama", "lmstudio", "llamacpp", "vllm") else 120
        ctx = self._ssl_ctx if url.startswith("https") else None
        resp = None
        for attempt in range(self._MAX_RETRIES + 1):
            req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
            try:
                resp = urllib.request.urlopen(req, context=ctx, timeout=timeout)
                break
            except urllib.error.HTTPError as exc:
                if exc.code == 429 and attempt < self._MAX_RETRIES:
                    time.sleep(self._get_retry_delay(exc, attempt))
                    continue
                raise self._classify_error(exc)
            except Exception as exc:
                raise self._classify_error(exc)
        if resp is None:
            raise LLMError("请求失败", kind="unreachable")
        try:
            buffer = ""
            for raw_line in resp:
                try:
                    line = raw_line.decode("utf-8")
                except UnicodeDecodeError:
                    continue
                buffer += line
                while "\n" in buffer:
                    text_line, buffer = buffer.split("\n", 1)
                    text_line = text_line.strip()
                    if not text_line or text_line.startswith(":"):
                        continue
                    if text_line == "data: [DONE]":
                        return
                    if text_line.startswith("event:"):
                        continue
                    if text_line.startswith("data: "):
                        try:
                            yield json.loads(text_line[6:])
                        except json.JSONDecodeError:
                            continue
        except OSError as exc:
            raise LLMError(f"请求中断: {exc}", kind="unreachable") from exc
        finally:
            try:
                resp.close()
            except Exception:
                pass

    @staticmethod
    def _classify_error(exc: Exception) -> LLMError:
        if isinstance(exc, urllib.error.HTTPError):
            body = ""
            try:
                body = exc.read().decode("utf-8", errors="replace")
            except Exception:
                pass
            return LLMError(
                f"HTTP {exc.code}: {exc.reason}\n{body}",
                status=exc.code,
                kind="unreachable" if exc.code >= 500 or exc.code == 429 else "config",
            )
        if isinstance(exc, urllib.error.URLError):
            return LLMError(f"连接失败: {exc.reason}", kind="unreachable")
        return LLMError(
            f"请求失败: {exc}",
            kind="unreachable" if isinstance(exc, OSError) else "config",
        )


def should_strip_thinking(model: str, override: bool | None = None) -> bool:
    """是否应从历史中移除 thinking 内容（部分模型拒绝历史里的 thinking）。"""
    if override is not None:
        return override
    return (model or "").lower().startswith("gemma")


def create_client(cfg=None, profile: str | None = None, **overrides) -> LLMClient:
    """根据配置创建客户端；``profile`` 可指定档案标签。"""
    from ..config import get_config, context_window_for

    if cfg is None:
        cfg = get_config()
    chosen = cfg.profiles[profile] if profile in cfg.profiles else cfg.provider
    params = dict(chosen.params)
    max_tokens = overrides.get("max_tokens") or cfg.max_tokens
    temperature = overrides.get("temperature")
    if temperature is None:
        temperature = cfg.temperature
    thinking = overrides.get("thinking")
    if thinking is None:
        thinking = chosen.thinking if chosen.thinking is not None else cfg.thinking
    return LLMClient(
        provider_name=chosen.name,
        base_url=chosen.base_url,
        api_key=chosen.api_key or cfg.provider_keys.get(chosen.name, ""),
        model=chosen.model,
        max_tokens=max_tokens,
        temperature=temperature,
        thinking=thinking,
        model_params=params,
        context_window=context_window_for(cfg, chosen),
    )
