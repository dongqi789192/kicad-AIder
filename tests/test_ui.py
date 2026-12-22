import time

import pytest

import fake_wx
from kicad_ai.config import get_config, reload_config, save_current_config
from kicad_ai.llm.client import LLMStreamEvent
from kicad_ai.ui import worker as worker_module


class FakeStreamClient:
    api_style = "openai"
    model = "fake"
    response_truncated = False

    def __init__(self, text):
        self.text = text

    def stream_with_tools(self, messages, system="", tools=None):
        yield LLMStreamEvent(type="text_delta", text=self.text)
        yield LLMStreamEvent(type="done")


@pytest.fixture
def wx_env(monkeypatch):
    mod = fake_wx.install()
    fake_wx._windows.clear()
    from kicad_ai.ui import chat_panel

    chat_panel._chat_panel = None
    chat_panel._host_frame = None
    chat_panel._aui_manager = None
    chat_panel._docked = False
    frame = mod.Frame(None, title="PCB Editor")
    frame.SetName("PcbFrame")
    yield mod, frame
    chat_panel.close_chat_panel()
    fake_wx._windows.clear()
    monkeypatch.delitem(__import__("sys").modules, "wx", raising=False)


def _wait_until(condition, timeout=3.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return False


def test_chat_panel_send_flow(wx_env, monkeypatch):
    mod, frame = wx_env
    from kicad_ai.ui.chat_panel import ChatPanel

    monkeypatch.setattr(worker_module, "create_client", lambda cfg: FakeStreamClient("Hello from fake"))
    panel = ChatPanel(frame, frame=frame)
    panel.input.SetValue("你好")
    panel._on_send(None)

    assert _wait_until(lambda: panel.worker is None and len(panel.conversation.messages) >= 2)
    msgs = panel.conversation.messages
    assert msgs[0] == {"role": "user", "content": "你好"}
    assert msgs[1]["role"] == "assistant"
    assert msgs[1]["content"] == "Hello from fake"
    assert "Hello from fake" in panel.transcript.GetText()
    assert panel.send_btn._enabled is True
    assert panel.stop_btn._enabled is False
    from kicad_ai.core.conversation import Conversation

    assert panel.conversation.conversation_id in Conversation.list_saved()


def test_plan_reviews_code_and_act_executes(wx_env, monkeypatch):
    mod, frame = wx_env
    from kicad_ai.ui.chat_panel import ChatPanel

    code_text = "```python\nprint('hi')\n```"
    monkeypatch.setattr(worker_module, "create_client", lambda cfg: FakeStreamClient(code_text))
    panel = ChatPanel(frame, frame=frame)
    reviewed, executed = [], []
    monkeypatch.setattr(panel, "_review_generated_code", lambda code: reviewed.append(code))
    monkeypatch.setattr(panel, "_execute_generated_code", lambda code: executed.append(code))

    # Plan 模式
    panel.mode_combo.SetSelection(0)
    panel.input.SetValue("写代码")
    panel._on_send(None)
    assert _wait_until(lambda: panel.worker is None and reviewed)
    assert reviewed == ["print('hi')"]

    # Act 模式（无工具调用 -> 自动执行代码）
    panel.mode_combo.SetSelection(1)
    panel.input.SetValue("写代码")
    panel._on_send(None)
    assert _wait_until(lambda: panel.worker is None and executed)
    assert executed == ["print('hi')"]


def test_capture_and_attachments(wx_env, monkeypatch):
    mod, frame = wx_env
    from kicad_ai.ui import chat_panel

    monkeypatch.setattr(
        chat_panel,
        "capture_frame_png",
        lambda max_width=1024, max_height=768, frame=None: (b"\x89PNGfake", 640, 480),
    )
    panel = chat_panel.ChatPanel(frame, frame=frame)
    block = panel._capture_now(announce=True)
    assert block is not None
    assert len(panel.pending_images) == 1
    assert "图片" in panel.attach_label.GetLabel()
    assert "已截取当前画面" in panel.transcript.GetText()
    panel._clear_attachments()
    assert panel.pending_images == []


def test_cycle_capture_mode_and_mode_change(wx_env):
    mod, frame = wx_env
    from kicad_ai.ui.chat_panel import ChatPanel

    panel = ChatPanel(frame, frame=frame)
    cfg = get_config()
    assert cfg.viewport_capture == "off"
    panel._on_cycle_capture_mode(None)
    assert cfg.viewport_capture == "every_message"
    panel._on_cycle_capture_mode(None)
    assert cfg.viewport_capture == "after_changes"
    panel.mode_combo.SetSelection(1)
    panel._on_mode_changed(None)
    assert cfg.mode == "act"


def test_settings_dialog_ok_and_provider_preset(wx_env):
    mod, frame = wx_env
    from kicad_ai.ui.settings_dialog import SettingsDialog

    dlg = SettingsDialog(frame)
    dlg.provider_combo.SetValue("openai")
    dlg._on_provider_selected(None)
    assert "api.openai.com" in dlg.base_url_ctrl.GetValue()
    dlg.model_ctrl.SetValue("gpt-4o-mini")
    dlg.temp_ctrl.SetValue("0.5")
    dlg.max_tokens_ctrl.SetValue("1024")
    dlg.tools_check.SetValue(True)
    dlg.capture_combo.SetValue("every_message")
    dlg._on_ok(None)

    cfg = reload_config()
    assert cfg.provider.name == "openai"
    assert cfg.provider.model == "gpt-4o-mini"
    assert cfg.temperature == 0.5
    assert cfg.max_tokens == 1024
    assert cfg.enable_tools is True
    assert cfg.viewport_capture == "every_message"


def test_show_chat_panel_floating_and_singleton(wx_env):
    mod, frame = wx_env
    from kicad_ai.ui import chat_panel

    panel = chat_panel.show_chat_panel(frame)
    assert panel is not None
    assert chat_panel._docked is False
    assert chat_panel._host_frame.GetTitle() == "KiCad AI"
    again = chat_panel.show_chat_panel(frame)
    assert again is panel
    chat_panel.close_chat_panel()
    assert chat_panel._chat_panel is None
