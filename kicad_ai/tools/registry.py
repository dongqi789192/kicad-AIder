"""工具抽象与注册表（与 freecad-ai 相同设计）。

定义 ToolParam / ToolDefinition / ToolResult 与 ToolRegistry，负责工具注册、
查找、执行与向 OpenAI / Anthropic / MCP 生成 schema。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class ToolParam:
    name: str
    type: str  # string / number / integer / boolean / array / object
    description: str
    required: bool = True
    enum: list[str] | None = None
    default: Any = None
    items: dict | None = None


@dataclass
class ToolDefinition:
    name: str
    description: str
    parameters: list[ToolParam]
    handler: Callable[..., "ToolResult"]
    category: str = "general"
    # False 表示可以在工作线程执行；默认 True，必须在 UI/主线程执行（pcbnew/wx）
    main_thread: bool = True


@dataclass
class ToolResult:
    success: bool
    output: str = ""
    data: dict = field(default_factory=dict)
    error: str = ""
    # [{"mimeType": "image/png", "data": <base64>}]
    images: list = field(default_factory=list)


class ToolRegistry:
    """工具注册表。"""

    def __init__(self):
        self._tools: dict[str, ToolDefinition] = {}

    def register(self, tool: ToolDefinition):
        self._tools[tool.name] = tool

    def get(self, name: str) -> ToolDefinition | None:
        return self._tools.get(name)

    def list_tools(self) -> list[ToolDefinition]:
        return list(self._tools.values())

    def search_tools(self, query: str) -> list[ToolDefinition]:
        q = (query or "").lower()
        return [
            t
            for t in self._tools.values()
            if q in t.name.lower() or q in t.description.lower()
        ]

    def execute(self, name: str, params: dict) -> ToolResult:
        tool = self._tools.get(name)
        if tool is None:
            return ToolResult(success=False, error=f"未知工具: {name}")
        try:
            return tool.handler(**(params or {}))
        except TypeError as exc:
            return ToolResult(success=False, error=f"工具 {name} 参数错误: {exc}")
        except Exception as exc:  # 工具内部异常转为错误结果
            return ToolResult(success=False, error=f"工具 {name} 执行失败: {exc}")

    def to_openai_schema(self, filter_names: set[str] | None = None) -> list[dict]:
        result = []
        for tool in self._tools.values():
            if filter_names is not None and tool.name not in filter_names:
                continue
            result.append(
                {
                    "type": "function",
                    "function": {
                        "name": tool.name,
                        "description": tool.description,
                        "parameters": _params_to_json_schema(tool.parameters),
                    },
                }
            )
        return result

    def to_anthropic_schema(self, filter_names: set[str] | None = None) -> list[dict]:
        result = []
        for tool in self._tools.values():
            if filter_names is not None and tool.name not in filter_names:
                continue
            result.append(
                {
                    "name": tool.name,
                    "description": tool.description,
                    "input_schema": _params_to_json_schema(tool.parameters),
                }
            )
        return result

    def to_mcp_schema(self, filter_names: set[str] | None = None) -> list[dict]:
        result = []
        for tool in self._tools.values():
            if filter_names is not None and tool.name not in filter_names:
                continue
            result.append(
                {
                    "name": tool.name,
                    "description": tool.description,
                    "inputSchema": _params_to_json_schema(tool.parameters),
                }
            )
        return result

    def list_name_description_pairs(self) -> list[tuple[str, str]]:
        return [(t.name, t.description) for t in self._tools.values()]


def _params_to_json_schema(params: list[ToolParam]) -> dict:
    properties = {}
    required = []
    for p in params:
        prop: dict[str, Any] = {"type": p.type, "description": p.description}
        if p.enum is not None:
            prop["enum"] = p.enum
        if p.default is not None:
            prop["default"] = p.default
        if p.items is not None:
            prop["items"] = p.items
        properties[p.name] = prop
        if p.required:
            required.append(p.name)
    schema: dict[str, Any] = {"type": "object", "properties": properties}
    if required:
        schema["required"] = required
    return schema
