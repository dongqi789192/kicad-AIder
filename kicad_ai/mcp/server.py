"""轻量 MCP stdio 服务器（零外部依赖）。

协议：JSON-RPC 2.0，按行分隔（兼容 Content-Length 帧）。支持：
  - initialize / notifications/initialized
  - ping
  - tools/list
  - tools/call

与 freecad-ai 的 MCP 模块相同思路：复用聊天面板的 ToolRegistry。
注意：pcbnew 板级工具需要运行在 KiCad 进程内；独立进程运行时仅原理图/文件类工具可用
（需要本机已安装 KiCad 符号/封装库与 kicad-cli）。
"""

from __future__ import annotations

import json
import sys

from ..tools.setup import create_default_registry

PROTOCOL_VERSION = "2024-11-05"


class MCPServer:
    def __init__(self, registry=None, stdin=None, stdout=None):
        self.registry = registry or create_default_registry()
        self.stdin = stdin or sys.stdin
        self.stdout = stdout or sys.stdout

    # ── 协议处理 ────────────────────────────────────────────────

    def handle_message(self, msg: dict) -> dict | None:
        method = msg.get("method")
        msg_id = msg.get("id")
        params = msg.get("params") or {}

        if method == "notifications/initialized" or (msg_id is None and method):
            return None
        if method == "initialize":
            result = {
                "protocolVersion": params.get("protocolVersion") or PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "kicad-ai", "version": "0.1.0"},
            }
            return {"jsonrpc": "2.0", "id": msg_id, "result": result}
        if method == "ping":
            return {"jsonrpc": "2.0", "id": msg_id, "result": {}}
        if method == "tools/list":
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {"tools": self.registry.to_mcp_schema()},
            }
        if method == "tools/call":
            name = params.get("name", "")
            arguments = params.get("arguments") or {}
            result = self.registry.execute(name, arguments)
            content = []
            text = result.output if result.success else (result.error or result.output or "工具执行失败")
            if text:
                content.append({"type": "text", "text": text})
            for image in result.images:
                content.append(
                    {
                        "type": "image",
                        "data": image.get("data", ""),
                        "mimeType": image.get("mimeType", "image/png"),
                    }
                )
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {"content": content, "isError": not result.success},
            }
        if msg_id is None:
            return None
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }

    def handle_line(self, line: str) -> dict | None:
        line = line.strip()
        if not line:
            return None
        try:
            msg = json.loads(line)
        except json.JSONDecodeError as exc:
            return {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {exc}"},
            }
        if not isinstance(msg, dict):
            return {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32600, "message": "Invalid Request"},
            }
        return self.handle_message(msg)

    # ── stdio 主循环 ────────────────────────────────────────────

    def _write(self, obj: dict):
        self.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
        self.stdout.flush()

    def serve_forever(self):
        while True:
            line = self.stdin.readline()
            if not line:
                break
            stripped = line.strip()
            if not stripped:
                continue
            # 兼容 LSP 风格的 Content-Length 帧
            if stripped.lower().startswith("content-length:"):
                try:
                    length = int(stripped.split(":", 1)[1].strip())
                except ValueError:
                    continue
                # 读取剩余头部直到空行
                while True:
                    header = self.stdin.readline()
                    if not header or header in ("\r\n", "\n"):
                        break
                body = self.stdin.read(length)
                response = self.handle_line(body)
            else:
                response = self.handle_line(line)
            if response is not None:
                self._write(response)
