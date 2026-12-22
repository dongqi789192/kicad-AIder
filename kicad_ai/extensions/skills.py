"""技能（Skills）注册表。

技能是存放在 ``skills/<name>/SKILL.md`` 的指令集，可通过聊天中的 ``/命令`` 调用，
也可由模型通过 ``use_skill`` 工具加载。SKILL.md 可带 YAML 风格 frontmatter：

    ---
    name: pcb-layout
    description: PCB 布局与布线流程
    ---
    正文指令...
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass

from ..paths import get_builtin_skills_dir, get_skills_dir

logger = logging.getLogger(__name__)


@dataclass
class Skill:
    name: str
    description: str
    content: str
    path: str = ""
    trigger: str = ""


def _parse_frontmatter(text: str) -> tuple[dict, str]:
    meta: dict = {}
    body = text
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) == 3:
            header = parts[1]
            body = parts[2].lstrip("\n")
            for line in header.splitlines():
                if ":" in line:
                    key, value = line.split(":", 1)
                    meta[key.strip()] = value.strip().strip('"').strip("'")
    return meta, body


class SkillsRegistry:
    """扫描并管理技能。"""

    def __init__(self, extra_dirs: list[str] | None = None):
        self._skills: dict[str, Skill] = {}
        self._load_skills(extra_dirs or [])

    def _load_skills(self, extra_dirs: list[str]):
        # 后扫描的目录优先级更高（用户目录覆盖内置）
        dirs = [get_builtin_skills_dir()]
        dirs.extend(os.path.expanduser(d) for d in extra_dirs)
        dirs.append(get_skills_dir())
        for root in dirs:
            if root and os.path.isdir(root):
                self._scan_dir(root)

    def _scan_dir(self, root: str):
        try:
            names = sorted(os.listdir(root))
        except OSError:
            return
        for name in names:
            skill_dir = os.path.join(root, name)
            skill_file = os.path.join(skill_dir, "SKILL.md")
            if not os.path.isfile(skill_file):
                continue
            try:
                with open(skill_file, "r", encoding="utf-8") as f:
                    text = f.read()
            except OSError:
                continue
            meta, body = _parse_frontmatter(text)
            skill_name = (meta.get("name") or name).strip().lower()
            self._skills[skill_name] = Skill(
                name=skill_name,
                description=(
                    meta.get("description") or (body.splitlines()[0] if body else "")
                ),
                content=body.strip(),
                path=skill_dir,
                trigger=meta.get("trigger", ""),
            )

    def register(self, name: str, content: str, description: str = ""):
        self._skills[name.lower()] = Skill(
            name=name.lower(), description=description, content=content
        )

    def get_skill(self, name: str) -> Skill | None:
        return self._skills.get((name or "").strip().lower())

    def get_available(self) -> list[Skill]:
        return list(self._skills.values())

    def get_descriptions(self) -> str:
        lines = []
        for skill in self._skills.values():
            lines.append(f"- `{skill.name}`: {skill.description}")
        return "\n".join(lines)

    def match_command(self, user_input: str) -> tuple[Skill, str] | None:
        """若输入以 ``/skill`` 开头，返回 (skill, args)。"""
        text = user_input.strip()
        if not text.startswith("/"):
            return None
        head, _, rest = text[1:].partition(" ")
        skill = self.get_skill(head)
        if skill is None:
            return None
        return skill, rest.strip()

    def execute_skill(self, name: str, args: str = "") -> dict:
        """加载技能内容；若有 handler.py 则直接执行。"""
        skill = self.get_skill(name)
        if skill is None:
            return {"success": False, "error": f"未找到技能: {name}"}
        handler_path = os.path.join(skill.path, "handler.py") if skill.path else ""
        if handler_path and os.path.isfile(handler_path):
            try:
                namespace: dict = {}
                with open(handler_path, "r", encoding="utf-8") as f:
                    code = f.read()
                exec(compile(code, handler_path, "exec"), namespace)
                execute = namespace.get("execute")
                if callable(execute):
                    result = execute(args)
                    if isinstance(result, dict):
                        return result
                    return {"success": True, "output": str(result)}
            except Exception as exc:
                return {"success": False, "error": f"技能处理失败: {exc}"}
        content = skill.content
        if args:
            content += f"\n\n用户提供的参数: {args}"
        return {"success": True, "output": content}
