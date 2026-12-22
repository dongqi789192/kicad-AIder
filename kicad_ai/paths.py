"""路径解析工具。

配置目录解析顺序（与 freecad-ai 的做法一致）：
  1. 环境变量 ``KICAD_AI_CONFIG_DIR``（原样使用）；
  2. 平台默认配置目录下的 ``kicad-aider``：
     - Linux:   ``$XDG_CONFIG_HOME/kicad-aider`` 或 ``~/.config/kicad-aider``
     - macOS:   ``~/Library/Application Support/kicad-aider``
     - Windows: ``%APPDATA%/kicad-aider``
"""

from __future__ import annotations

import os
import sys


def get_plugin_dir() -> str:
    """插件根目录（包含 __init__.py 与 kicad_ai 包的那一层）。"""
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _default_config_dir() -> str:
    if sys.platform.startswith("win"):
        base = os.environ.get("APPDATA") or os.path.join(
            os.path.expanduser("~"), "AppData", "Roaming"
        )
        return os.path.join(base, "kicad-aider")
    if sys.platform == "darwin":
        return os.path.join(
            os.path.expanduser("~"), "Library", "Application Support", "kicad-aider"
        )
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(
        os.path.expanduser("~"), ".config"
    )
    return os.path.join(base, "kicad-aider")


def get_config_dir() -> str:
    """返回配置目录（不一定已存在）。"""
    override = os.environ.get("KICAD_AI_CONFIG_DIR", "").strip()
    if override:
        return os.path.expanduser(override)
    return _default_config_dir()


def get_config_file() -> str:
    return os.path.join(get_config_dir(), "config.json")


def get_conversations_dir() -> str:
    return os.path.join(get_config_dir(), "conversations")


def get_skills_dir() -> str:
    """用户自定义技能目录。"""
    return os.path.join(get_config_dir(), "skills")


def get_builtin_skills_dir() -> str:
    return os.path.join(get_plugin_dir(), "skills")


def get_backups_dir() -> str:
    return os.path.join(get_config_dir(), "backups")


def get_logs_dir() -> str:
    return os.path.join(get_config_dir(), "logs")


def get_icons_dir() -> str:
    return os.path.join(get_plugin_dir(), "resources", "icons")


def get_icon_path() -> str:
    """插件图标路径；优先 PNG（ActionPlugin 工具栏图标），其次 SVG。"""
    icons = get_icons_dir()
    for name in ("kicad_ai.png", "kicad_ai.svg"):
        candidate = os.path.join(icons, name)
        if os.path.exists(candidate):
            return candidate
    return ""


def ensure_dirs() -> None:
    """确保配置相关目录存在。"""
    for path in (
        get_config_dir(),
        get_conversations_dir(),
        get_skills_dir(),
        get_backups_dir(),
        get_logs_dir(),
    ):
        os.makedirs(path, exist_ok=True)
