import os

from kicad_ai.core.system_prompt import build_system_prompt, get_default_system_prompt
from kicad_ai.extensions.agents_md import load_agents_md
from kicad_ai.extensions.skills import SkillsRegistry


def test_build_system_prompt_modes():
    plan = build_system_prompt(mode="plan", tools_enabled=False, document_context="CTX")
    assert "Plan" in plan and "CTX" in plan
    assert "pcbnew" in plan
    act_tools = build_system_prompt(mode="act", tools_enabled=True, document_context="CTX")
    assert "工具" in act_tools and "place_footprint" in act_tools
    override = build_system_prompt(
        mode="plan", tools_enabled=False, override="CUSTOM PROMPT", document_context=""
    )
    assert override.startswith("CUSTOM PROMPT")
    assert "CUSTOM PROMPT" in override
    default = get_default_system_prompt()
    assert "KiCad" in default


def test_build_prompt_includes_builtin_skills():
    prompt = build_system_prompt(mode="plan", document_context="")
    assert "pcb-layout" in prompt
    assert "drc-fix" in prompt


def test_agents_md_loading_and_include(tmp_path):
    board = tmp_path / "proj" / "board.kicad_pcb"
    board.parent.mkdir()
    board.write_text("", encoding="utf-8")
    (board.parent / "extra.md").write_text("Extra rules for {{document_name}}", encoding="utf-8")
    (board.parent / "AGENTS.md").write_text(
        "Board: {{document_name}}, fps={{footprint_count}}\n<!-- include: extra.md -->",
        encoding="utf-8",
    )
    text = load_agents_md(
        str(board), variables={"document_name": "board.kicad_pcb", "footprint_count": 7}
    )
    assert "Board: board.kicad_pcb, fps=7" in text
    assert "Extra rules for board.kicad_pcb" in text

    merged = load_agents_md(str(board), merge=True)
    assert "AGENTS.md" in merged


def test_skills_registry(tmp_path):
    reg = SkillsRegistry()
    names = {s.name for s in reg.get_available()}
    assert {"pcb-layout", "drc-fix", "schematic-capture", "footprint-place"}.issubset(names)
    match = reg.match_command("/pcb-layout 双层板")
    assert match is not None
    skill, args = match
    assert skill.name == "pcb-layout"
    assert args == "双层板"
    assert reg.match_command("普通文本") is None
    result = reg.execute_skill("pcb-layout", "双层板")
    assert result["success"] and "双层板" in result["output"]
    assert not reg.execute_skill("nope")["success"]


def test_user_skill_override(tmp_path, monkeypatch):
    monkeypatch.setenv("KICAD_AI_CONFIG_DIR", str(tmp_path))
    from kicad_ai.paths import get_skills_dir

    skill_dir = os.path.join(get_skills_dir(), "custom")
    os.makedirs(skill_dir, exist_ok=True)
    with open(os.path.join(skill_dir, "SKILL.md"), "w", encoding="utf-8") as f:
        f.write("---\nname: custom\ndescription: 自定义技能\n---\n执行步骤 A\n")
    reg = SkillsRegistry()
    skill = reg.get_skill("custom")
    assert skill is not None and skill.description == "自定义技能"
    assert "custom" in reg.get_descriptions()
