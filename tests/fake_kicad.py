"""测试用的 pcbnew 假实现（覆盖插件工具用到的 API 子集）。"""

from __future__ import annotations

import os
import types

F_Cu = 0
B_Cu = 31
F_SilkS = 37
Edge_Cuts = 44
PCB_LAYER_ID_COUNT = 60
SHAPE_T_SEGMENT = 0
DEGREES_T = 1


class VECTOR2I:
    def __init__(self, x=0, y=0):
        self.x = int(x)
        self.y = int(y)

    def __repr__(self):
        return f"VECTOR2I({self.x}, {self.y})"


class EDA_ANGLE:
    def __init__(self, degrees=0.0, unit=None):
        self._degrees = float(degrees)

    def AsDegrees(self):
        return self._degrees


class LIB_ID:
    def __init__(self, lib="", item=""):
        self._lib = str(lib)
        self._item = str(item)

    def GetLibNickname(self):
        return self._lib

    def GetLibItemName(self):
        return self._item


class PAD:
    def __init__(self, number="1", netname="", pos=None, size_x=1_000_000, size_y=1_000_000):
        self.number = number
        self.netname = netname
        self.pos = pos or VECTOR2I()
        self.size_x = size_x
        self.size_y = size_y

    def GetNumber(self):
        return self.number

    def GetNetname(self):
        return self.netname

    def GetPosition(self):
        return self.pos

    def GetSizeX(self):
        return self.size_x

    def GetSizeY(self):
        return self.size_y


class FOOTPRINT:
    def __init__(self, reference="REF**", value="", lib="", item="", x=0, y=0):
        self.reference = reference
        self.value = value
        self.fpid = LIB_ID(lib, item)
        self.pos = VECTOR2I(x, y)
        self.angle = 0.0
        self.layer = F_Cu
        self.flipped = False
        self._pads = [PAD("1", "", VECTOR2I(x - 500000, y)), PAD("2", "", VECTOR2I(x + 500000, y))]

    def GetReference(self):
        return self.reference

    def SetReference(self, ref):
        self.reference = ref

    def GetValue(self):
        return self.value

    def SetValue(self, value):
        self.value = value

    def GetFPID(self):
        return self.fpid

    def SetFPID(self, fpid):
        self.fpid = fpid

    def GetPosition(self):
        return self.pos

    def SetPosition(self, pos):
        self.pos = pos

    def GetOrientationDegrees(self):
        return self.angle

    def GetOrientation(self):
        return EDA_ANGLE(self.angle)

    def SetOrientation(self, angle):
        self.angle = angle.AsDegrees()

    def SetOrientationDegrees(self, angle):
        self.angle = float(angle)

    def GetLayer(self):
        return self.layer

    def SetLayer(self, layer):
        self.layer = layer

    def IsFlipped(self):
        return self.flipped

    def Flip(self, pos, flip_left_right=False):
        self.flipped = not self.flipped
        self.layer = B_Cu if self.flipped else F_Cu

    def Pads(self):
        return list(self._pads)


class PCB_TRACK:
    def __init__(self, board=None):
        self.board = board
        self.start = VECTOR2I()
        self.end = VECTOR2I()
        self.width = 0
        self.layer = F_Cu
        self._net = None

    def SetStart(self, pos):
        self.start = pos

    def SetEnd(self, pos):
        self.end = pos

    def GetStart(self):
        return self.start

    def GetEnd(self):
        return self.end

    def SetWidth(self, width):
        self.width = width

    def GetWidth(self):
        return self.width

    def SetLayer(self, layer):
        self.layer = layer

    def GetLayer(self):
        return self.layer

    def SetNet(self, net):
        self._net = net

    def GetNetname(self):
        return self._net.name if self._net is not None else ""

    def GetClass(self):
        return "PCB_TRACK"


class PCB_VIA(PCB_TRACK):
    def __init__(self, board=None):
        super().__init__(board)
        self.pos = VECTOR2I()
        self.drill = 0
        self.layers = (F_Cu, B_Cu)
        self.free = False

    def SetPosition(self, pos):
        self.pos = pos

    def GetPosition(self):
        return self.pos

    def SetDrill(self, drill):
        self.drill = drill

    def GetDrill(self):
        return self.drill

    def SetLayerPair(self, top, bottom):
        self.layers = (top, bottom)

    def SetIsFree(self, value):
        self.free = bool(value)

    def GetClass(self):
        return "PCB_VIA"


class PCB_SHAPE:
    def __init__(self, board=None):
        self.board = board
        self.shape = 0
        self.start = VECTOR2I()
        self.end = VECTOR2I()
        self.layer = Edge_Cuts
        self.width = 0

    def SetShape(self, shape):
        self.shape = shape

    def SetStart(self, pos):
        self.start = pos

    def SetEnd(self, pos):
        self.end = pos

    def GetStart(self):
        return self.start

    def GetEnd(self):
        return self.end

    def SetLayer(self, layer):
        self.layer = layer

    def GetLayer(self):
        return self.layer

    def SetWidth(self, width):
        self.width = width

    def GetWidth(self):
        return self.width


class PCB_TEXT:
    def __init__(self, board=None):
        self.board = board
        self.text = ""
        self.pos = VECTOR2I()
        self.layer = F_SilkS
        self.size = VECTOR2I(1_000_000, 1_000_000)
        self.thickness = 0

    def SetText(self, text):
        self.text = text

    def GetText(self):
        return self.text

    def SetPosition(self, pos):
        self.pos = pos

    def GetPosition(self):
        return self.pos

    def SetLayer(self, layer):
        self.layer = layer

    def GetLayer(self):
        return self.layer

    def SetTextSize(self, size):
        self.size = size

    def SetTextThickness(self, thickness):
        self.thickness = thickness


class _Poly:
    def __init__(self):
        self.points = []
        self.outlines = 0

    def NewOutline(self):
        self.outlines += 1

    def Append(self, x, y=None):
        if y is None and hasattr(x, "x"):
            self.points.append((x.x, x.y))
        else:
            self.points.append((x, y))


class ZONE:
    def __init__(self, board=None):
        self.board = board
        self.layer = F_Cu
        self._net = None
        self.clearance = 0
        self._outline = _Poly()

    def SetLayer(self, layer):
        self.layer = layer

    def GetLayer(self):
        return self.layer

    def SetNet(self, net):
        self._net = net

    def GetNetname(self):
        return self._net.name if self._net is not None else ""

    def SetLocalClearance(self, clearance):
        self.clearance = clearance

    def Outline(self):
        return self._outline

    def GetClass(self):
        return "ZONE"


class ZONE_FILLER:
    def __init__(self, board):
        self.board = board

    def Fill(self, zones):
        self.board.fill_count += 1


class FakeNet:
    def __init__(self, name):
        self.name = name


class _NetsMap:
    def __init__(self, nets):
        self._nets = nets

    def keys(self):
        return list(self._nets.keys())

    def __getitem__(self, key):
        return self._nets[key]

    def has_key(self, key):
        return key in self._nets


class _Box:
    def __init__(self, x=0, y=0, w=50_000_000, h=30_000_000):
        self._x, self._y, self._w, self._h = x, y, w, h

    def GetX(self):
        return self._x

    def GetY(self):
        return self._y

    def GetWidth(self):
        return self._w

    def GetHeight(self):
        return self._h


class BOARD:
    def __init__(self, file_name=""):
        self.file_name = file_name
        self.footprints = []
        self.tracks = []
        self.drawings = []
        self.zones = []
        self.nets = {"": FakeNet(""), "GND": FakeNet("GND"), "VCC": FakeNet("VCC")}
        self.copper_layer_count = 2
        self.layer_map = {
            F_Cu: "F.Cu",
            B_Cu: "B.Cu",
            F_SilkS: "F.SilkS",
            Edge_Cuts: "Edge.Cuts",
        }
        self.fill_count = 0

    def GetFileName(self):
        return self.file_name

    def GetFootprints(self):
        return list(self.footprints)

    def GetTracks(self):
        return list(self.tracks)

    def Zones(self):
        return list(self.zones)

    def GetDrawings(self):
        return list(self.drawings)

    def GetLayerID(self, name):
        for lid, lname in self.layer_map.items():
            if lname == name:
                return lid
        return -1

    def GetLayerName(self, layer_id):
        return self.layer_map.get(layer_id, str(layer_id))

    def IsLayerEnabled(self, layer_id):
        return layer_id in self.layer_map

    def GetCopperLayerCount(self):
        return self.copper_layer_count

    def GetNetCount(self):
        return len([k for k in self.nets if k])

    def GetNetsByName(self):
        return _NetsMap(self.nets)

    def GetNetInfo(self):
        nets = self.nets

        class _Info:
            def NetsByName(self):
                return _NetsMap(nets)

        return _Info()

    def FindNet(self, name):
        return self.nets.get(name)

    def FindFootprintByReference(self, ref):
        for fp in self.footprints:
            if fp.reference == ref:
                return fp
        return None

    def GetBoardEdgesBoundingBox(self):
        return _Box()

    def Add(self, item):
        if isinstance(item, FOOTPRINT):
            self.footprints.append(item)
        elif isinstance(item, PCB_TRACK):
            self.tracks.append(item)
        elif isinstance(item, (PCB_SHAPE, PCB_TEXT)):
            self.drawings.append(item)
        elif isinstance(item, ZONE):
            self.zones.append(item)

    def Remove(self, item):
        for collection in (self.footprints, self.tracks, self.drawings, self.zones):
            if item in collection:
                collection.remove(item)
                return True
        return False


_board: BOARD | None = None
refresh_count = 0
saved_boards: list[tuple[str, BOARD]] = []
loaded_footprints: list[tuple[str, str]] = []


def GetBoard():
    return _board


def set_board(board):
    global _board
    _board = board


def SaveBoard(path, board):
    saved_boards.append((path, board))
    with open(path, "w", encoding="utf-8") as f:
        f.write("(kicad_pcb (version 20240108))\n")


def FootprintLoad(lib_path, fp_name):
    loaded_footprints.append((lib_path, fp_name))
    lib = os.path.basename(lib_path)
    if lib.endswith(".pretty"):
        lib = lib[: -len(".pretty")]
    return FOOTPRINT(reference="REF**", value=fp_name, lib=lib, item=fp_name)


def Refresh():
    global refresh_count
    refresh_count += 1


def GetCurrentSelection():
    return []


class ActionPlugin:
    registered = []

    def register(self):
        ActionPlugin.registered.append(self)


def install(monkeypatch=None):
    """把假 pcbnew 模块安装到 sys.modules，返回模块对象。"""
    import sys

    mod = types.ModuleType("pcbnew")
    for name in (
        "VECTOR2I", "EDA_ANGLE", "LIB_ID", "PAD", "FOOTPRINT", "PCB_TRACK", "PCB_VIA",
        "PCB_SHAPE", "PCB_TEXT", "ZONE", "ZONE_FILLER", "BOARD", "ActionPlugin",
        "GetBoard", "set_board", "SaveBoard", "FootprintLoad", "Refresh",
        "GetCurrentSelection",
        "F_Cu", "B_Cu", "F_SilkS", "Edge_Cuts", "PCB_LAYER_ID_COUNT",
        "SHAPE_T_SEGMENT", "DEGREES_T",
    ):
        setattr(mod, name, globals()[name])
    sys.modules["pcbnew"] = mod
    return mod
