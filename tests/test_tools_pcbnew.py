import base64
import os

import pytest

from kicad_ai.core import executor
from kicad_ai.core.context import get_document_context
from kicad_ai.tools import kicad_cli
from kicad_ai.tools.setup import create_default_registry


@pytest.fixture
def env(fake_pcbnew, tmp_path, monkeypatch):
    mod, board = fake_pcbnew
    proj = tmp_path / "proj"
    proj.mkdir()
    board_path = proj / "board.kicad_pcb"
    board_path.write_text("(kicad_pcb (version 20240108))\n", encoding="utf-8")
    board.file_name = str(board_path)
    fp_root = tmp_path / "footprints"
    lib_dir = fp_root / "MyLib.pretty"
    lib_dir.mkdir(parents=True)
    (lib_dir / "Test_0603.kicad_mod").write_text("(footprint \"Test_0603\")\n", encoding="utf-8")
    monkeypatch.setenv("KICAD9_FOOTPRINT_DIR", str(fp_root))
    import fake_kicad

    reg = create_default_registry()
    return {
        "mod": mod,
        "fk": fake_kicad,
        "board": board,
        "reg": reg,
        "dir": proj,
        "board_path": str(board_path),
    }


def test_get_board_info(env):
    res = env["reg"].execute("get_board_info", {})
    assert res.success
    assert "50.00 mm x 30.00 mm" in res.output
    assert res.data["footprint_count"] == 0
    assert res.data["copper_layers"] == 2


def test_no_board_error(fake_pcbnew):
    import fake_kicad

    fake_kicad.set_board(None)
    reg = create_default_registry()
    res = reg.execute("get_board_info", {})
    assert not res.success
    assert "没有打开的 PCB 板" in res.error


def test_search_and_place_footprint(env):
    reg = env["reg"]
    found = reg.execute("search_footprints", {"query": "Test"})
    assert found.success and "MyLib:Test_0603" in found.output

    res = reg.execute(
        "place_footprint",
        {
            "footprint": "MyLib:Test_0603",
            "reference": "R1",
            "value": "10k",
            "x": 10,
            "y": 20,
            "rotation": 90,
            "layer": "F.Cu",
        },
    )
    assert res.success, res.error
    fp = env["board"].footprints[0]
    assert fp.GetReference() == "R1"
    assert fp.GetValue() == "10k"
    assert fp.GetPosition().x == 10_000_000
    assert fp.GetPosition().y == 20_000_000
    assert fp.GetOrientationDegrees() == 90
    assert fp.GetLayer() == env["mod"].F_Cu
    assert env["fk"].saved_boards  # 自动保存
    assert env["fk"].refresh_count >= 1

    # 放到背面
    res = reg.execute(
        "place_footprint",
        {"footprint": "MyLib:Test_0603", "reference": "R2", "x": 30, "y": 20, "layer": "B.Cu"},
    )
    assert res.success, res.error
    fp2 = env["board"].footprints[1]
    assert fp2.IsFlipped() and fp2.GetLayer() == env["mod"].B_Cu

    # 不存在的封装
    bad = reg.execute("place_footprint", {"footprint": "Nope:Missing", "x": 0, "y": 0})
    assert not bad.success and "找不到封装" in bad.error


def test_move_rotate_value_pads_delete(env):
    reg = env["reg"]
    reg.execute(
        "place_footprint",
        {"footprint": "MyLib:Test_0603", "reference": "R1", "value": "10k", "x": 10, "y": 10},
    )
    res = reg.execute("move_footprint", {"reference": "R1", "x": 25, "y": 15, "rotation": 45})
    assert res.success, res.error
    fp = env["board"].footprints[0]
    assert fp.GetPosition().x == 25_000_000
    assert fp.GetOrientationDegrees() == 45

    res = reg.execute("rotate_footprint", {"reference": "R1", "angle": 90, "relative": True})
    assert res.success
    assert env["board"].footprints[0].GetOrientationDegrees() == 135

    res = reg.execute("set_footprint_value", {"reference": "R1", "value": "4.7k"})
    assert res.success and env["board"].footprints[0].GetValue() == "4.7k"

    pads = reg.execute("get_footprint_pads", {"reference": "R1"})
    assert pads.success and len(pads.data["pads"]) == 2

    listed = reg.execute("list_footprints", {"filter": "4.7k"})
    assert listed.success and "R1" in listed.output

    deleted = reg.execute("delete_footprint", {"reference": "R1"})
    assert deleted.success and env["board"].footprints == []
    assert not reg.execute("delete_footprint", {"reference": "R1"}).success


def test_tracks_vias_and_zones(env):
    reg = env["reg"]
    track = reg.execute(
        "add_track",
        {
            "start_x": 5, "start_y": 5, "end_x": 15, "end_y": 5,
            "layer": "F.Cu", "width": 0.3, "net": "GND",
        },
    )
    assert track.success, track.error
    assert len(env["board"].tracks) == 1
    t = env["board"].tracks[0]
    assert t.GetStart().x == 5_000_000 and t.GetEnd().x == 15_000_000
    assert t.GetWidth() == 300_000
    assert t.GetNetname() == "GND"

    via = reg.execute("add_via", {"x": 15, "y": 5, "net": "VCC", "size": 0.6, "drill": 0.3})
    assert via.success, via.error
    assert env["board"].tracks[1].GetClass() == "PCB_VIA"
    assert env["board"].tracks[1].GetNetname() == "VCC"

    bad_net = reg.execute(
        "add_track",
        {"start_x": 0, "start_y": 0, "end_x": 1, "end_y": 1, "net": "MISSING"},
    )
    assert not bad_net.success

    listed = reg.execute("list_tracks", {"net": "GND"})
    assert listed.success and "TRACK" in listed.output and len(listed.data["tracks"]) == 1

    zone = reg.execute(
        "add_zone",
        {
            "points": [{"x": 0, "y": 0}, {"x": 40, "y": 0}, {"x": 40, "y": 25}, {"x": 0, "y": 25}],
            "layer": "B.Cu",
            "net": "GND",
            "clearance": 0.25,
        },
    )
    assert zone.success, zone.error
    assert len(env["board"].zones) == 1
    z = env["board"].zones[0]
    assert z.GetNetname() == "GND"
    assert z.Outline().points[0] == (0, 0)
    assert env["board"].fill_count == 1
    assert reg.execute("fill_zones", {}).success
    assert env["board"].fill_count == 2

    assert reg.execute("delete_tracks_by_net", {"net": "GND"}).success
    assert len(env["board"].tracks) == 1  # 只剩 VIA


def test_outline_text_layers_nets(env):
    reg = env["reg"]
    rect = reg.execute("add_board_rect", {"x": 0, "y": 0, "width": 40, "height": 30})
    assert rect.success
    assert len(env["board"].drawings) == 4
    line = reg.execute(
        "add_board_line", {"start_x": 0, "start_y": 0, "end_x": 10, "end_y": 0}
    )
    assert line.success
    text = reg.execute("add_board_text", {"text": "HELLO", "x": 5, "y": 5})
    assert text.success
    assert env["board"].drawings[-1].GetText() == "HELLO"

    outline = reg.execute("get_board_outline", {})
    assert outline.success and len(outline.data["segments"]) == 5
    layers = reg.execute("list_layers", {})
    assert layers.success and any(l["name"] == "F.Cu" for l in layers.data["layers"])
    nets = reg.execute("list_nets", {})
    assert nets.success and "GND" in nets.output


def test_save_drc_and_export(env, monkeypatch):
    reg = env["reg"]
    saved = reg.execute("save_board", {})
    assert saved.success and env["board_path"] in saved.output
    no_path = reg.execute("save_board", {"path": "/tmp/other.kicad_pcb"})
    assert no_path.success

    captured = {}

    def fake_drc(path, refill=False):
        captured["path"] = path
        captured["refill"] = refill
        return {
            "success": True,
            "violation_count": 2,
            "unconnected_count": 1,
            "schematic_parity_count": 0,
            "by_severity": {"error": 1, "warning": 1},
            "violations": [
                {"severity": "error", "description": "Clearance violation"},
                {"severity": "warning", "description": "Silk overlap"},
            ],
        }

    monkeypatch.setattr(kicad_cli, "run_drc", fake_drc)
    drc = reg.execute("run_drc", {"refill": True})
    assert drc.success and captured["refill"] is True
    assert "Clearance violation" in drc.output and "未连接 1" in drc.output

    monkeypatch.setattr(
        kicad_cli,
        "export_board",
        lambda path, fmt, output, layers: {
            "success": True,
            "format": fmt,
            "output": output or f"/tmp/out.{fmt}",
            "layers": layers,
        },
    )
    export = reg.execute("export_board", {"fmt": "svg", "layers": ["F.Cu", "Edge.Cuts"]})
    assert export.success and "svg" in export.output


def test_execute_code_tool(env):
    reg = env["reg"]
    reg.execute(
        "place_footprint",
        {"footprint": "MyLib:Test_0603", "reference": "R1", "value": "10k", "x": 5, "y": 5},
    )
    res = reg.execute(
        "execute_code",
        {"code": "fp = board.FindFootprintByReference('R1')\nfp.SetValue('22k')\nprint('done')"},
    )
    assert res.success, res.error
    assert "done" in res.output
    assert env["board"].footprints[0].GetValue() == "22k"

    blocked = reg.execute("execute_code", {"code": "import os\nos.system('echo hi')"})
    assert not blocked.success and "静态检查" in blocked.error

    failed = reg.execute("execute_code", {"code": "raise ValueError('oops')"})
    assert not failed.success and "oops" in failed.error


def test_capture_viewport_tool(env, monkeypatch, tmp_path):
    from kicad_ai.utils import screenshot

    png = b"\x89PNG\r\n\x1a\nfake"
    monkeypatch.setattr(
        screenshot,
        "capture_frame_png",
        lambda max_width=1024, max_height=768, frame=None: (png, 800, 600),
    )
    reg = env["reg"]
    out = tmp_path / "shot.png"
    res = reg.execute("capture_viewport", {"width": 800, "height": 600, "save_path": str(out)})
    assert res.success, res.error
    assert res.data == {"width": 800, "height": 600, "path": str(out)}
    assert len(res.images) == 1
    assert base64.b64decode(res.images[0]["data"]) == png
    assert out.read_bytes() == png

    monkeypatch.setattr(
        screenshot, "capture_frame_png", lambda max_width=1024, max_height=768, frame=None: None
    )
    fail = reg.execute("capture_viewport", {})
    assert not fail.success


def test_use_skill_tool(env):
    res = env["reg"].execute("use_skill", {"name": "pcb-layout"})
    assert res.success
    assert "get_board_info" in res.output
    bad = env["reg"].execute("use_skill", {"name": "nope"})
    assert not bad.success


def test_document_context_and_executor_validation(env):
    reg = env["reg"]
    reg.execute(
        "place_footprint",
        {"footprint": "MyLib:Test_0603", "reference": "R1", "value": "10k", "x": 12, "y": 13},
    )
    ctx = get_document_context()
    assert "board.kicad_pcb" in ctx
    assert "R1" in ctx
    assert "GND" in ctx

    assert executor.validate_code("import pcbnew\nboard = pcbnew.GetBoard()") == []
    warnings = executor.validate_code("import subprocess\nsubprocess.run(['ls'])")
    assert warnings and "subprocess" in warnings[0]
    assert executor.validate_code_only("x = (").success is False
    assert executor.validate_code_only("x = 1").success is True
    blocks = executor.extract_code_blocks("a\n```python\nprint(1)\n```\nb")
    assert blocks == ["print(1)"]
    assert executor.extract_truncated_block("```python\nprint(1)") == "print(1)"
