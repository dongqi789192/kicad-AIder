"""当前 KiCad 文档上下文检查器。

把当前 PCB（以及关联原理图）的状态格式化为文本，注入系统提示词，
让模型知道板子尺寸、已有封装/网络/走线/图层等，避免盲目操作。
"""

from __future__ import annotations


def _fmt_num(value, digits: int = 2) -> str:
    try:
        return f"{float(value):.{digits}f}"
    except (TypeError, ValueError):
        return str(value)


def _get_board():
    try:
        import pcbnew

        return pcbnew.GetBoard()
    except Exception:
        return None


def get_document_context(board=None) -> str:
    """返回当前文档状态摘要；没有打开板子时返回提示文本。"""
    if board is None:
        board = _get_board()
    if board is None:
        return "当前没有打开的 PCB 板（请先在 KiCad PCB 编辑器中打开或新建一个 .kicad_pcb 文件）。"

    lines: list[str] = []
    path = ""
    try:
        path = board.GetFileName() or "(未保存)"
    except Exception:
        path = "(未知)"
    lines.append(f"PCB 文件: {path}")

    # 板框尺寸
    try:
        bbox = board.GetBoardEdgesBoundingBox()
        w = bbox.GetWidth() / 1_000_000.0
        h = bbox.GetHeight() / 1_000_000.0
        if w > 0 and h > 0:
            lines.append(
                f"板框尺寸: {_fmt_num(w)} mm x {_fmt_num(h)} mm "
                f"(左上角 {_fmt_num(bbox.GetX() / 1e6)}, {_fmt_num(bbox.GetY() / 1e6)} mm)"
            )
    except Exception:
        pass

    try:
        copper_layers = board.GetCopperLayerCount()
        lines.append(f"铜层数: {copper_layers}")
    except Exception:
        pass

    # 统计数量
    try:
        footprints = list(board.GetFootprints())
        lines.append(f"封装数量: {len(footprints)}")
    except Exception:
        footprints = []
    try:
        lines.append(f"网络数量: {board.GetNetCount()}")
    except Exception:
        pass
    try:
        tracks = list(board.GetTracks())
        vias = sum(1 for t in tracks if t.GetClass() == "PCB_VIA")
        lines.append(f"走线/过孔数量: {len(tracks)} (过孔 {vias})")
    except Exception:
        pass
    try:
        lines.append(f"铺铜区域数量: {len(list(board.Zones()))}")
    except Exception:
        pass

    # 封装列表（最多 80 个）
    if footprints:
        lines.append(f"封装列表 (最多显示 80 个):")
        for fp in footprints[:80]:
            try:
                ref = fp.GetReference()
                value = fp.GetValue()
                try:
                    fpid = fp.GetFPID()
                    lib_name = str(fpid.GetLibNickname())
                    item_name = str(fpid.GetLibItemName())
                    fp_name = f"{lib_name}:{item_name}" if lib_name else item_name
                except Exception:
                    fp_name = "?"
                pos = fp.GetPosition()
                x, y = pos.x / 1e6, pos.y / 1e6
                try:
                    rot = fp.GetOrientationDegrees()
                except Exception:
                    rot = fp.GetOrientation().AsDegrees()
                layer_id = fp.GetLayer()
                try:
                    layer_name = board.GetLayerName(layer_id)
                except Exception:
                    layer_name = str(layer_id)
                lines.append(
                    f"  - {ref}: {value} ({fp_name}) @ ({_fmt_num(x)}, {_fmt_num(y)})mm "
                    f"rot={_fmt_num(rot, 1)} [{layer_name}]"
                )
            except Exception:
                continue
        if len(footprints) > 80:
            lines.append(f"  ... 还有 {len(footprints) - 80} 个封装未显示")

    # 网络列表（最多 40 个）
    try:
        from ..tools.units import get_net_names

        net_names = get_net_names(board)
        if net_names:
            shown = net_names[:40]
            lines.append(f"网络 (共 {len(net_names)} 个，显示前 {len(shown)} 个): {', '.join(shown)}")
    except Exception:
        pass

    # 当前选择（尽力而为）
    try:
        import pcbnew

        selection = pcbnew.GetCurrentSelection()
        if selection:
            sel_desc = []
            for item in selection[:20]:
                desc = getattr(item, "GetReference", None)
                if callable(desc):
                    sel_desc.append(str(desc()))
                else:
                    sel_desc.append(str(getattr(item, "GetClass", lambda: type(item).__name__)()))
            if sel_desc:
                lines.append(f"当前选择: {', '.join(sel_desc)}")
    except Exception:
        pass

    # 关联原理图摘要（若存在）
    try:
        from ..tools.schematic_tools import find_schematic_path, get_schematic_summary

        sch_path = find_schematic_path(board)
        if sch_path:
            summary = get_schematic_summary(sch_path)
            lines.append(
                f"关联原理图: {sch_path}（符号 {summary.get('symbol_count', 0)} 个，"
                f"导线 {summary.get('wire_count', 0)} 条，标签 {summary.get('label_count', 0)} 个）"
            )
    except Exception:
        pass

    return "\n".join(lines)
