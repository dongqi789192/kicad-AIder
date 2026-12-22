"""pytest 公共夹具。"""

from __future__ import annotations

import os
import sys

import pytest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(TESTS_DIR)
for path in (ROOT_DIR, TESTS_DIR):
    if path not in sys.path:
        sys.path.insert(0, path)


@pytest.fixture(autouse=True)
def isolated_config(tmp_path, monkeypatch):
    """每个测试使用独立的配置目录与重置的配置单例。"""
    config_dir = tmp_path / "config"
    monkeypatch.setenv("KICAD_AI_CONFIG_DIR", str(config_dir))
    from kicad_ai import config as config_module

    config_module._config = None
    config_module._config_path = ""
    yield config_dir
    config_module._config = None
    config_module._config_path = ""


@pytest.fixture
def fake_pcbnew(monkeypatch):
    """安装假 pcbnew 并返回 (模块, 一块空板)。"""
    import fake_kicad

    mod = fake_kicad.install()
    board = fake_kicad.BOARD()
    fake_kicad.set_board(board)
    fake_kicad.refresh_count = 0
    fake_kicad.saved_boards.clear()
    fake_kicad.loaded_footprints.clear()
    yield mod, board
    fake_kicad.set_board(None)
    monkeypatch.delitem(sys.modules, "pcbnew", raising=False)
