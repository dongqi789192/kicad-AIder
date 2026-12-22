"""单位换算与 pcbnew 访问辅助。"""

from __future__ import annotations

NM_PER_MM = 1_000_000.0
NM_PER_MIL = 25_400.0
NM_PER_INCH = 25_400_000.0


def mm_to_nm(value: float) -> int:
    return int(round(float(value) * NM_PER_MM))


def nm_to_mm(value: float) -> float:
    return float(value) / NM_PER_MM


def unit_to_nm(value: float, unit: str = "mm") -> int:
    unit = (unit or "mm").lower()
    if unit == "mm":
        return int(round(float(value) * NM_PER_MM))
    if unit == "mil":
        return int(round(float(value) * NM_PER_MIL))
    if unit in ("inch", "in"):
        return int(round(float(value) * NM_PER_INCH))
    raise ValueError(f"不支持的单位: {unit}")


def parse_xy(x, y, unit: str = "mm"):
    """把 x/y 转为 KiCad 的 VECTOR2I（单位 nm）。"""
    import pcbnew

    return pcbnew.VECTOR2I(unit_to_nm(x, unit), unit_to_nm(y, unit))


def get_board():
    """获取当前打开的 BOARD；不可用时返回 None。"""
    try:
        import pcbnew

        return pcbnew.GetBoard()
    except Exception:
        return None


def get_layer_id(board, layer: str) -> int:
    """把图层名转为图层 ID；无效时抛出 ValueError。"""
    try:
        layer_id = board.GetLayerID(layer)
    except Exception:
        layer_id = -1
    if layer_id is None or layer_id < 0:
        raise ValueError(f"无效的图层: {layer}")
    return layer_id


def get_nets_map(board):
    """兼容不同 KiCad 版本获取网络映射（NetsByName）。"""
    try:
        return board.GetNetInfo().NetsByName()
    except Exception:
        pass
    try:
        return board.GetNetsByName()
    except Exception:
        return None


def get_net_names(board) -> list[str]:
    nets_map = get_nets_map(board)
    if nets_map is None:
        return []
    try:
        return [str(k) for k in nets_map.keys() if str(k)]
    except Exception:
        return []


def find_net(board, name: str):
    """按名称查找网络对象；不存在返回 None。"""
    if not name:
        return None
    nets_map = get_nets_map(board)
    if nets_map is not None:
        try:
            if nets_map.has_key(name):
                return nets_map[name]
        except Exception:
            pass
        try:
            if name in nets_map:
                return nets_map[name]
        except Exception:
            pass
    try:
        net = board.FindNet(name)
        if net is not None:
            return net
    except Exception:
        pass
    return None


def get_footprint(board, reference: str):
    """按位号查找封装。"""
    fp = None
    try:
        fp = board.FindFootprintByReference(reference)
    except Exception:
        fp = None
    if fp is not None:
        return fp
    for candidate in board.GetFootprints():
        try:
            if candidate.GetReference() == reference:
                return candidate
        except Exception:
            continue
    return None


def set_orientation(fp, degrees: float) -> None:
    """兼容 KiCad 7/8/9 设置封装角度。"""
    try:
        import pcbnew

        fp.SetOrientation(pcbnew.EDA_ANGLE(float(degrees), pcbnew.DEGREES_T))
    except Exception:
        fp.SetOrientationDegrees(float(degrees))


def get_orientation(fp) -> float:
    try:
        return float(fp.GetOrientationDegrees())
    except Exception:
        try:
            return float(fp.GetOrientation().AsDegrees())
        except Exception:
            return 0.0


def refresh() -> None:
    try:
        import pcbnew

        if hasattr(pcbnew, "Refresh"):
            pcbnew.Refresh()
    except Exception:
        pass


def autosave(board) -> str:
    """若配置允许且有文件路径，保存板子并返回路径。"""
    if board is None:
        return ""
    try:
        from ..config import get_config

        if not get_config().auto_save_board:
            return ""
        path = board.GetFileName()
        if not path:
            return ""
        import pcbnew

        pcbnew.SaveBoard(path, board)
        return path
    except Exception:
        return ""
