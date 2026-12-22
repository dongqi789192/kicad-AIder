import os

import pytest

from kicad_ai.tools import kicad_cli, sexpr
from kicad_ai.tools.setup import create_default_registry
from kicad_ai.tools.schematic_tools import (
    find_schematic_path,
    parse_schematic,
)

SCH_TEMPLATE = """(kicad_sch (version 20230121) (generator eeschema)
  (uuid 11111111-1111-1111-1111-111111111111)
  (paper "A4")
  (title_block (title "Test") (rev "A"))
  (lib_symbols)
  (symbol (lib_id "Device:C") (at 50 50 0) (unit 1)
    (uuid 22222222-2222-2222-2222-222222222222)
    (property "Reference" "C1" (at 52 48 0) (effects (font (size 1.27 1.27))))
    (property "Value" "100n" (at 52 52 0) (effects (font (size 1.27 1.27))))
    (property "Footprint" "Capacitor_SMD:C_0603_1608Metric" (at 50 50 0) (effects (font (size 1.27 1.27)) hide))
    (instances (project "board" (path "/11111111-1111-1111-1111-111111111111" (reference "C1") (unit 1))))
  )
  (wire (pts (xy 10 10) (xy 20 10)) (stroke (width 0) (type default)) (uuid 33333333-3333-3333-3333-333333333333))
  (label "VCC" (at 10 10 0) (effects (font (size 1.27 1.27))) (uuid 44444444-4444-4444-4444-444444444444))
  (sheet_instances (path "/" (page "1")))
)
"""

SYMBOL_LIB = """(kicad_symbol_lib (version 20231120) (generator kicad_symbol_editor)
  (symbol "R"
    (pin_numbers hide)
    (pin_names (offset 0))
    (in_bom yes)
    (on_board yes)
    (property "Reference" "R" (at 2.032 0 90) (effects (font (size 1.27 1.27))))
    (property "Value" "R" (at 0 0 90) (effects (font (size 1.27 1.27))))
    (property "Footprint" "" (at -1.778 0 90) (effects (font (size 1.27 1.27)) hide))
    (property "Datasheet" "~" (at 0 0 0) (effects (font (size 1.27 1.27)) hide))
    (symbol "R_0_1"
      (rectangle (start -1.016 -2.54) (end 1.016 2.54) (stroke (width 0.254) (type default)) (fill (type none))))
    (symbol "R_1_1"
      (pin passive line (at 0 3.81 270) (length 1.27) (name "~" (effects (font (size 1.27 1.27)))) (number "1" (effects (font (size 1.27 1.27)))))
      (pin passive line (at 0 -3.81 90) (length 1.27) (name "~" (effects (font (size 1.27 1.27)))) (number "2" (effects (font (size 1.27 1.27))))))
  )
  (symbol "R_Small" (extends "R")
    (property "Value" "R_Small" (at 0 0 90) (effects (font (size 1.27 1.27))))
  )
  (symbol "GND"
    (power)
    (pin_names (offset 0))
    (in_bom yes) (on_board yes)
    (property "Reference" "#PWR" (at 0 0 0) (effects (font (size 1.27 1.27)) hide))
    (property "Value" "GND" (at 0 0 0) (effects (font (size 1.27 1.27))))
    (symbol "GND_1_1"
      (pin power_in line (at 0 0 270) (length 0) (name "GND" (effects (font (size 1.27 1.27)))) (number "1" (effects (font (size 1.27 1.27))))))
  )
)
"""


@pytest.fixture
def project(tmp_path, monkeypatch):
    proj = tmp_path / "proj"
    proj.mkdir()
    board = proj / "board.kicad_pcb"
    board.write_text("(kicad_pcb (version 20240108))", encoding="utf-8")
    sch = proj / "board.kicad_sch"
    sch.write_text(SCH_TEMPLATE, encoding="utf-8")
    sym_dir = tmp_path / "symbols"
    sym_dir.mkdir()
    (sym_dir / "Device.kicad_sym").write_text(SYMBOL_LIB, encoding="utf-8")
    (sym_dir / "power.kicad_sym").write_text(
        SYMBOL_LIB.replace('(symbol "R"', '(symbol "R_unused"')
        .replace('(symbol "R_Small" (extends "R")', '(symbol "R_Small" (extends "R_unused")')
        .replace('(symbol "GND"', '(symbol "GND"'),
        encoding="utf-8",
    )
    monkeypatch.setenv("KICAD_SYMBOL_DIR", str(sym_dir))
    return {"dir": proj, "board": str(board), "sch": str(sch)}


def test_parse_schematic(project):
    info = parse_schematic(project["sch"])
    assert info["uuid"] == "11111111-1111-1111-1111-111111111111"
    assert info["title_block"]["title"] == "Test"
    assert info["symbol_count"] == 1
    assert info["symbols"][0]["reference"] == "C1"
    assert info["symbols"][0]["value"] == "100n"
    assert info["wire_count"] == 1
    assert info["labels"][0]["name"] == "VCC"


def test_find_schematic_path(project):
    class B:
        def GetFileName(self):
            return project["board"]

    assert find_schematic_path(B()) == project["sch"]


def test_get_schematic_info_tool(project):
    reg = create_default_registry()
    result = reg.execute("get_schematic_info", {"path": project["sch"]})
    assert result.success
    assert "C1" in result.output
    assert "VCC" in result.output
    assert result.data["symbol_count"] == 1


def test_add_component_and_lib_symbols(project):
    reg = create_default_registry()
    res = reg.execute(
        "add_schematic_component",
        {
            "lib_id": "Device:R",
            "value": "10k",
            "footprint": "Resistor_SMD:R_0603_1608Metric",
            "x": 100,
            "y": 100,
            "path": project["sch"],
        },
    )
    assert res.success, res.error
    assert res.data["reference"] == "R1"
    assert res.data["pins"] == ["1", "2"]

    text = open(project["sch"], encoding="utf-8").read()
    root = sexpr.parse_one(text)
    lib_symbols = sexpr.first_child(root, "lib_symbols")
    names = [str(s[1]) for s in sexpr.children(lib_symbols, "symbol")]
    assert "Device:R" in names
    # 第二个电阻自动编号 R2，且不重复注入 lib_symbols
    res2 = reg.execute(
        "add_schematic_component",
        {"lib_id": "Device:R", "value": "1k", "x": 120, "y": 100, "path": project["sch"]},
    )
    assert res2.success and res2.data["reference"] == "R2"
    root2 = sexpr.parse_one(open(project["sch"], encoding="utf-8").read())
    lib_names = [str(s[1]) for s in sexpr.children(sexpr.first_child(root2, "lib_symbols"), "symbol")]
    assert lib_names.count("Device:R") == 1
    info = parse_schematic(project["sch"])
    refs = [s["reference"] for s in info["symbols"]]
    assert "R1" in refs and "R2" in refs and "C1" in refs
    r1 = [s for s in info["symbols"] if s["reference"] == "R1"][0]
    assert r1["value"] == "10k"
    assert r1["footprint"] == "Resistor_SMD:R_0603_1608Metric"


def test_add_derived_and_power_symbols(project):
    reg = create_default_registry()
    res = reg.execute(
        "add_schematic_component",
        {"lib_id": "Device:R_Small", "x": 80, "y": 80, "path": project["sch"]},
    )
    assert res.success, res.error
    assert res.data["value"] == "R_Small"
    text = open(project["sch"], encoding="utf-8").read()
    assert '(symbol "Device:R_Small"' in text
    assert '"R_Small_1_1"' in text

    res2 = reg.execute(
        "add_schematic_component",
        {"lib_id": "power:GND", "x": 90, "y": 120, "path": project["sch"]},
    )
    assert res2.success, res2.error
    assert res2.data["reference"] == "#PWR01"
    assert res2.data["value"] == "GND"


def test_add_wire_label_text_and_junction(project):
    reg = create_default_registry()
    assert reg.execute(
        "add_schematic_wire",
        {"points": [{"x": 10, "y": 20}, {"x": 30, "y": 20}, {"x": 30, "y": 40}], "path": project["sch"]},
    ).success
    assert reg.execute(
        "add_schematic_label",
        {"name": "SDA", "x": 30, "y": 20, "path": project["sch"]},
    ).success
    assert reg.execute(
        "add_schematic_text",
        {"text": "I2C bus", "x": 20, "y": 30, "path": project["sch"]},
    ).success
    info = parse_schematic(project["sch"])
    assert info["wire_count"] == 3  # 原有 1 + 新增 2 段
    assert any(l["name"] == "SDA" for l in info["labels"])
    assert any(t["text"] == "I2C bus" for t in info["texts"])


def test_update_and_remove_component(project):
    reg = create_default_registry()
    res = reg.execute(
        "update_schematic_component",
        {"reference": "C1", "value": "1u", "footprint": "Capacitor_SMD:C_0805_2012Metric", "path": project["sch"]},
    )
    assert res.success, res.error
    info = parse_schematic(project["sch"])
    c1 = info["symbols"][0]
    assert c1["value"] == "1u"
    assert c1["footprint"] == "Capacitor_SMD:C_0805_2012Metric"

    res = reg.execute("remove_schematic_component", {"reference": "C1", "path": project["sch"]})
    assert res.success, res.error
    assert parse_schematic(project["sch"])["symbol_count"] == 0
    bad = reg.execute("remove_schematic_component", {"reference": "C1", "path": project["sch"]})
    assert not bad.success


def test_run_erc_and_export_netlist(project, monkeypatch):
    monkeypatch.setattr(
        kicad_cli,
        "run_erc",
        lambda path: {"success": True, "violation_count": 1, "by_severity": {"error": 1},
                      "violations": [{"severity": "error", "description": "Pin not driven"}]},
    )
    monkeypatch.setattr(
        kicad_cli,
        "export_schematic",
        lambda path, fmt, output=None: {"success": True, "output": output or "out.net"},
    )
    reg = create_default_registry()
    erc = reg.execute("run_erc", {"path": project["sch"]})
    assert erc.success and "Pin not driven" in erc.output
    net = reg.execute("export_netlist", {"path": project["sch"], "output": "out.net"})
    assert net.success and "out.net" in net.output


def test_missing_library_and_bad_path(project):
    reg = create_default_registry()
    res = reg.execute(
        "add_schematic_component",
        {"lib_id": "Nope:Missing", "x": 1, "y": 1, "path": project["sch"]},
    )
    assert not res.success
    res = reg.execute("get_schematic_info", {"path": "/no/such/file.kicad_sch"})
    assert not res.success
