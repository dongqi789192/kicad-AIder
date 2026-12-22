"""原理图（.kicad_sch）读写工具。

KiCad 的原理图是 S 表达式文本文件。本模块使用自带的 ``sexpr`` 解析器读取
符号、标签、导线、层次页，并支持：
  - 添加文本注释 / 网络标签 / 导线 / 节点；
  - 从符号库向原理图添加元件（自动注入 lib_symbols 定义与实例）；
  - 修改元件属性、删除元件；
  - 调用 kicad-cli 运行 ERC 与导出网表。
"""

from __future__ import annotations

import os
import re
import uuid
from typing import Any

from . import kicad_cli, library, sexpr
from .registry import ToolDefinition, ToolParam, ToolResult


# ── 基础辅助 ────────────────────────────────────────────────────

def find_schematic_path(board=None, explicit: str | None = None) -> str | None:
    """定位与当前板子关联的原理图文件。"""
    if explicit and os.path.isfile(explicit):
        return explicit
    board_path = None
    if board is not None:
        try:
            board_path = board.GetFileName()
        except Exception:
            board_path = None
    if not board_path:
        try:
            import pcbnew

            b = pcbnew.GetBoard()
            board_path = b.GetFileName() if b is not None else None
        except Exception:
            board_path = None
    if board_path:
        stem = os.path.splitext(board_path)[0]
        candidate = stem + ".kicad_sch"
        if os.path.isfile(candidate):
            return candidate
        project_dir = os.path.dirname(os.path.abspath(board_path))
        if os.path.isdir(project_dir):
            schs = [
                os.path.join(project_dir, name)
                for name in os.listdir(project_dir)
                if name.endswith(".kicad_sch")
            ]
            if len(schs) == 1:
                return schs[0]
    return None


def _read(path: str) -> str:
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def _write(path: str, text: str) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def _new_uuid() -> str:
    return str(uuid.uuid4())


def _fmt(value: float) -> str:
    """格式化坐标/数值，去掉多余的 0。"""
    text = f"{float(value):.4f}".rstrip("0").rstrip(".")
    return text or "0"


def _symbol_properties(node) -> dict[str, str]:
    props: dict[str, str] = {}
    for prop in sexpr.children(node, "property"):
        if len(prop) >= 3:
            props[str(prop[1])] = str(prop[2])
    return props


def _symbol_at(node) -> tuple[float, float, float]:
    at = sexpr.first_child(node, "at")
    if at is None:
        return 0.0, 0.0, 0.0
    try:
        x = float(at[1]) if len(at) > 1 else 0.0
        y = float(at[2]) if len(at) > 2 else 0.0
        rot = float(at[3]) if len(at) > 3 else 0.0
        return x, y, rot
    except (TypeError, ValueError):
        return 0.0, 0.0, 0.0


def _root_uuid(root) -> str:
    value = sexpr.child_value(root, "uuid")
    return str(value) if value else ""


def _project_name(path: str) -> str:
    return os.path.splitext(os.path.basename(path))[0]


def parse_schematic(path: str) -> dict:
    """解析原理图并返回结构化信息。"""
    text = _read(path)
    root = sexpr.parse_one(text)
    title_block = sexpr.first_child(root, "title_block")
    title = {}
    if title_block is not None:
        for key in ("title", "date", "rev", "company"):
            value = sexpr.child_value(title_block, key)
            if value is not None:
                title[key] = str(value)
        comments = []
        for comment in sexpr.children(title_block, "comment"):
            if len(comment) >= 2:
                comments.append(str(comment[1]))
        if comments:
            title["comments"] = comments

    symbols = []
    for node in sexpr.children(root, "symbol"):
        props = _symbol_properties(node)
        lib_id = str(sexpr.child_value(node, "lib_id", ""))
        x, y, rot = _symbol_at(node)
        pins = [str(p[1]) for p in sexpr.children(node, "pin") if len(p) > 1]
        symbols.append(
            {
                "reference": props.get("Reference", ""),
                "value": props.get("Value", ""),
                "footprint": props.get("Footprint", ""),
                "lib_id": lib_id,
                "x": x,
                "y": y,
                "rotation": rot,
                "unit": sexpr.child_value(node, "unit", 1),
                "pins": pins,
                "uuid": str(sexpr.child_value(node, "uuid", "")),
            }
        )

    labels = []
    for kind in ("label", "global_label", "hierarchical_label"):
        for node in sexpr.children(root, kind):
            if len(node) < 2:
                continue
            x, y, rot = _symbol_at(node)
            labels.append(
                {"type": kind, "name": str(node[1]), "x": x, "y": y, "rotation": rot}
            )

    wires = []
    for node in sexpr.children(root, "wire"):
        pts = sexpr.first_child(node, "pts")
        points = []
        if pts is not None:
            for xy in sexpr.children(pts, "xy"):
                if len(xy) >= 3:
                    try:
                        points.append((float(xy[1]), float(xy[2])))
                    except (TypeError, ValueError):
                        pass
        wires.append({"points": points, "uuid": str(sexpr.child_value(node, "uuid", ""))})

    sheets = []
    for node in sexpr.children(root, "sheet"):
        props = _symbol_properties(node)
        x, y, rot = _symbol_at(node)
        size = sexpr.first_child(node, "size")
        w = float(size[1]) if size is not None and len(size) > 1 else 0.0
        h = float(size[2]) if size is not None and len(size) > 2 else 0.0
        sheets.append(
            {
                "name": props.get("Sheetname", ""),
                "file": props.get("Sheetfile", ""),
                "x": x,
                "y": y,
                "width": w,
                "height": h,
            }
        )

    texts = []
    for node in sexpr.children(root, "text"):
        if len(node) < 2:
            continue
        x, y, rot = _symbol_at(node)
        texts.append({"text": str(node[1]), "x": x, "y": y, "rotation": rot})

    junctions = []
    for node in sexpr.children(root, "junction"):
        x, y, _rot = _symbol_at(node)
        junctions.append((x, y))

    return {
        "path": path,
        "uuid": _root_uuid(root),
        "paper": str(sexpr.child_value(root, "paper", "")),
        "title_block": title,
        "symbols": symbols,
        "labels": labels,
        "wires": wires,
        "sheets": sheets,
        "texts": texts,
        "junctions": junctions,
        "symbol_count": len(symbols),
        "wire_count": len(wires),
        "label_count": len(labels),
        "sheet_count": len(sheets),
    }


def get_schematic_summary(path: str) -> dict:
    """轻量摘要（供文档上下文使用）。"""
    info = parse_schematic(path)
    return {
        "symbol_count": info["symbol_count"],
        "wire_count": info["wire_count"],
        "label_count": info["label_count"],
        "sheet_count": info["sheet_count"],
    }


# ── 追加类操作 ──────────────────────────────────────────────────

def _append_item(path: str, snippet: str) -> None:
    text = _read(path)
    new_text = sexpr.insert_before_close(text, snippet)
    _write(path, new_text)


def add_text(path: str, text_value: str, x: float, y: float, rotation: float = 0) -> dict:
    snippet = (
        f'(text "{_escape(text_value)}" '
        f"(at {_fmt(x)} {_fmt(y)} {_fmt(rotation)}) "
        f"(effects (font (size 1.27 1.27))) (uuid {_new_uuid()}))"
    )
    _append_item(path, snippet)
    return {"text": text_value, "x": x, "y": y}


def _escape(value: str) -> str:
    return (
        str(value)
        .replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
    )


def add_label(path: str, name: str, x: float, y: float, rotation: float = 0) -> dict:
    snippet = (
        f'(label "{_escape(name)}" (at {_fmt(x)} {_fmt(y)} {_fmt(rotation)}) '
        f"(effects (font (size 1.27 1.27)) (justify left bottom)) "
        f"(uuid {_new_uuid()}))"
    )
    _append_item(path, snippet)
    return {"name": name, "x": x, "y": y}


def add_wire(path: str, points: list[tuple[float, float]]) -> dict:
    if len(points) < 2:
        raise ValueError("导线至少需要两个点")
    segments = []
    for (x1, y1), (x2, y2) in zip(points, points[1:]):
        snippet = (
            f"(wire (pts (xy {_fmt(x1)} {_fmt(y1)}) (xy {_fmt(x2)} {_fmt(y2)})) "
            f"(stroke (width 0) (type default)) (uuid {_new_uuid()}))"
        )
        _append_item(path, snippet)
        segments.append([(x1, y1), (x2, y2)])
    return {"segments": segments}


def add_junction(path: str, x: float, y: float) -> dict:
    snippet = (
        f"(junction (at {_fmt(x)} {_fmt(y)}) (diameter 0) (color 0 0 0 0) "
        f"(uuid {_new_uuid()}))"
    )
    _append_item(path, snippet)
    return {"x": x, "y": y}


# ── 元件添加 / 修改 / 删除 ──────────────────────────────────────

def _load_symbol_node(lib_id: str, project_dir: str | None):
    """加载符号定义；若符号通过 extends 派生，合并父符号的图形与引脚。"""
    node = library.get_symbol_node(lib_id, project_dir)
    if node is None:
        return None, None
    lib_name = lib_id.split(":", 1)[0]
    extends = sexpr.child_value(node, "extends")
    if extends:
        parent_id = f"{lib_name}:{extends}"
        parent = library.get_symbol_node(parent_id, project_dir)
        if parent is not None:
            merged = sexpr.Node()
            merged.append("symbol")
            merged.append(sexpr.QStr(lib_id))
            # 保留子符号属性（覆盖父符号同名属性）
            child_props = {str(p[1]): p for p in sexpr.children(node, "property") if len(p) >= 2}
            for item in parent[2:]:
                if isinstance(item, list) and sexpr.head(item) == "property" and len(item) >= 2:
                    name = str(item[1])
                    if name in child_props:
                        merged.append(child_props.pop(name))
                    else:
                        merged.append(item)
                elif isinstance(item, list) and sexpr.head(item) == "extends":
                    continue
                else:
                    merged.append(item)
            for item in node[2:]:
                if isinstance(item, list) and sexpr.head(item) == "property" and len(item) >= 2:
                    if str(item[1]) in child_props:
                        merged.append(item)
            return merged, parent
    return node, None


def _rename_lib_symbol(node, lib_id: str) -> sexpr.Node:
    """把库符号定义转换为原理图 lib_symbols 条目（名称改为 Library:Symbol）。"""
    sym_name = lib_id.split(":", 1)[1] if ":" in lib_id else lib_id
    out = sexpr.Node()
    out.append("symbol")
    out.append(sexpr.QStr(lib_id))
    for item in node[2:]:
        if isinstance(item, list) and sexpr.head(item) == "extends":
            continue
        if isinstance(item, list) and sexpr.head(item) == "symbol" and len(item) > 1:
            original = str(item[1])
            parts = original.rsplit("_", 2)
            if len(parts) == 3 and parts[1].isdigit() and parts[2].isdigit():
                new_name = f"{sym_name}_{parts[1]}_{parts[2]}"
            else:
                new_name = original
            sub = sexpr.Node()
            sub.append("symbol")
            sub.append(sexpr.QStr(new_name))
            sub.extend(item[2:])
            out.append(sub)
        else:
            out.append(item)
    return out


def _extract_pins(lib_node, unit: int = 1) -> list[str]:
    """提取指定单元（含公共单元 0）的引脚编号。"""
    pins: list[str] = []
    for sub in sexpr.children(lib_node, "symbol"):
        if len(sub) < 2:
            continue
        name = str(sub[1])
        parts = name.rsplit("_", 2)
        sub_unit = int(parts[1]) if len(parts) == 3 and parts[1].isdigit() else 0
        if sub_unit not in (0, unit):
            continue
        for pin in sexpr.children(sub, "pin"):
            number = sexpr.child_value(pin, "number")
            if number is not None and str(number) not in pins:
                pins.append(str(number))
    return pins


def _next_reference(root, prefix: str) -> str:
    """根据现有位号生成下一个编号。"""
    max_num = 0
    pattern = re.compile(rf"^{re.escape(prefix)}(\d+)$")
    for node in sexpr.children(root, "symbol"):
        props = _symbol_properties(node)
        ref = props.get("Reference", "")
        match = pattern.match(ref)
        if match:
            max_num = max(max_num, int(match.group(1)))
    if prefix.startswith("#"):
        return f"{prefix}{max_num + 1:02d}"
    return f"{prefix}{max_num + 1}"


def _has_lib_symbol(root, lib_id: str) -> bool:
    lib_symbols = sexpr.first_child(root, "lib_symbols")
    if lib_symbols is None:
        return False
    for sym in sexpr.children(lib_symbols, "symbol"):
        if len(sym) > 1 and str(sym[1]) == lib_id:
            return True
    return False


def _insert_lib_symbol(text: str, lib_id: str, lib_entry) -> str:
    root = sexpr.parse_one(text)
    lib_symbols = sexpr.first_child(root, "lib_symbols")
    dumped = sexpr.dump(lib_entry)
    if lib_symbols is not None:
        idx = lib_symbols.end - 1
        return text[:idx].rstrip() + "\n    " + dumped + "\n  " + text[idx:]
    idx = root.end - 1
    return text[:idx].rstrip() + f"\n  (lib_symbols\n    {dumped}\n  )\n" + text[idx:]


def add_component(
    path: str,
    lib_id: str,
    reference: str = "",
    value: str = "",
    footprint: str = "",
    x: float = 0.0,
    y: float = 0.0,
    rotation: float = 0.0,
    unit: int = 1,
) -> dict:
    """从符号库添加一个元件实例到原理图。"""
    if ":" not in (lib_id or ""):
        raise ValueError("lib_id 必须为 'Library:Symbol' 形式，例如 Device:R")
    project_dir = os.path.dirname(os.path.abspath(path))
    lib_node, _parent = _load_symbol_node(lib_id, project_dir)
    if lib_node is None:
        raise ValueError(f"符号库中找不到 {lib_id}（请确认 sym-lib-table 与符号库路径）")

    text = _read(path)
    root = sexpr.parse_one(text)
    root_uuid = _root_uuid(root)
    if not root_uuid:
        root_uuid = _new_uuid()
        text = sexpr.insert_before_close(text, f'(uuid {root_uuid})')
        root = sexpr.parse_one(text)

    lib_props = _symbol_properties(lib_node)
    ref_prefix = lib_props.get("Reference", "U").rstrip("0123456789") or "U"
    is_power = bool(sexpr.first_child(lib_node, "power"))
    if not reference:
        reference = _next_reference(root, ref_prefix)
    if not value:
        value = lib_props.get("Value", "") if not is_power else lib_id.split(":", 1)[1]
    if not value:
        value = lib_id.split(":", 1)[1]
    if not footprint:
        footprint = lib_props.get("Footprint", "")
    datasheet = lib_props.get("Datasheet", "~")
    in_bom = str(sexpr.child_value(lib_node, "in_bom", "yes"))
    on_board = str(sexpr.child_value(lib_node, "on_board", "yes"))

    pins = _extract_pins(lib_node, unit)
    pin_lines = "\n".join(f'    (pin "{p}" (uuid {_new_uuid()}))' for p in pins)
    ref_at = (x, y - 2.54, 0)
    val_at = (x, y + 2.54, 0)
    instance = (
        f'(symbol (lib_id "{lib_id}") (at {_fmt(x)} {_fmt(y)} {_fmt(rotation)}) '
        f"(unit {unit})\n"
        f"    (in_bom {in_bom}) (on_board {on_board}) (dnp no)\n"
        f"    (uuid {_new_uuid()})\n"
        f'    (property "Reference" "{_escape(reference)}" (at {_fmt(ref_at[0])} {_fmt(ref_at[1])} {_fmt(ref_at[2])}) '
        f"(effects (font (size 1.27 1.27))))\n"
        f'    (property "Value" "{_escape(value)}" (at {_fmt(val_at[0])} {_fmt(val_at[1])} {_fmt(val_at[2])}) '
        f"(effects (font (size 1.27 1.27))))\n"
        f'    (property "Footprint" "{_escape(footprint)}" (at {_fmt(x)} {_fmt(y)} 0) '
        f"(effects (font (size 1.27 1.27)) hide))\n"
        f'    (property "Datasheet" "{_escape(datasheet)}" (at {_fmt(x)} {_fmt(y)} 0) '
        f"(effects (font (size 1.27 1.27)) hide))\n"
        f"{pin_lines}\n"
        f'    (instances (project "{_escape(_project_name(path))}" '
        f'(path "/{root_uuid}" (reference "{_escape(reference)}") (unit {unit}))))'
        f"\n  )"
    )

    if not _has_lib_symbol(root, lib_id):
        lib_entry = _rename_lib_symbol(lib_node, lib_id)
        text = _insert_lib_symbol(text, lib_id, lib_entry)
    text = sexpr.insert_before_close(text, instance)
    _write(path, text)
    return {
        "reference": reference,
        "value": value,
        "lib_id": lib_id,
        "x": x,
        "y": y,
        "rotation": rotation,
        "unit": unit,
        "pins": pins,
    }


def _find_symbol_node(root, reference: str):
    for node in sexpr.children(root, "symbol"):
        props = _symbol_properties(node)
        if props.get("Reference") == reference:
            return node
    return None


def update_component(
    path: str,
    reference: str,
    value: str | None = None,
    footprint: str | None = None,
) -> dict:
    """修改原理图中元件的 Value / Footprint 属性。"""
    text = _read(path)
    root = sexpr.parse_one(text)
    node = _find_symbol_node(root, reference)
    if node is None:
        raise ValueError(f"原理图中找不到位号 {reference}")
    changed = {}
    for prop in sexpr.children(node, "property"):
        if len(prop) < 3:
            continue
        name = str(prop[1])
        if name == "Value" and value is not None:
            prop[2] = sexpr.QStr(value)
            changed["Value"] = value
        elif name == "Footprint" and footprint is not None:
            prop[2] = sexpr.QStr(footprint)
            changed["Footprint"] = footprint
    new_text = text[: node.start] + sexpr.dump(node) + text[node.end :]
    _write(path, new_text)
    return {"reference": reference, **changed}


def remove_component(path: str, reference: str) -> dict:
    """从原理图删除指定位号的元件。"""
    text = _read(path)

    def _pred(node):
        if sexpr.head(node) != "symbol":
            return False
        return _symbol_properties(node).get("Reference") == reference

    new_text, removed = sexpr.remove_top_level(text, _pred)
    if not removed:
        raise ValueError(f"原理图中找不到位号 {reference}")
    _write(path, new_text)
    return {"reference": reference, "removed": True}


# ── 工具处理函数 ────────────────────────────────────────────────

def _resolve_path(path: str | None) -> str:
    resolved = find_schematic_path(explicit=path)
    if not resolved:
        raise FileNotFoundError(
            "未找到关联的原理图文件。请先保存 PCB 并确保同目录存在 .kicad_sch，或显式传入 path。"
        )
    return resolved


def _handle_get_schematic_info(path: str | None = None) -> ToolResult:
    try:
        resolved = _resolve_path(path)
        info = parse_schematic(resolved)
    except Exception as exc:
        return ToolResult(success=False, error=str(exc))
    lines = [f"原理图: {resolved}"]
    tb = info.get("title_block") or {}
    if tb:
        lines.append("标题栏: " + ", ".join(f"{k}={v}" for k, v in tb.items()))
    lines.append(
        f"统计: 符号 {info['symbol_count']}，导线 {info['wire_count']}，"
        f"标签 {info['label_count']}，层次页 {info['sheet_count']}"
    )
    if info["symbols"]:
        lines.append("符号列表:")
        for s in info["symbols"][:100]:
            lines.append(
                f"  - {s['reference']}: {s['value']} ({s['lib_id']}) @ "
                f"({_fmt(s['x'])}, {_fmt(s['y'])}) rot={_fmt(s['rotation'])}"
                + (f" footprint={s['footprint']}" if s.get("footprint") else "")
            )
    if info["labels"]:
        lines.append("标签: " + ", ".join(f"{l['name']}@({_fmt(l['x'])},{_fmt(l['y'])})" for l in info["labels"][:60]))
    if info["sheets"]:
        lines.append("层次页:")
        for sh in info["sheets"]:
            lines.append(f"  - {sh['name']} -> {sh['file']} @ ({_fmt(sh['x'])}, {_fmt(sh['y'])})")
    return ToolResult(success=True, output="\n".join(lines), data=info)


def _handle_list_schematic_symbols(query: str = "", path: str | None = None) -> ToolResult:
    try:
        resolved = _resolve_path(path)
        info = parse_schematic(resolved)
    except Exception as exc:
        return ToolResult(success=False, error=str(exc))
    q = (query or "").lower()
    symbols = [
        s
        for s in info["symbols"]
        if not q
        or q in s["reference"].lower()
        or q in s["value"].lower()
        or q in s["lib_id"].lower()
    ]
    lines = [f"共 {len(symbols)} 个符号:"]
    for s in symbols[:200]:
        lines.append(
            f"  - {s['reference']}: {s['value']} ({s['lib_id']}) @ "
            f"({_fmt(s['x'])}, {_fmt(s['y'])}) rot={_fmt(s['rotation'])}"
        )
    return ToolResult(success=True, output="\n".join(lines), data={"symbols": symbols})


def _handle_add_schematic_component(
    lib_id: str,
    reference: str = "",
    value: str = "",
    footprint: str = "",
    x: float = 0.0,
    y: float = 0.0,
    rotation: float = 0.0,
    unit: int = 1,
    path: str | None = None,
) -> ToolResult:
    try:
        resolved = _resolve_path(path)
        info = add_component(
            resolved, lib_id, reference, value, footprint, x, y, rotation, int(unit)
        )
    except Exception as exc:
        return ToolResult(success=False, error=str(exc))
    return ToolResult(
        success=True,
        output=(
            f"已添加元件 {info['reference']} ({info['value']}, {info['lib_id']}) "
            f"到 ({_fmt(x)}, {_fmt(y)}) rot={_fmt(rotation)}；文件: {resolved}"
        ),
        data=info,
    )


def _handle_add_schematic_wire(
    points: list, path: str | None = None
) -> ToolResult:
    try:
        resolved = _resolve_path(path)
        parsed = []
        for point in points:
            if isinstance(point, dict):
                parsed.append((float(point["x"]), float(point["y"])))
            else:
                parsed.append((float(point[0]), float(point[1])))
        result = add_wire(resolved, parsed)
    except Exception as exc:
        return ToolResult(success=False, error=str(exc))
    return ToolResult(success=True, output=f"已添加 {len(result['segments'])} 段导线", data=result)


def _handle_add_schematic_label(
    name: str, x: float, y: float, rotation: float = 0, path: str | None = None
) -> ToolResult:
    try:
        resolved = _resolve_path(path)
        result = add_label(resolved, name, float(x), float(y), float(rotation))
    except Exception as exc:
        return ToolResult(success=False, error=str(exc))
    return ToolResult(success=True, output=f"已添加网络标签 {name} @ ({_fmt(x)}, {_fmt(y)})", data=result)


def _handle_add_schematic_text(
    text: str, x: float, y: float, rotation: float = 0, path: str | None = None
) -> ToolResult:
    try:
        resolved = _resolve_path(path)
        result = add_text(resolved, text, float(x), float(y), float(rotation))
    except Exception as exc:
        return ToolResult(success=False, error=str(exc))
    return ToolResult(success=True, output=f"已添加文本注释 @ ({_fmt(x)}, {_fmt(y)})", data=result)


def _handle_update_schematic_component(
    reference: str,
    value: str | None = None,
    footprint: str | None = None,
    path: str | None = None,
) -> ToolResult:
    try:
        resolved = _resolve_path(path)
        result = update_component(resolved, reference, value, footprint)
    except Exception as exc:
        return ToolResult(success=False, error=str(exc))
    return ToolResult(success=True, output=f"已更新元件 {reference}: {result}", data=result)


def _handle_remove_schematic_component(reference: str, path: str | None = None) -> ToolResult:
    try:
        resolved = _resolve_path(path)
        remove_component(resolved, reference)
    except Exception as exc:
        return ToolResult(success=False, error=str(exc))
    return ToolResult(success=True, output=f"已从原理图删除 {reference}")


def _handle_run_erc(path: str | None = None) -> ToolResult:
    try:
        resolved = _resolve_path(path)
        report = kicad_cli.run_erc(resolved)
    except Exception as exc:
        return ToolResult(success=False, error=str(exc))
    if not report.get("success"):
        return ToolResult(success=False, error=report.get("error", "ERC 失败"))
    lines = [
        f"ERC 完成: 违规 {report.get('violation_count', 0)} 条 "
        f"(按严重级别 {report.get('by_severity', {})})"
    ]
    for v in report.get("violations", [])[:40]:
        lines.append(f"  - [{v['severity']}] {v['description']}")
    return ToolResult(success=True, output="\n".join(lines), data=report)


def _handle_export_netlist(output: str | None = None, path: str | None = None) -> ToolResult:
    try:
        resolved = _resolve_path(path)
        result = kicad_cli.export_schematic(resolved, "netlist", output)
    except Exception as exc:
        return ToolResult(success=False, error=str(exc))
    if not result.get("success"):
        return ToolResult(success=False, error=result.get("error", "网表导出失败"))
    return ToolResult(success=True, output=f"网表已导出到 {result['output']}", data=result)


# ── 工具定义 ────────────────────────────────────────────────────

SCHEMATIC_TOOLS = [
    ToolDefinition(
        name="get_schematic_info",
        description="读取当前项目关联的原理图：标题栏、符号列表、网络标签、导线、层次页。",
        category="schematic",
        parameters=[ToolParam("path", "string", "原理图文件路径（可选，默认自动查找）", required=False)],
        handler=_handle_get_schematic_info,
    ),
    ToolDefinition(
        name="list_schematic_symbols",
        description="列出原理图中的符号（可按位号/值/库名过滤）。",
        category="schematic",
        parameters=[
            ToolParam("query", "string", "过滤关键字（位号/值/符号名）", required=False, default=""),
            ToolParam("path", "string", "原理图文件路径（可选）", required=False),
        ],
        handler=_handle_list_schematic_symbols,
    ),
    ToolDefinition(
        name="add_schematic_component",
        description="从 KiCad 符号库向原理图添加一个元件（自动注入 lib_symbols 定义与引脚）。",
        category="schematic",
        parameters=[
            ToolParam("lib_id", "string", "符号 ID，如 Device:R、Device:C、power:GND"),
            ToolParam("reference", "string", "位号（如 R1）；留空自动编号", required=False, default=""),
            ToolParam("value", "string", "元件值（如 10k）；留空使用符号默认值", required=False, default=""),
            ToolParam("footprint", "string", "封装名（如 Resistor_SMD:R_0603_1608Metric）", required=False, default=""),
            ToolParam("x", "number", "X 坐标（mm）", default=0),
            ToolParam("y", "number", "Y 坐标（mm）", default=0),
            ToolParam("rotation", "number", "旋转角度（度）", required=False, default=0),
            ToolParam("unit", "integer", "单元编号（多单元符号）", required=False, default=1),
            ToolParam("path", "string", "原理图文件路径（可选）", required=False),
        ],
        handler=_handle_add_schematic_component,
    ),
    ToolDefinition(
        name="add_schematic_wire",
        description="在原理图中添加导线（支持折线，多个点依次连接）。",
        category="schematic",
        parameters=[
            ToolParam(
                "points",
                "array",
                "导线顶点列表，如 [{\"x\":10,\"y\":20},{\"x\":30,\"y\":20}]（mm）",
                items={"type": "object", "properties": {"x": {"type": "number"}, "y": {"type": "number"}}},
            ),
            ToolParam("path", "string", "原理图文件路径（可选）", required=False),
        ],
        handler=_handle_add_schematic_wire,
    ),
    ToolDefinition(
        name="add_schematic_label",
        description="在原理图指定位置添加本地网络标签。",
        category="schematic",
        parameters=[
            ToolParam("name", "string", "网络名称"),
            ToolParam("x", "number", "X 坐标（mm）"),
            ToolParam("y", "number", "Y 坐标（mm）"),
            ToolParam("rotation", "number", "旋转角度（度）", required=False, default=0),
            ToolParam("path", "string", "原理图文件路径（可选）", required=False),
        ],
        handler=_handle_add_schematic_label,
    ),
    ToolDefinition(
        name="add_schematic_text",
        description="在原理图中添加文本注释。",
        category="schematic",
        parameters=[
            ToolParam("text", "string", "注释文本"),
            ToolParam("x", "number", "X 坐标（mm）"),
            ToolParam("y", "number", "Y 坐标（mm）"),
            ToolParam("rotation", "number", "旋转角度（度）", required=False, default=0),
            ToolParam("path", "string", "原理图文件路径（可选）", required=False),
        ],
        handler=_handle_add_schematic_text,
    ),
    ToolDefinition(
        name="update_schematic_component",
        description="修改原理图元件的 Value 或 Footprint 属性。",
        category="schematic",
        parameters=[
            ToolParam("reference", "string", "元件位号，如 R1"),
            ToolParam("value", "string", "新的元件值", required=False),
            ToolParam("footprint", "string", "新的封装名", required=False),
            ToolParam("path", "string", "原理图文件路径（可选）", required=False),
        ],
        handler=_handle_update_schematic_component,
    ),
    ToolDefinition(
        name="remove_schematic_component",
        description="从原理图删除指定元件。",
        category="schematic",
        parameters=[
            ToolParam("reference", "string", "元件位号"),
            ToolParam("path", "string", "原理图文件路径（可选）", required=False),
        ],
        handler=_handle_remove_schematic_component,
    ),
    ToolDefinition(
        name="run_erc",
        description="使用 kicad-cli 对原理图运行电气规则检查（ERC）并返回违规摘要。",
        category="schematic",
        parameters=[ToolParam("path", "string", "原理图文件路径（可选）", required=False)],
        handler=_handle_run_erc,
    ),
    ToolDefinition(
        name="export_netlist",
        description="使用 kicad-cli 从原理图导出 KiCad 网表文件。",
        category="schematic",
        parameters=[
            ToolParam("output", "string", "输出文件路径（可选）", required=False),
            ToolParam("path", "string", "原理图文件路径（可选）", required=False),
        ],
        handler=_handle_export_netlist,
    ),
]
