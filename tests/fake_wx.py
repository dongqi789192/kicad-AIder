"""测试用的极简 wx 假实现（只覆盖聊天面板/设置对话框用到的 API）。"""

from __future__ import annotations

import sys
import types

# ── 常量 ────────────────────────────────────────────────────────
VERTICAL = 1
HORIZONTAL = 2
EXPAND = 4
ALIGN_CENTER_VERTICAL = 8
RIGHT = 16
LEFT = 32
TOP = 64
ALL = 128
CB_READONLY = 256
BU_EXACTFIT = 512
TE_MULTILINE = 1024
TE_READONLY = 2048
TE_PROCESS_ENTER = 4096
TE_PROCESS_TAB = 8192
TE_RICH2 = 16384
TE_PASSWORD = 32768
BORDER_SUNKEN = 65536
DEFAULT_FRAME_STYLE = 1
DEFAULT_DIALOG_STYLE = 1
RESIZE_BORDER = 2
FRAME_TOOL_WINDOW = 4
FRAME_FLOAT_ON_PARENT = 8
FD_OPEN = 1
FD_FILE_MUST_EXIST = 2
FD_MULTIPLE = 4
ID_OK = 5100
ID_CANCEL = 5101
OK = 1
ICON_INFORMATION = 2
ICON_WARNING = 4
ICON_ERROR = 8
ICON_QUESTION = 16
YES_NO = 32
YES = 64
NO = 128
WXK_RETURN = 13
WXK_NUMPAD_ENTER = 370
SYS_COLOUR_WINDOW = 4
FONTFAMILY_TELETYPE = 1
FONTFAMILY_SWISS = 2
FONTSTYLE_NORMAL = 0
FONTWEIGHT_NORMAL = 0
FONTWEIGHT_BOLD = 1
BITMAP_TYPE_PNG = 1
BITMAP_TYPE_ANY = 2
IMAGE_QUALITY_HIGH = 1
EVT_BUTTON = "button"
EVT_COMBOBOX = "combobox"
EVT_KEY_DOWN = "key_down"
EVT_CLOSE = "close"

_windows = []


class Colour:
    def __init__(self, value="#ffffff"):
        if isinstance(value, tuple):
            self._hex = "#%02x%02x%02x" % value[:3]
        else:
            self._hex = str(value)

    def Red(self):
        return int(self._hex[1:3], 16)

    def Green(self):
        return int(self._hex[3:5], 16)

    def Blue(self):
        return int(self._hex[5:7], 16)


class Rect:
    def __init__(self, x=0, y=0, width=1200, height=800):
        self.x, self.y, self.width, self.height = x, y, width, height


class _SystemSettings:
    @staticmethod
    def GetColour(colour_id):
        return Colour("#ffffff")


class _Event:
    def __init__(self, key=0, ctrl=False):
        self._key = key
        self._ctrl = ctrl
        self._skipped = False

    def GetKeyCode(self):
        return self._key

    def ControlDown(self):
        return self._ctrl

    def Skip(self):
        self._skipped = True


class Window:
    def __init__(self, parent=None, id=-1, title="", style=0, size=(-1, -1)):
        self._parent = parent
        self._title = title
        self._name = title or type(self).__name__
        self._style = style
        self._children = []
        self._handlers = {}
        self._value = ""
        self._label = ""
        self._selection = 0
        self._choices = []
        self._shown = True
        self._enabled = True
        self._text = []
        self._size = size
        self._rect = Rect(0, 0, size[0] if size[0] > 0 else 1200, size[1] if size[1] > 0 else 800)
        if parent is not None and hasattr(parent, "_children"):
            parent._children.append(self)

    # 通用
    def Bind(self, event, handler):
        self._handlers.setdefault(event, []).append(handler)

    def SetSizer(self, sizer):
        self._sizer = sizer

    def Layout(self):
        pass

    def SetToolTip(self, tip):
        pass

    def SetBackgroundColour(self, colour):
        pass

    def Enable(self, value=True):
        self._enabled = bool(value)

    def Disable(self):
        self._enabled = False

    def Show(self, show=True):
        self._shown = show

    def Raise(self):
        pass

    def Refresh(self):
        pass

    def Destroy(self):
        if self in _windows:
            _windows.remove(self)

    def GetChildren(self):
        return list(self._children)

    def GetScreenRect(self):
        return self._rect

    def GetRect(self):
        return self._rect

    def SetRect(self, rect):
        self._rect = rect

    def SetGeometry(self, geom):
        x, y, w, h = geom
        self._rect = Rect(x, y, w, h)

    def SetSize(self, size):
        self._rect = Rect(self._rect.x, self._rect.y, size[0], size[1])

    def SetPosition(self, pos):
        self._rect = Rect(pos[0], pos[1], self._rect.width, self._rect.height)

    def SetMinSize(self, size):
        pass

    def SetTitle(self, title):
        self._title = title

    def GetTitle(self):
        return self._title

    def SetName(self, name):
        self._name = name

    def GetName(self):
        return self._name

    def IsShown(self):
        return self._shown

    def GetMenuBar(self):
        return None

    def GetTopLevelParent(self):
        win = self
        while getattr(win, "_parent", None) is not None:
            win = win._parent
        return win

    def SetFont(self, font):
        pass

    def SetIcon(self, icon):
        pass

    # 文本类控件
    def SetValue(self, value):
        self._value = str(value)

    def GetValue(self):
        return self._value

    def SetLabel(self, label):
        self._label = str(label)

    def GetLabel(self):
        return self._label

    def SetSelection(self, index):
        self._selection = index

    def GetSelection(self):
        return self._selection

    def Append(self, value):
        self._choices.append(value)

    def Clear(self):
        self._choices = []
        self._value = ""
        self._text = []

    def GetLastPosition(self):
        return sum(len(t) for t in self._text)

    def ShowPosition(self, pos):
        pass

    def SetEditable(self, editable):
        pass

    def SetDefaultStyle(self, attr):
        pass

    def WriteText(self, text):
        self._text.append(str(text))

    def AppendText(self, text):
        self._text.append(str(text))

    def GetText(self):
        return "".join(self._text)


class Panel(Window):
    pass


class Frame(Window):
    def __init__(self, parent=None, id=-1, title="", style=0, size=(-1, -1)):
        super().__init__(parent, id, title, style, size)
        _windows.append(self)

    def CentreOnParent(self):
        pass


class Dialog(Window):
    def __init__(self, parent=None, title="", style=0, size=(-1, -1)):
        super().__init__(parent, -1, title, style, size)
        self._modal_result = None
        self._modal_return = ID_OK

    def ShowModal(self):
        return self._modal_return

    def EndModal(self, result):
        self._modal_result = result

    def SetMinSize(self, size):
        pass

    def SetSize(self, size):
        self._rect = Rect(0, 0, size[0], size[1])


class Button(Window):
    def __init__(self, parent=None, id=-1, label="", style=0, **kw):
        super().__init__(parent)
        self._label = label


class StaticText(Window):
    def __init__(self, parent=None, id=-1, label="", **kw):
        super().__init__(parent)
        self._label = label


class Icon:
    def __init__(self, *args, **kwargs):
        pass


class CheckBox(Window):
    def __init__(self, parent=None, label="", **kw):
        super().__init__(parent)
        self._label = label
        self._checked = False

    def SetValue(self, value):
        self._checked = bool(value)

    def GetValue(self):
        return self._checked


class TextCtrl(Window):
    def __init__(self, parent=None, id=-1, value="", style=0, size=(-1, -1)):
        super().__init__(parent, id, "", style, size)
        self._value = value

    def GetValue(self):
        return self._value


class ComboBox(Window):
    def __init__(self, parent=None, id=-1, value="", choices=None, style=0):
        super().__init__(parent)
        self._choices = list(choices or [])
        self._value = value
        self._selection = 0

    def GetValue(self):
        return self._value

    def SetValue(self, value):
        self._value = value

    def GetSelection(self):
        return self._selection

    def SetSelection(self, index):
        self._selection = index


class _Sizer:
    def __init__(self, *args, **kwargs):
        self.items = []

    def Add(self, item, *args, **kwargs):
        self.items.append(item)

    def AddStretchSpacer(self, *args, **kwargs):
        pass

    def AddGrowableCol(self, *args, **kwargs):
        pass


class BoxSizer(_Sizer):
    def __init__(self, orient=VERTICAL):
        super().__init__()
        self.orient = orient


class FlexGridSizer(_Sizer):
    def __init__(self, cols=2, vgap=0, hgap=0):
        super().__init__()


class SingleChoiceDialog(Dialog):
    def __init__(self, parent, message, caption, choices):
        super().__init__(parent, title=caption)
        self._choices = list(choices)
        self._selection = 0

    def GetStringSelection(self):
        return self._choices[self._selection]


class FileDialog(Dialog):
    def __init__(self, parent, message, wildcard="", style=0):
        super().__init__(parent, title=message)
        self._paths = []

    def GetPaths(self):
        return self._paths


class TextAttr:
    def __init__(self, colour=None):
        self.colour = colour


class Font:
    def __init__(self, *args, **kwargs):
        pass


class _Clipboard:
    def Open(self):
        return False

    def SetData(self, data):
        pass

    def Close(self):
        pass


class TextDataObject:
    def __init__(self, text=""):
        self.text = text


def CallAfter(fn, *args, **kwargs):
    fn(*args, **kwargs)


def GetTopLevelWindows():
    return [w for w in _windows if isinstance(w, Frame)]


def MessageBox(message, caption="", style=0, parent=None):
    return OK


def GetTextFromUser(message, caption="", default="", parent=None):
    return ""


def install(monkeypatch=None):
    mod = types.ModuleType("wx")
    for name, value in list(globals().items()):
        if not name.startswith("_") and name not in ("install",):
            setattr(mod, name, value)
    mod.SystemSettings = _SystemSettings
    mod.TheClipboard = _Clipboard()
    mod.CallAfter = CallAfter
    mod.GetTopLevelWindows = GetTopLevelWindows
    mod.MessageBox = MessageBox
    mod.GetTextFromUser = GetTextFromUser
    sys.modules["wx"] = mod
    return mod
