import importlib.util
import os
import sys
import types

import fake_kicad


def test_plugin_registration_and_run(monkeypatch):
    fake_pcbnew = fake_kicad.install()
    fake_pcbnew.ActionPlugin.registered.clear()

    fake_wx = types.ModuleType("wx")
    monkeypatch.setitem(sys.modules, "wx", fake_wx)

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    init_path = os.path.join(root, "__init__.py")
    spec = importlib.util.spec_from_file_location("kicad_ai_plugin_entry_test", init_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    assert len(fake_pcbnew.ActionPlugin.registered) == 1
    plugin = fake_pcbnew.ActionPlugin.registered[0]
    plugin.defaults()
    assert plugin.name == "KiCad AI"
    assert plugin.show_toolbar_button is True
    assert plugin.icon_file_name.endswith("kicad_ai.png")
    assert os.path.isfile(plugin.icon_file_name)

    calls = []
    from kicad_ai.ui import chat_panel as chat_module

    monkeypatch.setattr(chat_module, "show_chat_panel", lambda *a, **k: calls.append(True))
    plugin.Run()
    assert calls == [True]


def test_plugin_skips_registration_without_pcbnew(monkeypatch):
    monkeypatch.delitem(sys.modules, "pcbnew", raising=False)
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    init_path = os.path.join(root, "__init__.py")
    spec = importlib.util.spec_from_file_location("kicad_ai_plugin_entry_test2", init_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module._registered is False
