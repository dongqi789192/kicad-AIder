"""wx 线程与窗口辅助。

wx 不是线程安全的：LLM 工作线程不能直接操作界面或 pcbnew GUI 对象。
``run_on_ui_thread`` 通过 ``wx.CallAfter`` 把调用排到 UI 线程并等待结果，
与 kicad-mcp 的 gui-driver 采用相同模式。
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable


def find_kicad_frame():
    """查找当前 KiCad 主窗口（PCB 编辑器优先）。"""
    try:
        import wx
    except ImportError:
        return None
    windows = list(wx.GetTopLevelWindows())
    # 1) 名字为 PcbFrame 的窗口
    for win in windows:
        try:
            if win.GetName() == "PcbFrame":
                return win
        except Exception:
            continue
    # 2) 标题/类名包含 PCB 的窗口
    for win in windows:
        try:
            title = win.GetTitle() if hasattr(win, "GetTitle") else ""
            cls = type(win).__name__
            if "PCB" in title.upper() or "PCB" in cls.upper():
                return win
        except Exception:
            continue
    # 3) 任意可见且带菜单栏的顶层窗口
    for win in windows:
        try:
            if win.IsShown() and hasattr(win, "GetMenuBar") and win.GetMenuBar():
                return win
        except Exception:
            continue
    return windows[0] if windows else None


def run_on_ui_thread(fn: Callable[[], Any], timeout: float = 300.0) -> Any:
    """在 wx UI 线程执行 ``fn`` 并返回结果；已在主线程时直接执行。"""
    try:
        import wx
    except ImportError:
        return fn()

    if threading.current_thread() is threading.main_thread():
        return fn()

    done = threading.Event()
    box: dict[str, Any] = {}

    def _on_ui():
        try:
            box["result"] = fn()
        except BaseException as exc:  # 把异常带回工作线程
            box["error"] = exc
        finally:
            done.set()

    wx.CallAfter(_on_ui)
    if not done.wait(timeout):
        raise TimeoutError(f"UI 线程在 {timeout} 秒内未响应（可能有模态对话框打开或 KiCad 正忙）")
    if "error" in box:
        raise box["error"]
    return box.get("result")


def find_canvas_widget(frame):
    """在 KiCad 主窗口内查找 PCB/原理图画布控件（用于精确截图）。

    优先按类名匹配画布控件；若 KiCad 的 C++ 控件未暴露具体类名，则回退为
    “面积最大的子窗口”（通常是中央画布），从而避免把聊天面板截进图片。
    """
    if frame is None:
        return None
    named = []
    all_widgets = []

    def _walk(widget):
        try:
            children = widget.GetChildren()
        except Exception:
            return
        for child in children:
            cls = type(child).__name__.upper()
            if any(key in cls for key in ("PCB_CANVAS", "SCH_CANVAS", "GLCANVAS", "CANVAS")):
                named.append(child)
            all_widgets.append(child)
            _walk(child)

    try:
        _walk(frame)
    except Exception:
        pass
    for candidate in named:
        try:
            rect = candidate.GetScreenRect()
            if rect.width >= 200 and rect.height >= 150:
                return candidate
        except Exception:
            continue

    # 回退：选择面积最大的可见子窗口
    best, best_area = None, 0
    try:
        frame_rect = frame.GetScreenRect()
        min_area = frame_rect.width * frame_rect.height * 0.12
    except Exception:
        min_area = 0
    for candidate in all_widgets:
        try:
            rect = candidate.GetScreenRect()
            if rect.width < 200 or rect.height < 150:
                continue
            area = rect.width * rect.height
            if area >= min_area and area > best_area:
                best, best_area = candidate, area
        except Exception:
            continue
    return best


def get_screen_rect(widget):
    """返回控件的屏幕矩形（wx.Rect）。"""
    try:
        return widget.GetScreenRect()
    except Exception:
        return None


def sleep_short(seconds: float = 0.05) -> None:
    time.sleep(seconds)
