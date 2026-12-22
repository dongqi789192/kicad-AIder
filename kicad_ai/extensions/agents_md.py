"""AGENTS.md / KICAD_AI.md 项目级指令加载器。

搜索顺序：板子所在目录 → 最多 3 层父目录 → 配置目录。
支持 ``<!-- include: other.md -->`` 包含指令与变量替换：
``{{document_name}}``、``{{board_path}}``、``{{footprint_count}}``。
"""

from __future__ import annotations

import os
import re

from ..paths import get_config_dir

_INCLUDE_RE = re.compile(r"<!--\s*include:\s*([^\s>]+)\s*-->")
_VAR_RE = re.compile(r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}")


def _expand_includes(text: str, base_dir: str, seen: set[str] | None = None, depth: int = 0) -> str:
    if seen is None:
        seen = set()
    if depth > 5:
        return text

    def _replace(match: re.Match) -> str:
        rel = match.group(1).strip()
        path = os.path.normpath(os.path.join(base_dir, rel))
        if path in seen or not os.path.isfile(path):
            return f"<!-- include not found: {rel} -->"
        seen.add(path)
        try:
            with open(path, "r", encoding="utf-8") as f:
                content = f.read()
            return _expand_includes(content, os.path.dirname(path), seen, depth + 1)
        except OSError:
            return f"<!-- include failed: {rel} -->"

    return _INCLUDE_RE.sub(_replace, text)


def _substitute_vars(text: str, variables: dict | None) -> str:
    if not variables:
        return text

    def _replace(match: re.Match) -> str:
        key = match.group(1)
        value = variables.get(key)
        return str(value) if value is not None else match.group(0)

    return _VAR_RE.sub(_replace, text)


def _candidate_dirs(board_path: str | None) -> list[str]:
    dirs: list[str] = []
    if board_path:
        current = os.path.dirname(os.path.abspath(board_path))
        for _ in range(4):  # 当前目录 + 最多 3 层父目录
            if current and current not in dirs:
                dirs.append(current)
            parent = os.path.dirname(current)
            if parent == current:
                break
            current = parent
    cfg_dir = get_config_dir()
    if cfg_dir not in dirs:
        dirs.append(cfg_dir)
    return dirs


def load_agents_md(board_path: str | None = None, variables: dict | None = None, merge: bool = False) -> str:
    """加载项目指令；``merge=False`` 时只取第一个找到的文件。"""
    found: list[str] = []
    for directory in _candidate_dirs(board_path):
        for filename in ("AGENTS.md", "KICAD_AI.md"):
            path = os.path.join(directory, filename)
            if not os.path.isfile(path):
                continue
            try:
                with open(path, "r", encoding="utf-8") as f:
                    text = f.read()
            except OSError:
                continue
            text = _expand_includes(text, os.path.dirname(path))
            text = _substitute_vars(text, variables)
            found.append(f"# 来自 {path}\n\n{text.strip()}")
            if not merge:
                return found[0]
    return "\n\n".join(found)
