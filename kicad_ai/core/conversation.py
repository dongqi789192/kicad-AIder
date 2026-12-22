"""会话历史管理：保存、恢复、上下文窗口裁剪、压缩与 API 格式转换。

内部消息格式（与供应商无关）：
  - 用户:   {"role": "user", "content": "..." 或 [text/image blocks]}
  - 助手:   {"role": "assistant", "content": "...", "tool_calls": [...]}
  - 工具:   {"role": "tool_result", "tool_call_id": "...", "content": "..."}
  - 系统:   以 "[System] " 前缀的 user 消息
"""

from __future__ import annotations

import json
import logging
import os
import secrets
import time
from dataclasses import dataclass, field

from ..config import get_config, prune_oldest_files
from ..paths import get_conversations_dir

logger = logging.getLogger(__name__)


@dataclass
class Conversation:
    messages: list[dict] = field(default_factory=list)
    conversation_id: str = ""
    created_at: float = 0.0
    model: str = ""

    def __post_init__(self):
        if not self.conversation_id:
            self.conversation_id = "conv_{}_{}".format(
                int(time.time() * 1000), secrets.token_hex(3)
            )
        if not self.created_at:
            self.created_at = time.time()
        self.compaction_enabled = True

    # ── 写入消息 ────────────────────────────────────────────────

    def add_user_message(
        self,
        content: str,
        images: list[dict] | None = None,
        documents: list[dict] | None = None,
    ):
        if images or documents:
            blocks = [{"type": "text", "text": content}]
            for doc in documents or []:
                blocks.append(
                    {
                        "type": "text",
                        "text": f"--- 附件文件: {doc['filename']} ---\n{doc['text']}",
                    }
                )
            blocks.extend(images or [])
            self.messages.append({"role": "user", "content": blocks})
        else:
            self.messages.append({"role": "user", "content": content})

    def add_assistant_message(
        self,
        content: str,
        tool_calls: list[dict] | None = None,
        reasoning_content: str | None = None,
    ):
        msg: dict = {"role": "assistant", "content": content}
        if tool_calls:
            msg["tool_calls"] = tool_calls
        if reasoning_content:
            msg["reasoning_content"] = reasoning_content
        self.messages.append(msg)

    def add_tool_result(self, tool_call_id: str, content: str):
        self.messages.append(
            {"role": "tool_result", "tool_call_id": tool_call_id, "content": content}
        )

    def add_system_message(self, content: str, images: list[dict] | None = None):
        prefixed = f"[System] {content}"
        if images:
            blocks = [{"type": "text", "text": prefixed}]
            blocks.extend(images)
            self.messages.append({"role": "user", "content": blocks})
        else:
            self.messages.append({"role": "user", "content": prefixed})

    def clear(self):
        self.messages = []

    def fork_for_turn(self) -> "Conversation":
        """为当前轮次的工具循环创建共享消息列表的工作副本。"""
        return Conversation(
            messages=list(self.messages),
            conversation_id=self.conversation_id,
            created_at=self.created_at,
            model=self.model,
        )

    # ── 裁剪与转换 ──────────────────────────────────────────────

    @staticmethod
    def _content_chars(content) -> int:
        if isinstance(content, str):
            return len(content)
        if isinstance(content, list):
            total = 0
            for block in content:
                if block.get("type") == "text":
                    total += len(block.get("text", ""))
                elif block.get("type") == "image":
                    total += 8000  # 图片按固定字符预算估算
            return total
        return len(str(content))

    def window_start(self, max_chars: int = 100000) -> int:
        """返回窗口内最早一条消息的索引，不拆散 tool_call/tool_result 对。"""
        total_chars = 0
        start = len(self.messages)
        i = len(self.messages) - 1
        while i >= 0:
            msg = self.messages[i]
            if msg["role"] == "tool_result":
                j = i - 1
                while j >= 0 and self.messages[j]["role"] == "tool_result":
                    j -= 1
                if j >= 0 and self.messages[j]["role"] == "assistant":
                    j -= 1
                # 连同触发工具调用的 user 消息一起纳入，保证窗口以 user 开头
                group_start = j + 1
                if j >= 0 and self.messages[j]["role"] == "user":
                    group_start = j
                group_chars = sum(
                    self._content_chars(m.get("content", ""))
                    for m in self.messages[group_start : i + 1]
                )
                if total_chars + group_chars > max_chars and start < len(self.messages):
                    break
                total_chars += group_chars
                start = group_start
                i = group_start - 1
                continue
            msg_chars = self._content_chars(msg.get("content", ""))
            if total_chars + msg_chars > max_chars and start < len(self.messages):
                break
            total_chars += msg_chars
            start = i
            i -= 1
        return start

    def get_messages_for_api(
        self,
        max_chars: int = 100000,
        api_style: str = "openai",
        strip_images: bool = False,
        strip_thinking: bool = False,
        start_index: int | None = None,
    ) -> list[dict]:
        if not self.messages:
            return []
        if start_index is None:
            start_index = self.window_start(max_chars)
        result = list(self.messages[start_index:])
        while result and result[0]["role"] != "user":
            result.pop(0)
        if strip_images:
            result = self._strip_images(result)
        if api_style == "anthropic":
            return self._to_anthropic_format(result)
        return self._to_openai_format(result, strip_thinking=strip_thinking)

    @staticmethod
    def _strip_images(messages: list[dict]) -> list[dict]:
        out = []
        for msg in messages:
            content = msg.get("content")
            if not isinstance(content, list):
                out.append(msg)
                continue
            blocks = []
            for block in content:
                if block.get("type") == "image":
                    blocks.append({"type": "text", "text": "[image omitted]"})
                else:
                    blocks.append(block)
            new_msg = dict(msg)
            new_msg["content"] = blocks
            out.append(new_msg)
        return out

    @staticmethod
    def _to_openai_format(messages: list[dict], strip_thinking: bool = False) -> list[dict]:
        result = []
        for msg in messages:
            if msg["role"] == "tool_result":
                result.append(
                    {
                        "role": "tool",
                        "tool_call_id": msg["tool_call_id"],
                        "content": msg["content"],
                    }
                )
            elif msg["role"] == "assistant" and msg.get("tool_calls"):
                oai_msg = {
                    "role": "assistant",
                    "content": msg.get("content") or None,
                    "tool_calls": [
                        {
                            "id": tc["id"],
                            "type": "function",
                            "function": {
                                "name": tc["name"],
                                "arguments": json.dumps(tc["arguments"], ensure_ascii=False),
                            },
                        }
                        for tc in msg["tool_calls"]
                    ],
                }
                if msg.get("reasoning_content") and not strip_thinking:
                    oai_msg["reasoning_content"] = msg["reasoning_content"]
                result.append(oai_msg)
            elif isinstance(msg.get("content"), list):
                blocks = []
                for block in msg["content"]:
                    if block.get("type") == "text":
                        blocks.append({"type": "text", "text": block["text"]})
                    elif block.get("type") == "image":
                        data_uri = f"data:{block['media_type']};base64,{block['data']}"
                        blocks.append({"type": "image_url", "image_url": {"url": data_uri}})
                result.append({"role": msg["role"], "content": blocks})
            else:
                out = {"role": msg["role"], "content": msg.get("content", "")}
                if msg.get("reasoning_content") and not strip_thinking:
                    out["reasoning_content"] = msg["reasoning_content"]
                result.append(out)
        return result

    @staticmethod
    def _to_anthropic_format(messages: list[dict]) -> list[dict]:
        result: list[dict] = []

        def _append(role: str, content):
            # Anthropic 要求 user/assistant 严格交替；合并相邻同角色消息
            if result and result[-1]["role"] == role:
                prev = result[-1]["content"]
                prev_blocks = prev if isinstance(prev, list) else [{"type": "text", "text": prev}]
                new_blocks = content if isinstance(content, list) else [{"type": "text", "text": content}]
                result[-1]["content"] = prev_blocks + new_blocks
            else:
                result.append({"role": role, "content": content})

        for msg in messages:
            if msg["role"] == "tool_result":
                _append(
                    "user",
                    [
                        {
                            "type": "tool_result",
                            "tool_use_id": msg["tool_call_id"],
                            "content": msg["content"],
                        }
                    ],
                )
            elif msg["role"] == "assistant" and msg.get("tool_calls"):
                blocks = []
                if msg.get("content"):
                    blocks.append({"type": "text", "text": msg["content"]})
                for tc in msg["tool_calls"]:
                    blocks.append(
                        {
                            "type": "tool_use",
                            "id": tc["id"],
                            "name": tc["name"],
                            "input": tc["arguments"],
                        }
                    )
                _append("assistant", blocks)
            elif isinstance(msg.get("content"), list):
                blocks = []
                for block in msg["content"]:
                    if block.get("type") == "text":
                        blocks.append({"type": "text", "text": block["text"]})
                    elif block.get("type") == "image":
                        blocks.append(
                            {
                                "type": "image",
                                "source": {
                                    "type": "base64",
                                    "media_type": block["media_type"],
                                    "data": block["data"],
                                },
                            }
                        )
                _append(msg["role"], blocks)
            else:
                _append(msg["role"], msg.get("content", ""))
        return result

    def has_images(self, start_index: int = 0) -> bool:
        return any(
            isinstance(msg.get("content"), list)
            and any(b.get("type") == "image" for b in msg["content"])
            for msg in self.messages[start_index:]
        )

    # ── Token 估算与压缩 ────────────────────────────────────────

    def estimated_tokens(self) -> int:
        chars = sum(self._content_chars(m.get("content", "")) for m in self.messages)
        return chars // 4 + len(self.messages) * 8

    def needs_compaction(self, threshold_tokens: int = 20000) -> bool:
        return self.compaction_enabled and self.estimated_tokens() > threshold_tokens

    def compact(self, summary: str, keep_recent: int = 4):
        """用摘要替换较早消息，保留最近若干条（从 user 消息边界开始）。"""
        if len(self.messages) <= keep_recent:
            self.messages = [
                {"role": "user", "content": f"[System] 早期对话摘要：\n{summary}"}
            ] + self.messages
            return
        cut = len(self.messages) - keep_recent
        while cut < len(self.messages) and self.messages[cut]["role"] != "user":
            cut += 1
        if cut >= len(self.messages):
            cut = len(self.messages) - keep_recent
        self.messages = [
            {"role": "user", "content": f"[System] 早期对话摘要：\n{summary}"}
        ] + self.messages[cut:]

    # ── 持久化 ──────────────────────────────────────────────────

    def _path(self) -> str:
        return os.path.join(get_conversations_dir(), f"{self.conversation_id}.json")

    def save(self):
        try:
            os.makedirs(get_conversations_dir(), exist_ok=True)
            tmp = self._path() + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "conversation_id": self.conversation_id,
                        "created_at": self.created_at,
                        "model": self.model,
                        "messages": self.messages,
                    },
                    f,
                    indent=2,
                    ensure_ascii=False,
                )
            os.replace(tmp, self._path())
            cfg = get_config()
            if cfg.max_saved_conversations > 0:
                prune_oldest_files(
                    get_conversations_dir(), cfg.max_saved_conversations, suffix=".json"
                )
        except OSError as exc:
            logger.warning("保存会话失败: %s", exc)

    @classmethod
    def load(cls, conversation_id: str) -> "Conversation":
        path = os.path.join(get_conversations_dir(), f"{conversation_id}.json")
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return cls(
            messages=data.get("messages", []),
            conversation_id=data.get("conversation_id", conversation_id),
            created_at=data.get("created_at", time.time()),
            model=data.get("model", ""),
        )

    @classmethod
    def list_saved(cls) -> list[str]:
        directory = get_conversations_dir()
        if not os.path.isdir(directory):
            return []
        files = [
            os.path.join(directory, name)
            for name in os.listdir(directory)
            if name.endswith(".json")
        ]
        files.sort(key=lambda p: os.path.getmtime(p), reverse=True)
        return [os.path.splitext(os.path.basename(p))[0] for p in files]
