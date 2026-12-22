"""KiCad PCB 操作工具（基于 pcbnew API）。

覆盖板子检查、封装放置/移动/旋转/删除、走线与过孔、铺铜、板框/文字、
DRC、制造文件导出、截图、代码执行与技能加载。
"""

from __future__ import annotations

import os
from typing import Any

from . import kicad_cli, library
from .registry import ToolDefinition, ToolParam, ToolResult
from .units import (
    autosave,
    find_net,
    get_board,
    get_footprint,
    get_layer_id,
    get_orientation,
    mm_to_nm,
    nm_to_mm,
    refresh,
    set_orientation,
)


def _require_board():
    board = get_board()
    if board is None:
        raise RuntimeError("当前没有打开的 PCB 板（请先在 KiCad PCB 编辑器中打开或新建板子）")
    return board


def _project_dir(board) -> str | None:
    try:
        path = board.GetFileName()
        if path:
            return os.path.dirname(os.path.abspath(path))
    except Exception:
        pass
    return None


def _fmt(value: float, digits: int = 2) -> str:
    try:
        return f"{float(value):.{digits}f}"
    except (TypeError, ValueError):
        return str(value)


def _fp_layer_name(board, fp) -> str:
    try:
        return board.GetLayerName(fp.GetLayer())
    except Exception:
        return str(fp.GetLayer())


def _fp_name(fp) -> str:
    try:
        fpid = fp.GetFPID()
        lib = str(fpid.GetLibNickname())
        item = str(fpid.GetLibItemName())
        return f"{lib}:{item}" if lib else item
    except Exception:
        return "?"


def _fp_summary(board, fp) -> dict:
    pos = fp.GetPosition()
    return {
        "reference": fp.GetReference(),
        "value": fp.GetValue(),
        "footprint": _fp_name(fp),
        "x": round(nm_to_mm(pos.x), 3),
        "y": round(nm_to_mm(pos.y), 3),
        "rotation": round(get_orientation(fp), 2),
        "layer": _fp_layer_name(board, fp),
    }


def _mutated(board) -> None:
    """修改板子后的统一收尾：自动保存 + 刷新。"""
    autosave(board)
    refresh()


# ── 检查类工具 ──────────────────────────────────────────────────

def _handle_get_board_info() -> ToolResult:
    try:
        board = _require_board()
    except Exception as exc:
        return ToolResult(success=False, error=str(exc))
    lines = []
    data: dict[str, Any] = {}
    try:
        path = board.GetFileName() or "(未保存)"
    except Exception:
        path = "(未知)"
    lines.append(f"PCB 文件: {path}")
    data["file"] = path

    try:
        bbox = board.GetBoardEdgesBoundingBox()
        w, h = nm_to_mm(bbox.GetWidth()), nm_to_mm(bbox.GetHeight())
        data["width_mm"], data["height_mm"] = round(w, 2), round(h, 2)
        lines.append(f"板框尺寸: {_fmt(w)} mm x {_fmt(h)} mm")
    except Exception:
        pass
    try:
        layers = board.GetCopperLayerCount()
        data["copper_layers"] = layers
        lines.append(f"铜层数: {layers}")
    except Exception:
        pass
    try:
        fps = list(board.GetFootprints())
        data["footprint_count"] = len(fps)
        lines.append(f"封装数量: {len(fps)}")
    except Exception:
        fps = []
    try:
        data["net_count"] = board.GetNetCount()
        lines.append(f"网络数量: {data['net_count']}")
    except Exception:
        pass
    try:
        tracks = list(board.GetTracks())
        vias = [t for t in tracks if t.GetClass() == "PCB_VIA"]
        data["track_count"] = len(tracks)
        data["via_count"] = len(vias)
        lines.append(f"走线/过孔: {len(tracks)} (过孔 {len(vias)})")
    except Exception:
        pass
    try:
        zones = list(board.Zones())
        data["zone_count"] = len(zones)
        lines.append(f"铺铜区域: {len(zones)}")
    except Exception:
        pass
    if fps:
        lines.append("封装: " + ", ".join(
            f"{fp.GetReference()}={fp.GetValue()}" for fp in fps[:60]
        ) + (" ..." if len(fps) > 60 else ""))
    return ToolResult(success=True, output="\n".join(lines), data=data)


def _handle_list_footprints(filter: str = "") -> ToolResult:
    try:
        board = _require_board()
        fps = list(board.GetFootprints())
    except Exception as exc:
        return ToolResult(success=False, error=str(exc))
    q = (filter or "").lower()
    items = []
    for fp in fps:
        info = _fp_summary(board, fp)
        if q and q not in " ".join(str(v) for v in info.values()).lower():
            continue
        items.append(info)
    lines = [f"共 {len(items)} 个封装:"]
    for it in items[:200]:
        lines.append(
            f"  - {it['reference']}: {it['value']} ({it['footprint']}) @ "
            f"({_fmt(it['x'])}, {_fmt(it['y'])})mm rot={_fmt(it['rotation'], 1)} [{it['layer']}]"
        )
    return ToolResult(success=True, output="\n".join(lines), data={"footprints": items})


def _handle_list_nets() -> ToolResult:
    try:
        from .units import get_net_names

        board = _require_board()
        names = get_net_names(board)
    except Exception as exc:
        return ToolResult(success=False, error=str(exc))
    pad_counts: dict[str, int] = {}
    try:
        for fp in board.GetFootprints():
            for pad in fp.Pads():
                name = str(pad.GetNetname())
                pad_counts[name] = pad_counts.get(name, 0) + 1
    except Exception:
        pass
    nets = [{"name": n, "pads": pad_counts.get(n, 0)} for n in sorted(names)]
    lines = [f"共 {len(nets)} 个网络:"]
    for net in nets[:120]:
        lines.append(f"  - {net['name']} (焊盘 {net['pads']})")
    if len(nets) > 120:
        lines.append(f"  ... 还有 {len(nets) - 120} 个")
    return ToolResult(success=True, output="\n".join(lines), data={"nets": nets})


def _handle_list_layers() -> ToolResult:
    try:
        board = _require_board()
        import pcbnew
    except Exception as exc:
        return ToolResult(success=False, error=str(exc))
    layers = []
    try:
        count = pcbnew.PCB_LAYER_ID_COUNT
    except Exception:
        count = 60
    for layer_id in range(count):
        try:
            if hasattr(board, "IsLayerEnabled") and not board.IsLayerEnabled(layer_id):
                continue
            name = board.GetLayerName(layer_id)
            if not name:
                continue
            layers.append({"id": layer_id, "name": str(name)})
        except Exception:
            continue
    lines = [f"已启用图层 ({len(layers)}): " + ", ".join(f"{l['id']}:{l['name']}" for l in layers[:50])]
    return ToolResult(success=True, output="\n".join(lines), data={"layers": layers})


def _handle_list_tracks(net: str = "", layer: str = "") -> ToolResult:
    try:
        board = _require_board()
        tracks = list(board.GetTracks())
    except Exception as exc:
        return ToolResult(success=False, error=str(exc))
    items = []
    for track in tracks:
        try:
            kind = track.GetClass()
            netname = str(track.GetNetname())
            layer_name = str(board.GetLayerName(track.GetLayer())) if kind != "PCB_VIA" else "VIA"
            if net and netname != net:
                continue
            if layer and layer_name != layer:
                continue
            if kind == "PCB_VIA":
                pos = track.GetPosition()
                items.append(
                    {
                        "type": "via",
                        "x": round(nm_to_mm(pos.x), 3),
                        "y": round(nm_to_mm(pos.y), 3),
                        "size": round(nm_to_mm(track.GetWidth()), 3),
                        "drill": round(nm_to_mm(track.GetDrill()), 3),
                        "net": netname,
                    }
                )
            else:
                start, end = track.GetStart(), track.GetEnd()
                items.append(
                    {
                        "type": "track",
                        "start": [round(nm_to_mm(start.x), 3), round(nm_to_mm(start.y), 3)],
                        "end": [round(nm_to_mm(end.x), 3), round(nm_to_mm(end.y), 3)],
                        "width": round(nm_to_mm(track.GetWidth()), 3),
                        "layer": layer_name,
                        "net": netname,
                    }
                )
        except Exception:
            continue
    lines = [f"共 {len(items)} 条走线/过孔:"]
    for it in items[:100]:
        if it["type"] == "via":
            lines.append(
                f"  - VIA @ ({_fmt(it['x'])},{_fmt(it['y'])}) size={it['size']} drill={it['drill']} net={it['net']}"
            )
        else:
            lines.append(
                f"  - TRACK {it['start']} -> {it['end']} w={it['width']} layer={it['layer']} net={it['net']}"
            )
    if len(items) > 100:
        lines.append(f"  ... 还有 {len(items) - 100} 条")
    return ToolResult(success=True, output="\n".join(lines), data={"tracks": items})


def _handle_get_board_outline() -> ToolResult:
    try:
        board = _require_board()
        import pcbnew
    except Exception as exc:
        return ToolResult(success=False, error=str(exc))
    segments = []
    edge_id = get_layer_id(board, "Edge.Cuts")
    try:
        for drawing in board.GetDrawings():
            if drawing.GetLayer() != edge_id:
                continue
            try:
                start, end = drawing.GetStart(), drawing.GetEnd()
                segments.append(
                    {
                        "start": [round(nm_to_mm(start.x), 3), round(nm_to_mm(start.y), 3)],
                        "end": [round(nm_to_mm(end.x), 3), round(nm_to_mm(end.y), 3)],
                    }
                )
            except Exception:
                continue
    except Exception:
        pass
    lines = [f"Edge.Cuts 图元数量: {len(segments)}"]
    for seg in segments[:80]:
        lines.append(f"  - {seg['start']} -> {seg['end']}")
    return ToolResult(success=True, output="\n".join(lines), data={"segments": segments})


def _handle_search_footprints(query: str, limit: int = 15) -> ToolResult:
    try:
        board = get_board()
        results = library.search_footprints(query, int(limit), _project_dir(board) if board else None)
    except Exception as exc:
        return ToolResult(success=False, error=str(exc))
    if not results:
        return ToolResult(success=True, output=f"未找到匹配 '{query}' 的封装。", data={"results": []})
    lines = [f"找到 {len(results)} 个封装:"]
    for r in results:
        lines.append(f"  - {r['lib_id']}")
    return ToolResult(success=True, output="\n".join(lines), data={"results": results})


def _handle_search_symbols(query: str, limit: int = 15) -> ToolResult:
    try:
        board = get_board()
        results = library.search_symbols(query, int(limit), _project_dir(board) if board else None)
    except Exception as exc:
        return ToolResult(success=False, error=str(exc))
    if not results:
        return ToolResult(success=True, output=f"未找到匹配 '{query}' 的符号。", data={"results": []})
    lines = [f"找到 {len(results)} 个符号:"]
    for r in results:
        lines.append(f"  - {r['lib_id']}")
    return ToolResult(success=True, output="\n".join(lines), data={"results": results})


# ── 封装操作 ────────────────────────────────────────────────────

def _handle_place_footprint(
    footprint: str,
    reference: str = "",
    value: str = "",
    x: float = 0.0,
    y: float = 0.0,
    rotation: float = 0.0,
    layer: str = "F.Cu",
) -> ToolResult:
    try:
        import pcbnew

        board = _require_board()
    except Exception as exc:
        return ToolResult(success=False, error=str(exc))
    try:
        layer_id = get_layer_id(board, layer)
        if layer_id not in (pcbnew.F_Cu, pcbnew.B_Cu):
            return ToolResult(success=False, error=f"封装只能放在 F.Cu 或 B.Cu，而不是 {layer}")
        found = library.find_footprint(footprint, _project_dir(board))
        if not found:
            return ToolResult(
                success=False,
                error=f"找不到封装 '{footprint}'。可先用 search_footprints 搜索可用封装名。",
            )
        lib_path, fp_name = found
        lib_nick = footprint.split(":", 1)[0] if ":" in footprint else os.path.basename(lib_path)
        module = pcbnew.FootprintLoad(lib_path, fp_name)
        if module is None:
            return ToolResult(success=False, error=f"加载封装失败: {lib_path}/{fp_name}")
        if reference:
            module.SetReference(reference)
        if value:
            module.SetValue(value)
        try:
            module.SetFPID(pcbnew.LIB_ID(lib_nick, fp_name))
        except Exception:
            pass
        module.SetPosition(pcbnew.VECTOR2I(mm_to_nm(x), mm_to_nm(y)))
        set_orientation(module, rotation)
        board.Add(module)
        if layer_id == pcbnew.B_Cu:
            try:
                if not module.IsFlipped():
                    module.Flip(module.GetPosition(), False)
            except Exception:
                pass
        _mutated(board)
        info = _fp_summary(board, module)
    except Exception as exc:
        return ToolResult(success=False, error=f"放置封装失败: {exc}")
    return ToolResult(
        success=True,
        output=(
            f"已放置封装 {info['reference']} ({info['footprint']}) @ "
            f"({_fmt(info['x'])}, {_fmt(info['y'])})mm rot={_fmt(info['rotation'], 1)} [{info['layer']}]"
        ),
        data=info,
    )


def _handle_move_footprint(
    reference: str,
    x: float | None = None,
    y: float | None = None,
    rotation: float | None = None,
    layer: str | None = None,
) -> ToolResult:
    try:
        board = _require_board()
        fp = get_footprint(board, reference)
        if fp is None:
            return ToolResult(success=False, error=f"找不到封装 {reference}")
        pos = fp.GetPosition()
        nx = pos.x if x is None else mm_to_nm(x)
        ny = pos.y if y is None else mm_to_nm(y)
        fp.SetPosition(type(pos)(int(nx), int(ny)))
        if rotation is not None:
            set_orientation(fp, rotation)
        if layer:
            import pcbnew

            layer_id = get_layer_id(board, layer)
            if layer_id not in (pcbnew.F_Cu, pcbnew.B_Cu):
                return ToolResult(success=False, error=f"封装只能放在 F.Cu 或 B.Cu，而不是 {layer}")
            to_back = layer_id == pcbnew.B_Cu
            try:
                if bool(fp.IsFlipped()) != to_back:
                    fp.Flip(fp.GetPosition(), False)
            except Exception:
                pass
        _mutated(board)
        info = _fp_summary(board, fp)
    except Exception as exc:
        return ToolResult(success=False, error=f"移动封装失败: {exc}")
    return ToolResult(
        success=True,
        output=f"已移动 {reference} 到 ({_fmt(info['x'])}, {_fmt(info['y'])})mm rot={_fmt(info['rotation'], 1)}",
        data=info,
    )


def _handle_rotate_footprint(reference: str, angle: float, relative: bool = False) -> ToolResult:
    try:
        board = _require_board()
        fp = get_footprint(board, reference)
        if fp is None:
            return ToolResult(success=False, error=f"找不到封装 {reference}")
        target = angle if not relative else get_orientation(fp) + angle
        set_orientation(fp, target)
        _mutated(board)
        info = _fp_summary(board, fp)
    except Exception as exc:
        return ToolResult(success=False, error=f"旋转封装失败: {exc}")
    return ToolResult(
        success=True,
        output=f"已旋转 {reference} 到 {_fmt(info['rotation'], 1)}°",
        data=info,
    )


def _handle_delete_footprint(reference: str) -> ToolResult:
    try:
        board = _require_board()
        fp = get_footprint(board, reference)
        if fp is None:
            return ToolResult(success=False, error=f"找不到封装 {reference}")
        board.Remove(fp)
        _mutated(board)
    except Exception as exc:
        return ToolResult(success=False, error=f"删除封装失败: {exc}")
    return ToolResult(success=True, output=f"已删除封装 {reference}")


def _handle_set_footprint_value(reference: str, value: str) -> ToolResult:
    try:
        board = _require_board()
        fp = get_footprint(board, reference)
        if fp is None:
            return ToolResult(success=False, error=f"找不到封装 {reference}")
        fp.SetValue(value)
        _mutated(board)
    except Exception as exc:
        return ToolResult(success=False, error=f"设置值失败: {exc}")
    return ToolResult(success=True, output=f"已将 {reference} 的值设为 {value}")


def _handle_get_footprint_pads(reference: str) -> ToolResult:
    try:
        board = _require_board()
        fp = get_footprint(board, reference)
        if fp is None:
            return ToolResult(success=False, error=f"找不到封装 {reference}")
        pads = []
        for pad in fp.Pads():
            pos = pad.GetPosition()
            pads.append(
                {
                    "number": str(pad.GetNumber()),
                    "net": str(pad.GetNetname()),
                    "x": round(nm_to_mm(pos.x), 3),
                    "y": round(nm_to_mm(pos.y), 3),
                    "size_x": round(nm_to_mm(pad.GetSizeX()), 3),
                    "size_y": round(nm_to_mm(pad.GetSizeY()), 3),
                }
            )
    except Exception as exc:
        return ToolResult(success=False, error=f"读取焊盘失败: {exc}")
    lines = [f"{reference} 的焊盘 ({len(pads)}):"]
    for p in pads:
        lines.append(
            f"  - {p['number']}: net={p['net']} @ ({_fmt(p['x'])}, {_fmt(p['y'])})mm "
            f"size={p['size_x']}x{p['size_y']}mm"
        )
    return ToolResult(success=True, output="\n".join(lines), data={"pads": pads})


# ── 布线 / 铺铜 / 图形 ──────────────────────────────────────────

def _handle_add_track(
    start_x: float,
    start_y: float,
    end_x: float,
    end_y: float,
    layer: str = "F.Cu",
    width: float = 0.25,
    net: str = "",
) -> ToolResult:
    try:
        import pcbnew

        board = _require_board()
        layer_id = get_layer_id(board, layer)
        track = pcbnew.PCB_TRACK(board)
        track.SetStart(pcbnew.VECTOR2I(mm_to_nm(start_x), mm_to_nm(start_y)))
        track.SetEnd(pcbnew.VECTOR2I(mm_to_nm(end_x), mm_to_nm(end_y)))
        track.SetLayer(layer_id)
        track.SetWidth(mm_to_nm(width))
        if net:
            net_obj = find_net(board, net)
            if net_obj is None:
                return ToolResult(success=False, error=f"找不到网络 {net}")
            track.SetNet(net_obj)
        board.Add(track)
        _mutated(board)
    except Exception as exc:
        return ToolResult(success=False, error=f"添加走线失败: {exc}")
    return ToolResult(
        success=True,
        output=(
            f"已添加走线 ({_fmt(start_x)},{_fmt(start_y)}) -> ({_fmt(end_x)},{_fmt(end_y)}) "
            f"layer={layer} width={width}mm net={net or '(无)'}"
        ),
        data={
            "start": [start_x, start_y],
            "end": [end_x, end_y],
            "layer": layer,
            "width": width,
            "net": net,
        },
    )


def _handle_add_via(
    x: float,
    y: float,
    size: float = 0.6,
    drill: float = 0.3,
    net: str = "",
    from_layer: str = "F.Cu",
    to_layer: str = "B.Cu",
) -> ToolResult:
    try:
        import pcbnew

        board = _require_board()
        via = pcbnew.PCB_VIA(board)
        via.SetPosition(pcbnew.VECTOR2I(mm_to_nm(x), mm_to_nm(y)))
        via.SetWidth(mm_to_nm(size))
        via.SetDrill(mm_to_nm(drill))
        via.SetLayerPair(get_layer_id(board, from_layer), get_layer_id(board, to_layer))
        if net:
            net_obj = find_net(board, net)
            if net_obj is None:
                return ToolResult(success=False, error=f"找不到网络 {net}")
            via.SetNet(net_obj)
        try:
            via.SetIsFree(True)
        except Exception:
            pass
        board.Add(via)
        _mutated(board)
    except Exception as exc:
        return ToolResult(success=False, error=f"添加过孔失败: {exc}")
    return ToolResult(
        success=True,
        output=f"已添加过孔 @ ({_fmt(x)}, {_fmt(y)})mm size={size} drill={drill} net={net or '(无)'}",
        data={"x": x, "y": y, "size": size, "drill": drill, "net": net},
    )


def _handle_delete_tracks_by_net(net: str) -> ToolResult:
    try:
        board = _require_board()
        removed = 0
        for track in list(board.GetTracks()):
            try:
                if str(track.GetNetname()) == net:
                    board.Remove(track)
                    removed += 1
            except Exception:
                continue
        if removed:
            _mutated(board)
    except Exception as exc:
        return ToolResult(success=False, error=f"删除走线失败: {exc}")
    return ToolResult(success=True, output=f"已删除网络 {net} 的 {removed} 条走线/过孔")


def _handle_add_zone(
    points: list,
    layer: str = "F.Cu",
    net: str = "GND",
    clearance: float = 0.3,
    fill: bool = True,
) -> ToolResult:
    try:
        import pcbnew

        board = _require_board()
        if len(points) < 3:
            return ToolResult(success=False, error="铺铜多边形至少需要 3 个顶点")
        layer_id = get_layer_id(board, layer)
        net_obj = find_net(board, net)
        if net_obj is None:
            return ToolResult(success=False, error=f"找不到网络 {net}")
        zone = pcbnew.ZONE(board)
        zone.SetLayer(layer_id)
        zone.SetNet(net_obj)
        try:
            zone.SetLocalClearance(mm_to_nm(clearance))
        except Exception:
            pass
        try:
            zone.SetAssignedPriority(0)
            zone.SetMinThickness(mm_to_nm(0.25))
        except Exception:
            pass
        outline = zone.Outline()
        outline.NewOutline()
        for point in points:
            if isinstance(point, dict):
                px, py = float(point["x"]), float(point["y"])
            else:
                px, py = float(point[0]), float(point[1])
            # KiCad 7/8/9 的 SHAPE_POLY_SET.Append 接受 VECTOR2I
            try:
                outline.Append(pcbnew.VECTOR2I(mm_to_nm(px), mm_to_nm(py)))
            except TypeError:
                outline.Append(mm_to_nm(px), mm_to_nm(py))
        board.Add(zone)
        if fill:
            try:
                pcbnew.ZONE_FILLER(board).Fill(board.Zones())
            except Exception:
                pass
        _mutated(board)
    except Exception as exc:
        return ToolResult(success=False, error=f"添加铺铜失败: {exc}")
    return ToolResult(
        success=True,
        output=f"已添加铺铜区域 layer={layer} net={net} clearance={clearance}mm，顶点数 {len(points)}",
        data={"layer": layer, "net": net, "clearance": clearance, "filled": bool(fill)},
    )


def _handle_fill_zones() -> ToolResult:
    try:
        import pcbnew

        board = _require_board()
        pcbnew.ZONE_FILLER(board).Fill(board.Zones())
        _mutated(board)
    except Exception as exc:
        return ToolResult(success=False, error=f"重新填充铺铜失败: {exc}")
    return ToolResult(success=True, output="已重新填充所有铺铜区域")


def _add_shape_segment(board, x1, y1, x2, y2, layer_id, width):
    import pcbnew

    shape = pcbnew.PCB_SHAPE(board)
    shape.SetShape(pcbnew.SHAPE_T_SEGMENT)
    shape.SetStart(pcbnew.VECTOR2I(mm_to_nm(x1), mm_to_nm(y1)))
    shape.SetEnd(pcbnew.VECTOR2I(mm_to_nm(x2), mm_to_nm(y2)))
    shape.SetLayer(layer_id)
    shape.SetWidth(mm_to_nm(width))
    board.Add(shape)


def _handle_add_board_line(
    start_x: float,
    start_y: float,
    end_x: float,
    end_y: float,
    layer: str = "Edge.Cuts",
    width: float = 0.15,
) -> ToolResult:
    try:
        board = _require_board()
        layer_id = get_layer_id(board, layer)
        _add_shape_segment(board, start_x, start_y, end_x, end_y, layer_id, width)
        _mutated(board)
    except Exception as exc:
        return ToolResult(success=False, error=f"添加板框线段失败: {exc}")
    return ToolResult(
        success=True,
        output=f"已添加线段 ({_fmt(start_x)},{_fmt(start_y)}) -> ({_fmt(end_x)},{_fmt(end_y)}) 到 {layer}",
    )


def _handle_add_board_rect(
    x: float,
    y: float,
    width: float,
    height: float,
    layer: str = "Edge.Cuts",
    line_width: float = 0.15,
) -> ToolResult:
    try:
        board = _require_board()
        layer_id = get_layer_id(board, layer)
        x2, y2 = x + width, y + height
        corners = [(x, y), (x2, y), (x2, y2), (x, y2), (x, y)]
        for (x1, y1), (x2_, y2_) in zip(corners, corners[1:]):
            _add_shape_segment(board, x1, y1, x2_, y2_, layer_id, line_width)
        _mutated(board)
    except Exception as exc:
        return ToolResult(success=False, error=f"添加板框矩形失败: {exc}")
    return ToolResult(
        success=True,
        output=f"已添加 {width}x{height}mm 矩形到 {layer}，左上角 ({_fmt(x)}, {_fmt(y)})",
    )


def _handle_add_board_text(
    text: str,
    x: float,
    y: float,
    layer: str = "F.SilkS",
    size: float = 1.0,
) -> ToolResult:
    try:
        import pcbnew

        board = _require_board()
        layer_id = get_layer_id(board, layer)
        item = pcbnew.PCB_TEXT(board)
        item.SetText(text)
        item.SetPosition(pcbnew.VECTOR2I(mm_to_nm(x), mm_to_nm(y)))
        item.SetLayer(layer_id)
        item.SetTextSize(pcbnew.VECTOR2I(mm_to_nm(size), mm_to_nm(size)))
        try:
            item.SetTextThickness(mm_to_nm(size * 0.15))
        except Exception:
            pass
        board.Add(item)
        _mutated(board)
    except Exception as exc:
        return ToolResult(success=False, error=f"添加板面文字失败: {exc}")
    return ToolResult(success=True, output=f"已在 {layer} 添加文字 '{text}' @ ({_fmt(x)}, {_fmt(y)})")


def _handle_save_board(path: str = "") -> ToolResult:
    try:
        import pcbnew

        board = _require_board()
        target = path or board.GetFileName()
        if not target:
            return ToolResult(success=False, error="板子尚未保存过，请提供 path 参数")
        pcbnew.SaveBoard(target, board)
    except Exception as exc:
        return ToolResult(success=False, error=f"保存板子失败: {exc}")
    return ToolResult(success=True, output=f"已保存板子到 {target}")


# ── DRC / 导出 / 截图 / 代码 / 技能 ─────────────────────────────

def _handle_run_drc(refill: bool = False) -> ToolResult:
    try:
        board = _require_board()
        path = board.GetFileName()
        if not path:
            return ToolResult(success=False, error="板子尚未保存，请先保存后再运行 DRC")
        import pcbnew

        pcbnew.SaveBoard(path, board)
        report = kicad_cli.run_drc(path, refill=refill)
    except Exception as exc:
        return ToolResult(success=False, error=f"DRC 失败: {exc}")
    if not report.get("success"):
        return ToolResult(success=False, error=report.get("error", "DRC 失败"))
    lines = [
        f"DRC 完成: 违规 {report.get('violation_count', 0)} 条，"
        f"未连接 {report.get('unconnected_count', 0)} 条，"
        f"原理图一致性 {report.get('schematic_parity_count', 0)} 条"
    ]
    if report.get("by_severity"):
        lines.append(f"严重级别统计: {report['by_severity']}")
    for v in report.get("violations", [])[:40]:
        lines.append(f"  - [{v['severity']}] {v['description']}")
    return ToolResult(success=True, output="\n".join(lines), data=report)


def _handle_export_board(
    fmt: str = "gerbers", output: str = "", layers: list | None = None
) -> ToolResult:
    try:
        board = _require_board()
        path = board.GetFileName()
        if not path:
            return ToolResult(success=False, error="板子尚未保存，请先保存后再导出")
        import pcbnew

        pcbnew.SaveBoard(path, board)
        layer_list = None
        if layers:
            if isinstance(layers, str):
                layer_list = [s.strip() for s in layers.split(",") if s.strip()]
            else:
                layer_list = [str(s).strip() for s in layers if str(s).strip()]
        result = kicad_cli.export_board(path, fmt, output or None, layer_list)
    except Exception as exc:
        return ToolResult(success=False, error=f"导出失败: {exc}")
    if not result.get("success"):
        return ToolResult(success=False, error=result.get("error", "导出失败"))
    return ToolResult(
        success=True,
        output=f"已导出 {fmt} 到 {result.get('output')}",
        data=result,
    )


def _handle_execute_code(code: str) -> ToolResult:
    from ..core.executor import execute_code

    result = execute_code(code)
    if not result.success:
        detail = (result.stderr or result.stdout or "未知错误").strip()
        return ToolResult(
            success=False,
            error=detail[-4000:],
            data={"stderr": result.stderr, "stdout": result.stdout},
        )
    output = (result.stdout or "").strip()
    msg = "代码执行成功。"
    if output:
        msg += f"\n输出:\n{output[-4000:]}"
    if result.backup_path:
        msg += f"\n（执行前备份: {result.backup_path}）"
    return ToolResult(success=True, output=msg, data={"stdout": result.stdout})


def _handle_capture_viewport(
    width: int = 1280, height: int = 960, save_path: str = ""
) -> ToolResult:
    try:
        from ..utils.screenshot import capture_frame_png, image_to_base64_png

        captured = capture_frame_png(max_width=int(width), max_height=int(height))
    except Exception as exc:
        return ToolResult(success=False, error=f"截图失败: {exc}")
    if not captured:
        return ToolResult(success=False, error="无法截取 KiCad 窗口（没有找到活动窗口）")
    png_bytes, actual_w, actual_h = captured
    if save_path:
        try:
            with open(save_path, "wb") as f:
                f.write(png_bytes)
        except OSError as exc:
            return ToolResult(success=False, error=f"保存截图失败: {exc}")
    output = f"已截取 KiCad 画面 ({actual_w}x{actual_h})"
    if save_path:
        output += f"，保存到 {save_path}"
    return ToolResult(
        success=True,
        output=output,
        data={"width": actual_w, "height": actual_h, "path": save_path},
        images=[{"mimeType": "image/png", "data": image_to_base64_png(png_bytes)}],
    )


def _handle_use_skill(name: str, args: str = "") -> ToolResult:
    try:
        from ..extensions.skills import SkillsRegistry

        result = SkillsRegistry().execute_skill(name, args)
    except Exception as exc:
        return ToolResult(success=False, error=str(exc))
    if not result.get("success"):
        return ToolResult(success=False, error=result.get("error", "技能执行失败"))
    return ToolResult(success=True, output=result.get("output", ""))


# ── 工具定义 ────────────────────────────────────────────────────

ALL_TOOLS = [
    ToolDefinition(
        name="get_board_info",
        description="获取当前 PCB 概览：文件路径、板框尺寸、铜层数、封装/网络/走线/铺铜数量。",
        category="board",
        parameters=[],
        handler=_handle_get_board_info,
    ),
    ToolDefinition(
        name="list_footprints",
        description="列出当前 PCB 上的所有封装（位号、值、封装名、坐标、旋转、图层），可按关键字过滤。",
        category="board",
        parameters=[ToolParam("filter", "string", "过滤关键字（位号/值/封装名）", required=False, default="")],
        handler=_handle_list_footprints,
    ),
    ToolDefinition(
        name="list_nets",
        description="列出当前 PCB 的所有网络及其焊盘数量。",
        category="board",
        parameters=[],
        handler=_handle_list_nets,
    ),
    ToolDefinition(
        name="list_layers",
        description="列出当前 PCB 已启用的图层（ID 与名称）。",
        category="board",
        parameters=[],
        handler=_handle_list_layers,
    ),
    ToolDefinition(
        name="list_tracks",
        description="列出走线与过孔，可按网络名或图层过滤。",
        category="board",
        parameters=[
            ToolParam("net", "string", "网络名过滤（可选）", required=False, default=""),
            ToolParam("layer", "string", "图层名过滤（可选，过孔为 VIA）", required=False, default=""),
        ],
        handler=_handle_list_tracks,
    ),
    ToolDefinition(
        name="get_board_outline",
        description="读取板框（Edge.Cuts）线段与包围盒。",
        category="board",
        parameters=[],
        handler=_handle_get_board_outline,
    ),
    ToolDefinition(
        name="search_footprints",
        description="在本地 KiCad 封装库中搜索封装，返回 'Library:Footprint' 列表。",
        category="library",
        parameters=[
            ToolParam("query", "string", "搜索关键字（如 0603、USB、SOT-23）"),
            ToolParam("limit", "integer", "最多返回数量", required=False, default=15),
        ],
        handler=_handle_search_footprints,
    ),
    ToolDefinition(
        name="search_symbols",
        description="在本地 KiCad 符号库中搜索符号，返回 'Library:Symbol' 列表。",
        category="library",
        parameters=[
            ToolParam("query", "string", "搜索关键字（如 R、AMS1117、GND）"),
            ToolParam("limit", "integer", "最多返回数量", required=False, default=15),
        ],
        handler=_handle_search_symbols,
    ),
    ToolDefinition(
        name="place_footprint",
        description="从 KiCad 封装库放置一个新封装到 PCB。坐标单位 mm，layer 为 F.Cu 或 B.Cu。",
        category="component",
        parameters=[
            ToolParam("footprint", "string", "封装名，如 Resistor_SMD:R_0603_1608Metric"),
            ToolParam("reference", "string", "位号（如 R1）；留空使用封装默认", required=False, default=""),
            ToolParam("value", "string", "元件值（如 10k）", required=False, default=""),
            ToolParam("x", "number", "X 坐标（mm）", default=0),
            ToolParam("y", "number", "Y 坐标（mm）", default=0),
            ToolParam("rotation", "number", "旋转角度（度）", required=False, default=0),
            ToolParam("layer", "string", "图层：F.Cu 或 B.Cu", required=False, default="F.Cu"),
        ],
        handler=_handle_place_footprint,
    ),
    ToolDefinition(
        name="move_footprint",
        description="移动已有封装到新坐标（mm），可选修改旋转角度与所在面（F.Cu/B.Cu）。",
        category="component",
        parameters=[
            ToolParam("reference", "string", "位号（如 R1）"),
            ToolParam("x", "number", "新的 X 坐标（mm）", required=False),
            ToolParam("y", "number", "新的 Y 坐标（mm）", required=False),
            ToolParam("rotation", "number", "新的旋转角度（度）", required=False),
            ToolParam("layer", "string", "F.Cu 或 B.Cu", required=False),
        ],
        handler=_handle_move_footprint,
    ),
    ToolDefinition(
        name="rotate_footprint",
        description="旋转已有封装（默认设置为绝对角度，relative=True 时在原角度上累加）。",
        category="component",
        parameters=[
            ToolParam("reference", "string", "位号（如 R1）"),
            ToolParam("angle", "number", "角度（度）"),
            ToolParam("relative", "boolean", "是否相对旋转", required=False, default=False),
        ],
        handler=_handle_rotate_footprint,
    ),
    ToolDefinition(
        name="delete_footprint",
        description="从 PCB 删除指定封装。",
        category="component",
        parameters=[ToolParam("reference", "string", "位号（如 R1）")],
        handler=_handle_delete_footprint,
    ),
    ToolDefinition(
        name="set_footprint_value",
        description="修改封装的 Value 字段。",
        category="component",
        parameters=[
            ToolParam("reference", "string", "位号（如 R1）"),
            ToolParam("value", "string", "新的元件值"),
        ],
        handler=_handle_set_footprint_value,
    ),
    ToolDefinition(
        name="get_footprint_pads",
        description="获取指定封装的焊盘列表（编号、网络、坐标、尺寸）。",
        category="component",
        parameters=[ToolParam("reference", "string", "位号（如 U1）")],
        handler=_handle_get_footprint_pads,
    ),
    ToolDefinition(
        name="add_track",
        description="添加一条铜走线（直线段），坐标单位 mm，可指定图层、线宽与网络。",
        category="routing",
        parameters=[
            ToolParam("start_x", "number", "起点 X（mm）"),
            ToolParam("start_y", "number", "起点 Y（mm）"),
            ToolParam("end_x", "number", "终点 X（mm）"),
            ToolParam("end_y", "number", "终点 Y（mm）"),
            ToolParam("layer", "string", "图层（如 F.Cu、B.Cu）", required=False, default="F.Cu"),
            ToolParam("width", "number", "线宽（mm）", required=False, default=0.25),
            ToolParam("net", "string", "网络名（可选）", required=False, default=""),
        ],
        handler=_handle_add_track,
    ),
    ToolDefinition(
        name="add_via",
        description="在指定位置添加过孔。",
        category="routing",
        parameters=[
            ToolParam("x", "number", "X 坐标（mm）"),
            ToolParam("y", "number", "Y 坐标（mm）"),
            ToolParam("size", "number", "过孔外径（mm）", required=False, default=0.6),
            ToolParam("drill", "number", "钻孔直径（mm）", required=False, default=0.3),
            ToolParam("net", "string", "网络名（可选）", required=False, default=""),
            ToolParam("from_layer", "string", "起始层", required=False, default="F.Cu"),
            ToolParam("to_layer", "string", "结束层", required=False, default="B.Cu"),
        ],
        handler=_handle_add_via,
    ),
    ToolDefinition(
        name="delete_tracks_by_net",
        description="删除指定网络上的所有走线与过孔。",
        category="routing",
        parameters=[ToolParam("net", "string", "网络名")],
        handler=_handle_delete_tracks_by_net,
    ),
    ToolDefinition(
        name="add_zone",
        description="添加铺铜区域（多边形），可指定图层、网络、间距并自动填充。",
        category="routing",
        parameters=[
            ToolParam(
                "points",
                "array",
                "多边形顶点列表，如 [{\"x\":0,\"y\":0},{\"x\":50,\"y\":0},{\"x\":50,\"y\":30}]（mm）",
                items={"type": "object", "properties": {"x": {"type": "number"}, "y": {"type": "number"}}},
            ),
            ToolParam("layer", "string", "图层（如 F.Cu、B.Cu）", required=False, default="F.Cu"),
            ToolParam("net", "string", "网络名（如 GND）", required=False, default="GND"),
            ToolParam("clearance", "number", "安全间距（mm）", required=False, default=0.3),
            ToolParam("fill", "boolean", "是否立即填充", required=False, default=True),
        ],
        handler=_handle_add_zone,
    ),
    ToolDefinition(
        name="fill_zones",
        description="重新填充当前 PCB 的所有铺铜区域。",
        category="routing",
        parameters=[],
        handler=_handle_fill_zones,
    ),
    ToolDefinition(
        name="add_board_line",
        description="在指定图层（默认 Edge.Cuts 板框层）添加一条线段。",
        category="board",
        parameters=[
            ToolParam("start_x", "number", "起点 X（mm）"),
            ToolParam("start_y", "number", "起点 Y（mm）"),
            ToolParam("end_x", "number", "终点 X（mm）"),
            ToolParam("end_y", "number", "终点 Y（mm）"),
            ToolParam("layer", "string", "图层", required=False, default="Edge.Cuts"),
            ToolParam("width", "number", "线宽（mm）", required=False, default=0.15),
        ],
        handler=_handle_add_board_line,
    ),
    ToolDefinition(
        name="add_board_rect",
        description="在指定图层添加矩形（默认在 Edge.Cuts 画板框）。",
        category="board",
        parameters=[
            ToolParam("x", "number", "左上角 X（mm）"),
            ToolParam("y", "number", "左上角 Y（mm）"),
            ToolParam("width", "number", "宽度（mm）"),
            ToolParam("height", "number", "高度（mm）"),
            ToolParam("layer", "string", "图层", required=False, default="Edge.Cuts"),
            ToolParam("line_width", "number", "线宽（mm）", required=False, default=0.15),
        ],
        handler=_handle_add_board_rect,
    ),
    ToolDefinition(
        name="add_board_text",
        description="在 PCB 上添加文字（默认顶层丝印 F.SilkS）。",
        category="board",
        parameters=[
            ToolParam("text", "string", "文字内容"),
            ToolParam("x", "number", "X 坐标（mm）"),
            ToolParam("y", "number", "Y 坐标（mm）"),
            ToolParam("layer", "string", "图层", required=False, default="F.SilkS"),
            ToolParam("size", "number", "字高（mm）", required=False, default=1.0),
        ],
        handler=_handle_add_board_text,
    ),
    ToolDefinition(
        name="save_board",
        description="保存当前 PCB 到文件（默认保存到原路径）。",
        category="board",
        parameters=[ToolParam("path", "string", "保存路径（可选）", required=False, default="")],
        handler=_handle_save_board,
    ),
    ToolDefinition(
        name="run_drc",
        description="保存板子并调用 kicad-cli 运行设计规则检查（DRC），返回违规摘要。",
        category="verify",
        parameters=[ToolParam("refill", "boolean", "运行前是否重新填充铺铜", required=False, default=False)],
        handler=_handle_run_drc,
    ),
    ToolDefinition(
        name="export_board",
        description="调用 kicad-cli 导出制造/检查文件：gerbers、drill、svg、pdf、step、pos、dxf。",
        category="export",
        parameters=[
            ToolParam(
                "fmt",
                "string",
                "导出格式",
                enum=["gerbers", "drill", "svg", "pdf", "step", "pos", "dxf"],
                default="gerbers",
            ),
            ToolParam("output", "string", "输出路径（可选）", required=False, default=""),
            ToolParam(
                "layers",
                "array",
                "仅 svg/pdf/dxf 有效：图层列表（如 [\"F.Cu\",\"Edge.Cuts\"]）",
                required=False,
                items={"type": "string"},
            ),
        ],
        handler=_handle_export_board,
    ),
    ToolDefinition(
        name="execute_code",
        description="执行任意 pcbnew Python 代码（兜底方案）。命名空间已提供 pcbnew、board、mm()、to_mm()、VECTOR2I。",
        category="code",
        parameters=[ToolParam("code", "string", "要执行的 Python 代码")],
        handler=_handle_execute_code,
    ),
    ToolDefinition(
        name="capture_viewport",
        description="截取当前 KiCad 窗口画面并作为图片返回，用于视觉检查布局/布线。",
        category="view",
        parameters=[
            ToolParam("width", "integer", "最大宽度（像素）", required=False, default=1280),
            ToolParam("height", "integer", "最大高度（像素）", required=False, default=960),
            ToolParam("save_path", "string", "可选：同时保存 PNG 到该路径", required=False, default=""),
        ],
        handler=_handle_capture_viewport,
    ),
    ToolDefinition(
        name="use_skill",
        description="加载内置/用户技能（工作流指令），按步骤完成任务。",
        category="general",
        parameters=[
            ToolParam("name", "string", "技能名称（如 pcb-layout、drc-fix）"),
            ToolParam("args", "string", "可选参数/补充说明", required=False, default=""),
        ],
        handler=_handle_use_skill,
    ),
]
