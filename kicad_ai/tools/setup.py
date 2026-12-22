"""默认工具注册表工厂。"""

from __future__ import annotations

from .kicad_tools import ALL_TOOLS
from .registry import ToolRegistry
from .schematic_tools import SCHEMATIC_TOOLS


def create_default_registry(extra_tools: list | None = None) -> ToolRegistry:
    """注册全部内置 KiCad 工具。"""
    registry = ToolRegistry()
    for tool in ALL_TOOLS:
        registry.register(tool)
    for tool in SCHEMATIC_TOOLS:
        registry.register(tool)
    for tool in extra_tools or []:
        registry.register(tool)
    return registry
