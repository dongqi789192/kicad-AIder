"""kicad-cli 封装：DRC / ERC / 制造文件导出 / 网表导出。"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile


def find_kicad_cli() -> str | None:
    """定位 kicad-cli 可执行文件。"""
    env = os.environ.get("KICAD_CLI")
    if env and os.path.isfile(env):
        return env
    found = shutil.which("kicad-cli")
    if found:
        return found
    candidates: list[str] = []
    if sys.platform.startswith("win"):
        for ver in ("10.0", "9.0", "8.0", "7.0"):
            candidates.append(rf"C:\Program Files\KiCad\{ver}\bin\kicad-cli.exe")
    elif sys.platform == "darwin":
        candidates.append("/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli")
    else:
        candidates.extend(
            [
                "/usr/bin/kicad-cli",
                "/usr/local/bin/kicad-cli",
                "/var/lib/flatpak/exports/bin/org.kicad.KiCad",
            ]
        )
    for candidate in candidates:
        if os.path.isfile(candidate):
            return candidate
    return None


def run_cli(args: list[str], timeout: int = 180) -> dict:
    """执行 kicad-cli 命令，返回结果字典。"""
    cli = find_kicad_cli()
    if not cli:
        return {
            "success": False,
            "error": "未找到 kicad-cli。请确认 KiCad 已安装，或设置环境变量 KICAD_CLI。",
            "stdout": "",
            "stderr": "",
            "returncode": -1,
        }
    command = [cli] + args
    try:
        proc = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout,
            **({"creationflags": 0x08000000} if sys.platform.startswith("win") else {}),
        )
        return {
            "success": proc.returncode == 0,
            "stdout": proc.stdout,
            "stderr": proc.stderr,
            "returncode": proc.returncode,
            "command": " ".join(command),
        }
    except subprocess.TimeoutExpired:
        return {
            "success": False,
            "error": f"kicad-cli 执行超时（{timeout}s）",
            "stdout": "",
            "stderr": "",
            "returncode": -1,
            "command": " ".join(command),
        }
    except OSError as exc:
        return {
            "success": False,
            "error": f"无法执行 kicad-cli: {exc}",
            "stdout": "",
            "stderr": "",
            "returncode": -1,
            "command": " ".join(command),
        }


def get_version() -> str:
    result = run_cli(["--version"], timeout=20)
    if result.get("success"):
        return result.get("stdout", "").strip()
    return ""


def _summarize_report(data: dict, kind: str) -> dict:
    """汇总 DRC/ERC JSON 报告。"""
    violations = data.get("violations") or []
    unconnected = data.get("unconnected_items") or []
    parity = data.get("schematic_parity") or []
    by_severity: dict[str, int] = {}
    items = []
    for v in violations:
        severity = str(v.get("severity", "unknown")).lower()
        by_severity[severity] = by_severity.get(severity, 0) + 1
        items.append(
            {
                "type": v.get("type", ""),
                "severity": severity,
                "description": v.get("description", ""),
                "items": [
                    {
                        "description": it.get("description", ""),
                        "pos": it.get("pos"),
                    }
                    for it in (v.get("items") or [])
                ][:4],
            }
        )
    for u in unconnected:
        items.append(
            {
                "type": "unconnected_items",
                "severity": "unconnected",
                "description": u.get("description", str(u)),
                "items": [],
            }
        )
    return {
        "kind": kind,
        "violation_count": len(violations),
        "unconnected_count": len(unconnected),
        "schematic_parity_count": len(parity),
        "by_severity": by_severity,
        "violations": items[:80],
        "truncated": len(items) > 80,
    }


def run_drc(board_path: str, refill: bool = False) -> dict:
    """运行 PCB DRC，返回解析后的报告。"""
    if not board_path or not os.path.isfile(board_path):
        return {"success": False, "error": f"板子文件不存在: {board_path}"}
    fd, report_path = tempfile.mkstemp(suffix=".json", prefix="kicad_ai_drc_")
    os.close(fd)
    try:
        args = ["pcb", "drc", "--format", "json", "--output", report_path]
        if refill:
            args.append("--refill-zones")
        args.append(board_path)
        result = run_cli(args)
        if not result.get("success") and not os.path.isfile(report_path):
            return {"success": False, "error": result.get("error") or result.get("stderr") or "DRC 失败"}
        with open(report_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        summary = _summarize_report(data, "drc")
        summary["success"] = True
        return summary
    except Exception as exc:
        return {"success": False, "error": f"DRC 执行失败: {exc}"}
    finally:
        try:
            os.remove(report_path)
        except OSError:
            pass


def run_erc(sch_path: str) -> dict:
    """运行原理图 ERC，返回解析后的报告。"""
    if not sch_path or not os.path.isfile(sch_path):
        return {"success": False, "error": f"原理图文件不存在: {sch_path}"}
    fd, report_path = tempfile.mkstemp(suffix=".json", prefix="kicad_ai_erc_")
    os.close(fd)
    try:
        args = ["sch", "erc", "--format", "json", "--output", report_path, sch_path]
        result = run_cli(args)
        if not result.get("success") and not os.path.isfile(report_path):
            return {"success": False, "error": result.get("error") or result.get("stderr") or "ERC 失败"}
        with open(report_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        # ERC 报告的 sheet 结构可能嵌套；尽量兼容
        if isinstance(data, dict) and "sheets" in data:
            flat = {"violations": []}
            for sheet in data.get("sheets") or []:
                flat["violations"].extend(sheet.get("violations") or [])
            data = flat
        summary = _summarize_report(data, "erc")
        summary["success"] = True
        return summary
    except Exception as exc:
        return {"success": False, "error": f"ERC 执行失败: {exc}"}
    finally:
        try:
            os.remove(report_path)
        except OSError:
            pass


def export_board(
    board_path: str,
    fmt: str = "gerbers",
    output: str | None = None,
    layers: list[str] | None = None,
) -> dict:
    """导出 PCB 文件。``fmt`` 支持 gerbers / svg / pdf / step / pos / dxf / drill。"""
    if not board_path or not os.path.isfile(board_path):
        return {"success": False, "error": f"板子文件不存在: {board_path}"}
    fmt = (fmt or "gerbers").lower()
    if not output:
        base = os.path.splitext(board_path)[0]
        defaults = {
            "gerbers": base + "_gerbers",
            "drill": base + "_gerbers",
            "svg": base + ".svg",
            "pdf": base + ".pdf",
            "step": base + ".step",
            "pos": base + "_pos.csv",
            "dxf": base + ".dxf",
        }
        output = defaults.get(fmt, base + "_" + fmt)

    layer_arg = []
    if layers:
        layer_arg = ["--layers", ",".join(layers)]

    if fmt in ("gerbers", "gerber"):
        os.makedirs(output, exist_ok=True)
        args = ["pcb", "export", "gerbers", "--output", output, board_path]
    elif fmt == "drill":
        os.makedirs(output, exist_ok=True)
        args = ["pcb", "export", "drill", "--output", output, board_path]
    elif fmt == "svg":
        args = ["pcb", "export", "svg", "--output", output] + layer_arg + [board_path]
    elif fmt == "pdf":
        args = ["pcb", "export", "pdf", "--output", output] + layer_arg + [board_path]
    elif fmt == "step":
        args = ["pcb", "export", "step", "--output", output, board_path]
    elif fmt == "pos":
        args = ["pcb", "export", "pos", "--format", "csv", "--output", output, board_path]
    elif fmt == "dxf":
        args = ["pcb", "export", "dxf", "--output", output] + layer_arg + [board_path]
    else:
        return {"success": False, "error": f"不支持的导出格式: {fmt}"}

    result = run_cli(args)
    if result.get("success"):
        return {
            "success": True,
            "format": fmt,
            "output": output,
            "stdout": result.get("stdout", ""),
        }
    return {
        "success": False,
        "error": result.get("error") or result.get("stderr") or result.get("stdout") or "导出失败",
    }


def export_schematic(
    sch_path: str,
    fmt: str = "netlist",
    output: str | None = None,
) -> dict:
    """导出原理图：netlist / bom / svg / pdf。"""
    if not sch_path or not os.path.isfile(sch_path):
        return {"success": False, "error": f"原理图文件不存在: {sch_path}"}
    fmt = (fmt or "netlist").lower()
    base = os.path.splitext(sch_path)[0]
    if not output:
        defaults = {
            "netlist": base + ".net",
            "bom": base + "_bom.csv",
            "svg": base + "_sch_svg",
            "pdf": base + ".pdf",
        }
        output = defaults.get(fmt, base + "_" + fmt)
    if fmt == "netlist":
        args = [
            "sch",
            "export",
            "netlist",
            "--format",
            "kicadsexpr",
            "--output",
            output,
            sch_path,
        ]
    elif fmt == "bom":
        args = ["sch", "export", "bom", "--output", output, sch_path]
    elif fmt == "svg":
        os.makedirs(output, exist_ok=True)
        args = ["sch", "export", "svg", "--output", output, sch_path]
    elif fmt == "pdf":
        args = ["sch", "export", "pdf", "--output", output, sch_path]
    else:
        return {"success": False, "error": f"不支持的原理图导出格式: {fmt}"}
    result = run_cli(args)
    if result.get("success"):
        return {"success": True, "format": fmt, "output": output}
    return {
        "success": False,
        "error": result.get("error") or result.get("stderr") or result.get("stdout") or "导出失败",
    }
