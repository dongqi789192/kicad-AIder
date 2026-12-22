"""KiCad 画面截图与图片处理。

在 KiCad 进程内使用 wx 截取 PCB/原理图画布（或整个主窗口），缩放后编码为 PNG，
供聊天消息以视觉块发送给多模态模型。
"""

from __future__ import annotations

import base64
import os
import tempfile

RESOLUTION_PRESETS = {
    "low": (640, 480),
    "medium": (1024, 768),
    "high": (1600, 1200),
}


def _capture_with_wx(rect, frame):
    """用 wx.ScreenDC 截取屏幕矩形，返回 wx.Image。"""
    import wx

    width, height = rect.width, rect.height
    screen = wx.ScreenDC()
    bmp = wx.Bitmap(width, height)
    mem = wx.MemoryDC(bmp)
    mem.Blit(0, 0, width, height, screen, rect.x, rect.y)
    mem.SelectObject(wx.NullBitmap)
    return bmp.ConvertToImage()


def _save_image_to_png_bytes(img) -> bytes:
    import wx

    fd, path = tempfile.mkstemp(suffix=".png", prefix="kicad_ai_")
    os.close(fd)
    try:
        if not img.SaveFile(path, wx.BITMAP_TYPE_PNG):
            raise RuntimeError("wx 无法保存 PNG")
        with open(path, "rb") as f:
            return f.read()
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def capture_frame_png(
    max_width: int = 1024, max_height: int = 768, frame=None
) -> tuple[bytes, int, int] | None:
    """截取 KiCad 窗口（优先画布区域），返回 (png_bytes, width, height)。

    无法截图时返回 None。
    """
    try:
        import wx
    except ImportError:
        return None

    from .wx_utils import find_canvas_widget, find_kicad_frame

    if frame is None:
        frame = find_kicad_frame()
    if frame is None:
        return None

    target = find_canvas_widget(frame) or frame
    try:
        rect = target.GetScreenRect()
    except Exception:
        return None
    if rect.width <= 0 or rect.height <= 0:
        return None

    try:
        img = _capture_with_wx(rect, frame)
    except Exception:
        return None
    if img is None or not img.IsOk():
        return None

    w, h = img.GetWidth(), img.GetHeight()
    if max_width and max_height and (w > max_width or h > max_height):
        scale = min(max_width / w, max_height / h)
        nw, nh = max(1, int(w * scale)), max(1, int(h * scale))
        try:
            img = img.Scale(nw, nh, wx.IMAGE_QUALITY_HIGH)
            w, h = nw, nh
        except Exception:
            pass
    try:
        png = _save_image_to_png_bytes(img)
    except Exception:
        return None
    return png, w, h


def resize_image_bytes(data: bytes, max_width: int, max_height: int) -> bytes:
    """把任意图片字节缩放到指定范围内并转成 PNG；失败时返回原数据。"""
    try:
        import wx

        fd, path = tempfile.mkstemp(suffix=".png", prefix="kicad_ai_in_")
        os.close(fd)
        try:
            with open(path, "wb") as f:
                f.write(data)
            img = wx.Image(path, wx.BITMAP_TYPE_ANY)
            if not img.IsOk():
                return data
            w, h = img.GetWidth(), img.GetHeight()
            if w > max_width or h > max_height:
                scale = min(max_width / w, max_height / h)
                img = img.Scale(
                    max(1, int(w * scale)),
                    max(1, int(h * scale)),
                    wx.IMAGE_QUALITY_HIGH,
                )
            return _save_image_to_png_bytes(img)
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass
    except Exception:
        return data


def image_to_base64_png(image_bytes: bytes) -> str:
    return base64.b64encode(image_bytes).decode("ascii")


def make_image_content_block(image_bytes: bytes) -> dict:
    """构造内部格式的图片内容块。"""
    return {
        "type": "image",
        "source": "base64",
        "media_type": "image/png",
        "data": image_to_base64_png(image_bytes),
    }


def capture_viewport_image(
    max_width: int = 1024, max_height: int = 768
) -> bytes | None:
    """兼容 freecad-ai 命名的便捷函数：只返回 PNG 字节。"""
    result = capture_frame_png(max_width, max_height)
    return result[0] if result else None
