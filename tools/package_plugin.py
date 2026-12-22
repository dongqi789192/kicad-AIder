#!/usr/bin/env python3
"""打包 KiCad PCM 插件 zip。

KiCad 插件和内容管理器（PCM）要求压缩包根目录包含 ``metadata.json`` 与
``plugins/`` 目录，插件内容放在 ``plugins/`` 下。生成结果位于 ``dist/``。

用法：
    python3 tools/package_plugin.py
"""

from __future__ import annotations

import hashlib
import json
import os
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIST = os.path.join(ROOT, "dist")

EXCLUDE_DIRS = {
    "__pycache__",
    ".git",
    ".pytest_cache",
    "tests",
    "dist",
    "tools",
    ".idea",
    ".vscode",
}
EXCLUDE_SUFFIXES = (".pyc", ".pyo", ".tmp")


def _collect_plugin_files() -> list[tuple[str, str]]:
    files = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in EXCLUDE_DIRS]
        rel_dir = os.path.relpath(dirpath, ROOT)
        for filename in filenames:
            if filename.endswith(EXCLUDE_SUFFIXES):
                continue
            if filename == "metadata.json" and rel_dir == ".":
                continue
            if filename.endswith((".md",)) and rel_dir == ".":
                # README / LICENSE 不进入插件运行目录（保留 LICENSE）
                if filename.upper().startswith("README"):
                    continue
            src = os.path.join(dirpath, filename)
            rel = os.path.relpath(src, ROOT)
            files.append((src, rel))
    return sorted(files, key=lambda x: x[1])


def build() -> str:
    with open(os.path.join(ROOT, "metadata.json"), "r", encoding="utf-8") as f:
        metadata = json.load(f)
    version = metadata["versions"][0]["version"]
    os.makedirs(DIST, exist_ok=True)
    zip_path = os.path.join(DIST, f"kicad-aider-{version}-pcm.zip")

    plugin_files = _collect_plugin_files()
    install_size = sum(os.path.getsize(src) for src, _ in plugin_files)

    updated = json.loads(json.dumps(metadata))
    for entry in updated.get("versions", []):
        entry["install_size"] = install_size
        # 按 PCM 规范，包内 metadata.json 不包含 download_* 字段
        for key in ("download_url", "download_sha256", "download_size"):
            entry.pop(key, None)

    icon_path = os.path.join(ROOT, "resources", "icons", "icon.png")
    if not os.path.isfile(icon_path):
        icon_path = os.path.join(ROOT, "resources", "icons", "kicad_ai.png")

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("metadata.json", json.dumps(updated, indent=2, ensure_ascii=False))
        if os.path.isfile(icon_path):
            zf.write(icon_path, "resources/icon.png")
        for src, rel in plugin_files:
            zf.write(src, os.path.join("plugins", rel))

    size = os.path.getsize(zip_path)
    with open(zip_path, "rb") as f:
        sha256 = hashlib.sha256(f.read()).hexdigest()
    print(f"已生成: {zip_path}")
    print(f"文件数: {len(plugin_files)}, 解压大小: {install_size} bytes, zip 大小: {size} bytes")
    print(f"SHA256: {sha256}")
    return zip_path


if __name__ == "__main__":
    build()
