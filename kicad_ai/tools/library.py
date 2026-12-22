"""KiCad 封装库 / 符号库定位与搜索。

通过解析 ``fp-lib-table`` / ``sym-lib-table``（项目级 + 全局级）以及 KiCad 标准安装目录，
在不依赖外部库的情况下找到 ``.pretty`` 封装目录与 ``.kicad_sym`` 符号库。
"""

from __future__ import annotations

import glob
import os
import re
import sys

from . import sexpr


def _kicad_version_dirs() -> list[str]:
    """返回可能存在的 KiCad 版本号目录名（新版本优先）。"""
    return ["10.0", "9.0", "8.0", "7.0", "6.0"]


def _user_config_base() -> str:
    if sys.platform.startswith("win"):
        base = os.environ.get("APPDATA") or os.path.join(
            os.path.expanduser("~"), "AppData", "Roaming"
        )
        return os.path.join(base, "kicad")
    if sys.platform == "darwin":
        return os.path.join(os.path.expanduser("~"), "Library", "Preferences", "kicad")
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "kicad")


def _standard_footprint_dirs() -> list[str]:
    candidates: list[str] = []
    for env_name in (
        "KICAD10_FOOTPRINT_DIR",
        "KICAD9_FOOTPRINT_DIR",
        "KICAD8_FOOTPRINT_DIR",
        "KICAD7_FOOTPRINT_DIR",
        "KICAD_FOOTPRINT_DIR",
    ):
        value = os.environ.get(env_name)
        if value:
            candidates.append(value)
    if sys.platform.startswith("win"):
        for ver in _kicad_version_dirs():
            candidates.append(rf"C:\Program Files\KiCad\{ver}\share\kicad\footprints")
    elif sys.platform == "darwin":
        candidates.extend(
            [
                "/Applications/KiCad/KiCad.app/Contents/SharedSupport/footprints",
                "/Applications/KiCad/KiCad.app/Contents/PlugIns/footprints",
            ]
        )
    else:
        candidates.extend(
            [
                "/usr/share/kicad/footprints",
                "/usr/local/share/kicad/footprints",
                "/var/lib/flatpak/app/org.kicad.KiCad/current/active/files/share/kicad/footprints",
            ]
        )
    # 3rdparty 封装目录
    for base in (_user_config_base(),):
        for ver in _kicad_version_dirs():
            candidates.append(os.path.join(base, ver, "3rdparty", "footprints"))
    return [p for p in candidates if os.path.isdir(p)]


def _standard_symbol_dirs() -> list[str]:
    candidates: list[str] = []
    for env_name in (
        "KICAD10_SYMBOL_DIR",
        "KICAD9_SYMBOL_DIR",
        "KICAD8_SYMBOL_DIR",
        "KICAD7_SYMBOL_DIR",
        "KICAD_SYMBOL_DIR",
    ):
        value = os.environ.get(env_name)
        if value:
            candidates.append(value)
    if sys.platform.startswith("win"):
        for ver in _kicad_version_dirs():
            candidates.append(rf"C:\Program Files\KiCad\{ver}\share\kicad\symbols")
    elif sys.platform == "darwin":
        candidates.extend(
            [
                "/Applications/KiCad/KiCad.app/Contents/SharedSupport/symbols",
                "/Applications/KiCad/KiCad.app/Contents/PlugIns/symbols",
            ]
        )
    else:
        candidates.extend(
            [
                "/usr/share/kicad/symbols",
                "/usr/local/share/kicad/symbols",
                "/var/lib/flatpak/app/org.kicad.KiCad/current/active/files/share/kicad/symbols",
            ]
        )
    for base in (_user_config_base(),):
        for ver in _kicad_version_dirs():
            candidates.append(os.path.join(base, ver, "3rdparty", "symbols"))
    return [p for p in candidates if os.path.isdir(p)]


def expand_vars(path: str) -> str:
    """展开 KiCad 的 ``${VAR}`` / ``$(VAR)`` 环境变量。"""
    if not path:
        return ""
    fp_dirs = _standard_footprint_dirs()
    sym_dirs = _standard_symbol_dirs()
    builtin = {}
    if fp_dirs:
        for ver in _kicad_version_dirs():
            builtin[f"KICAD{ver.split('.')[0]}_FOOTPRINT_DIR"] = fp_dirs[0]
        builtin["KICAD_FOOTPRINT_DIR"] = fp_dirs[0]
    if sym_dirs:
        for ver in _kicad_version_dirs():
            builtin[f"KICAD{ver.split('.')[0]}_SYMBOL_DIR"] = sym_dirs[0]
        builtin["KICAD_SYMBOL_DIR"] = sym_dirs[0]

    def _replace(match):
        name = match.group(1)
        return os.environ.get(name) or builtin.get(name) or match.group(0)

    path = re.sub(r"\$\{([A-Za-z0-9_]+)\}", _replace, path)
    path = re.sub(r"\$\(([A-Za-z0-9_]+)\)", _replace, path)
    return os.path.expanduser(path)


def _parse_lib_table(path: str) -> dict[str, str]:
    """解析 fp-lib-table / sym-lib-table，返回 {库名: 展开后的目录}。"""
    result: dict[str, str] = {}
    if not os.path.isfile(path):
        return result
    try:
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
        root = sexpr.parse_one(text)
    except Exception:
        return result
    for lib in sexpr.children(root, "lib"):
        name = sexpr.child_value(lib, "name")
        uri = sexpr.child_value(lib, "uri")
        lib_type = sexpr.child_value(lib, "type")
        if not name or not uri:
            continue
        if lib_type and str(lib_type).lower() not in ("kicad", "legacy", ""):
            # 非 KiCad 目录格式（如 GitHub）无法直接本地加载
            continue
        result[str(name)] = expand_vars(str(uri))
    return result


def _global_lib_table_paths(table_name: str) -> list[str]:
    base = _user_config_base()
    paths = []
    for ver in _kicad_version_dirs():
        paths.append(os.path.join(base, ver, table_name))
    paths.append(os.path.join(base, table_name))
    return paths


def footprint_libraries(project_dir: str | None = None) -> dict[str, str]:
    """返回 {库昵称: .pretty 目录}；优先项目级表，其次全局表，最后扫描标准目录。"""
    libs: dict[str, str] = {}
    # 标准目录扫描（先放入，可被 lib-table 覆盖）
    for root in _standard_footprint_dirs():
        try:
            for name in os.listdir(root):
                if name.endswith(".pretty"):
                    libs.setdefault(name[: -len(".pretty")], os.path.join(root, name))
        except OSError:
            continue
    if project_dir:
        libs.update(_parse_lib_table(os.path.join(project_dir, "fp-lib-table")))
    for table in _global_lib_table_paths("fp-lib-table"):
        libs.update(_parse_lib_table(table))
    return {k: v for k, v in libs.items() if v and os.path.isdir(v)}


def symbol_libraries(project_dir: str | None = None) -> dict[str, str]:
    """返回 {符号库昵称: .kicad_sym 文件路径}。"""
    libs: dict[str, str] = {}
    for root in _standard_symbol_dirs():
        try:
            for name in os.listdir(root):
                if name.endswith(".kicad_sym"):
                    libs.setdefault(name[: -len(".kicad_sym")], os.path.join(root, name))
        except OSError:
            continue
    if project_dir:
        libs.update(_parse_lib_table(os.path.join(project_dir, "sym-lib-table")))
    for table in _global_lib_table_paths("sym-lib-table"):
        libs.update(_parse_lib_table(table))
    return {k: v for k, v in libs.items() if v and os.path.isfile(v)}


def _project_dir_of(board_path: str | None) -> str | None:
    if board_path:
        return os.path.dirname(os.path.abspath(board_path))
    return None


def find_footprint(lib_id: str, project_dir: str | None = None) -> tuple[str, str] | None:
    """按 ``Library:Footprint`` 查找封装，返回 (``.pretty`` 目录, 封装名)。"""
    if not lib_id:
        return None
    lib_id = lib_id.strip()
    if ":" in lib_id:
        lib_name, fp_name = lib_id.split(":", 1)
        libs = footprint_libraries(project_dir)
        path = libs.get(lib_name)
        if path and os.path.isfile(os.path.join(path, fp_name + ".kicad_mod")):
            return path, fp_name
        # 回退：直接在标准目录中查找该库
        for root in _standard_footprint_dirs():
            candidate = os.path.join(root, lib_name + ".pretty")
            if os.path.isfile(os.path.join(candidate, fp_name + ".kicad_mod")):
                return candidate, fp_name
        return None
    # 只给了封装名：在所有库中搜索
    fp_name = lib_id
    for _name, path in footprint_libraries(project_dir).items():
        if os.path.isfile(os.path.join(path, fp_name + ".kicad_mod")):
            return path, fp_name
    return None


def search_footprints(query: str, limit: int = 20, project_dir: str | None = None) -> list[dict]:
    """按关键字搜索封装（匹配库名或封装名）。"""
    q = (query or "").strip().lower()
    if not q:
        return []
    results: list[dict] = []
    libs = footprint_libraries(project_dir)
    for lib_name, path in libs.items():
        lib_matches = q in lib_name.lower()
        try:
            names = sorted(os.listdir(path))
        except OSError:
            continue
        for filename in names:
            if not filename.endswith(".kicad_mod"):
                continue
            fp_name = filename[: -len(".kicad_mod")]
            if lib_matches or q in fp_name.lower():
                results.append(
                    {
                        "lib_id": f"{lib_name}:{fp_name}",
                        "library": lib_name,
                        "name": fp_name,
                        "path": path,
                    }
                )
                if len(results) >= limit:
                    return results
    return results


def list_footprint_libraries(project_dir: str | None = None) -> list[str]:
    return sorted(footprint_libraries(project_dir).keys())


def find_symbol_file(lib_name: str, project_dir: str | None = None) -> str | None:
    libs = symbol_libraries(project_dir)
    path = libs.get(lib_name)
    if path and os.path.isfile(path):
        return path
    for root in _standard_symbol_dirs():
        candidate = os.path.join(root, lib_name + ".kicad_sym")
        if os.path.isfile(candidate):
            return candidate
    return None


def get_symbol_node(lib_id: str, project_dir: str | None = None):
    """从符号库加载 ``Library:Symbol`` 的 S 表达式定义节点。"""
    if ":" not in (lib_id or ""):
        return None
    lib_name, sym_name = lib_id.split(":", 1)
    path = find_symbol_file(lib_name, project_dir)
    if not path:
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            root = sexpr.parse_one(f.read())
    except Exception:
        return None
    for node in sexpr.children(root, "symbol"):
        if len(node) > 1 and str(node[1]) == sym_name:
            return node
    return None


def search_symbols(query: str, limit: int = 20, project_dir: str | None = None) -> list[dict]:
    """按关键字搜索符号（匹配库名或符号名）。"""
    q = (query or "").strip().lower()
    if not q:
        return []
    results: list[dict] = []
    libs = symbol_libraries(project_dir)
    pattern = re.compile(r'\n\s{2}\(symbol "([^"]+)"')
    for lib_name, path in libs.items():
        lib_matches = q in lib_name.lower()
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            continue
        for match in pattern.finditer(text):
            sym_name = match.group(1)
            if sym_name.startswith("~") or ":" in sym_name:
                continue
            if lib_matches or q in sym_name.lower():
                results.append(
                    {"lib_id": f"{lib_name}:{sym_name}", "library": lib_name, "name": sym_name}
                )
                if len(results) >= limit:
                    return results
    return results
