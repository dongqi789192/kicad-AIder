"""AI 设置对话框（wx）。"""

from __future__ import annotations

import threading

from ..config import (
    ProviderConfig,
    get_config,
    save_current_config,
)
from ..llm.client import LLMClient, LLMError
from ..llm.providers import PROVIDERS, get_provider_names


def _wx():
    import wx

    return wx


class SettingsDialog:
    """打开模态设置对话框；实际窗口在 ``create_dialog`` 中构建。"""

    def __init__(self, parent=None):
        self.parent = parent
        self.cfg = get_config()
        self._test_result = None
        self.dialog = self._build()

    # ── 构建界面 ────────────────────────────────────────────────

    def _build(self):
        wx = _wx()
        dlg = wx.Dialog(
            self.parent,
            title="KiCad AI 设置",
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        dlg.SetMinSize((620, 640))
        root = wx.BoxSizer(wx.VERTICAL)

        grid = wx.FlexGridSizer(cols=2, vgap=8, hgap=10)
        grid.AddGrowableCol(1, 1)

        # 连接档案
        self.profile_combo = wx.ComboBox(
            dlg, style=wx.CB_READONLY, choices=list(self.cfg.profiles.keys())
        )
        if self.cfg.active_profile in self.cfg.profiles:
            self.profile_combo.SetValue(self.cfg.active_profile)
        profile_row = wx.BoxSizer(wx.HORIZONTAL)
        profile_row.Add(self.profile_combo, 1, wx.EXPAND | wx.RIGHT, 6)
        new_btn = wx.Button(dlg, label="新建")
        del_btn = wx.Button(dlg, label="删除")
        profile_row.Add(new_btn, 0, wx.RIGHT, 4)
        profile_row.Add(del_btn, 0)
        grid.Add(wx.StaticText(dlg, label="连接档案"), 0, wx.ALIGN_CENTER_VERTICAL)
        grid.Add(profile_row, 1, wx.EXPAND)

        self.provider_combo = wx.ComboBox(
            dlg, style=wx.CB_READONLY, choices=get_provider_names()
        )
        grid.Add(wx.StaticText(dlg, label="供应商"), 0, wx.ALIGN_CENTER_VERTICAL)
        grid.Add(self.provider_combo, 1, wx.EXPAND)

        self.base_url_ctrl = wx.TextCtrl(dlg)
        grid.Add(wx.StaticText(dlg, label="Base URL"), 0, wx.ALIGN_CENTER_VERTICAL)
        grid.Add(self.base_url_ctrl, 1, wx.EXPAND)

        self.model_ctrl = wx.TextCtrl(dlg)
        grid.Add(wx.StaticText(dlg, label="模型"), 0, wx.ALIGN_CENTER_VERTICAL)
        grid.Add(self.model_ctrl, 1, wx.EXPAND)

        self.api_key_ctrl = wx.TextCtrl(dlg, style=wx.TE_PASSWORD)
        grid.Add(wx.StaticText(dlg, label="API Key"), 0, wx.ALIGN_CENTER_VERTICAL)
        grid.Add(self.api_key_ctrl, 1, wx.EXPAND)

        self.temp_ctrl = wx.TextCtrl(dlg)
        grid.Add(wx.StaticText(dlg, label="Temperature"), 0, wx.ALIGN_CENTER_VERTICAL)
        grid.Add(self.temp_ctrl, 1, wx.EXPAND)

        self.max_tokens_ctrl = wx.TextCtrl(dlg)
        grid.Add(wx.StaticText(dlg, label="Max tokens"), 0, wx.ALIGN_CENTER_VERTICAL)
        grid.Add(self.max_tokens_ctrl, 1, wx.EXPAND)

        self.context_ctrl = wx.TextCtrl(dlg)
        grid.Add(wx.StaticText(dlg, label="上下文窗口 (tokens)"), 0, wx.ALIGN_CENTER_VERTICAL)
        grid.Add(self.context_ctrl, 1, wx.EXPAND)

        self.thinking_combo = wx.ComboBox(
            dlg, style=wx.CB_READONLY, choices=["off", "on", "extended"]
        )
        grid.Add(wx.StaticText(dlg, label="思考模式"), 0, wx.ALIGN_CENTER_VERTICAL)
        grid.Add(self.thinking_combo, 1, wx.EXPAND)

        self.vision_combo = wx.ComboBox(
            dlg, style=wx.CB_READONLY, choices=["自动探测", "强制支持视觉", "强制不支持视觉"]
        )
        grid.Add(wx.StaticText(dlg, label="视觉能力"), 0, wx.ALIGN_CENTER_VERTICAL)
        grid.Add(self.vision_combo, 1, wx.EXPAND)

        self.mode_combo = wx.ComboBox(dlg, style=wx.CB_READONLY, choices=["plan", "act"])
        grid.Add(wx.StaticText(dlg, label="默认模式"), 0, wx.ALIGN_CENTER_VERTICAL)
        grid.Add(self.mode_combo, 1, wx.EXPAND)

        self.capture_combo = wx.ComboBox(
            dlg,
            style=wx.CB_READONLY,
            choices=["off", "every_message", "after_changes"],
        )
        grid.Add(wx.StaticText(dlg, label="自动截图"), 0, wx.ALIGN_CENTER_VERTICAL)
        grid.Add(self.capture_combo, 1, wx.EXPAND)

        self.resolution_combo = wx.ComboBox(
            dlg, style=wx.CB_READONLY, choices=["low", "medium", "high"]
        )
        grid.Add(wx.StaticText(dlg, label="截图分辨率"), 0, wx.ALIGN_CENTER_VERTICAL)
        grid.Add(self.resolution_combo, 1, wx.EXPAND)

        root.Add(grid, 0, wx.EXPAND | wx.ALL, 14)

        self.tools_check = wx.CheckBox(dlg, label="启用工具调用（Act 模式）")
        self.autosave_check = wx.CheckBox(dlg, label="工具/代码修改后自动保存板子")
        self.danger_check = wx.CheckBox(dlg, label="危险模式（跳过代码静态检查与超时）")
        root.Add(self.tools_check, 0, wx.LEFT | wx.RIGHT | wx.TOP, 14)
        root.Add(self.autosave_check, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        root.Add(self.danger_check, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)

        self.status_label = wx.StaticText(dlg, label="")
        root.Add(self.status_label, 0, wx.ALL, 14)

        btn_row = wx.BoxSizer(wx.HORIZONTAL)
        self.test_btn = wx.Button(dlg, label="测试连接")
        ok_btn = wx.Button(dlg, wx.ID_OK, label="保存")
        cancel_btn = wx.Button(dlg, wx.ID_CANCEL, label="取消")
        btn_row.Add(self.test_btn, 0, wx.RIGHT, 8)
        btn_row.AddStretchSpacer(1)
        btn_row.Add(ok_btn, 0, wx.RIGHT, 8)
        btn_row.Add(cancel_btn, 0)
        root.Add(btn_row, 0, wx.EXPAND | wx.ALL, 14)

        dlg.SetSizer(root)

        # 事件绑定
        self.profile_combo.Bind(wx.EVT_COMBOBOX, self._on_profile_selected)
        self.provider_combo.Bind(wx.EVT_COMBOBOX, self._on_provider_selected)
        new_btn.Bind(wx.EVT_BUTTON, self._on_new_profile)
        del_btn.Bind(wx.EVT_BUTTON, self._on_delete_profile)
        self.test_btn.Bind(wx.EVT_BUTTON, self._on_test_connection)
        ok_btn.Bind(wx.EVT_BUTTON, self._on_ok)

        self._load_profile(self.profile_combo.GetValue())
        self._load_global()
        return dlg

    def _load_profile(self, label: str):
        profile = self.cfg.profiles.get(label) or self.cfg.provider
        self.provider_combo.SetValue(profile.name)
        self.base_url_ctrl.SetValue(profile.base_url)
        self.model_ctrl.SetValue(profile.model)
        self.api_key_ctrl.SetValue(profile.api_key)
        self.temp_ctrl.SetValue(str(self.cfg.temperature))
        self.max_tokens_ctrl.SetValue(str(self.cfg.max_tokens))
        self.context_ctrl.SetValue(str(profile.context_window or self.cfg.context_window))
        self.thinking_combo.SetValue(profile.thinking or self.cfg.thinking)
        if profile.vision_override is None:
            self.vision_combo.SetSelection(0)
        elif profile.vision_override:
            self.vision_combo.SetSelection(1)
        else:
            self.vision_combo.SetSelection(2)

    def _load_global(self):
        self.mode_combo.SetValue(self.cfg.mode)
        self.capture_combo.SetValue(self.cfg.viewport_capture)
        self.resolution_combo.SetValue(self.cfg.viewport_resolution)
        self.tools_check.SetValue(bool(self.cfg.enable_tools))
        self.autosave_check.SetValue(bool(self.cfg.auto_save_board))
        self.danger_check.SetValue(bool(self.cfg.dangerous_skip_safety))

    # ── 事件处理 ────────────────────────────────────────────────

    def _on_profile_selected(self, event):
        self._save_fields_to_memory()
        self._load_profile(self.profile_combo.GetValue())

    def _on_provider_selected(self, event):
        provider = self.provider_combo.GetValue()
        preset = PROVIDERS.get(provider, {})
        if preset:
            self.base_url_ctrl.SetValue(preset.get("base_url", ""))
            self.model_ctrl.SetValue(preset.get("default_model", ""))

    def _on_new_profile(self, event):
        wx = _wx()
        name = wx.GetTextFromUser("新连接档案名称：", "新建档案", "", self.dialog)
        if not name:
            return
        if name in self.cfg.profiles:
            wx.MessageBox(f"档案 {name} 已存在", "KiCad AI", wx.OK | wx.ICON_WARNING, self.dialog)
            return
        current = self.cfg.profiles.get(self.profile_combo.GetValue(), self.cfg.provider)
        clone = ProviderConfig(
            name=current.name,
            api_key=current.api_key,
            base_url=current.base_url,
            model=current.model,
            params=dict(current.params),
        )
        self.cfg.profiles[name] = clone
        self.profile_combo.Append(name)
        self.profile_combo.SetValue(name)
        self._load_profile(name)

    def _on_delete_profile(self, event):
        wx = _wx()
        name = self.profile_combo.GetValue()
        if len(self.cfg.profiles) <= 1:
            wx.MessageBox("至少保留一个连接档案", "KiCad AI", wx.OK | wx.ICON_WARNING, self.dialog)
            return
        if wx.MessageBox(f"删除连接档案 {name}？", "KiCad AI", wx.YES_NO | wx.ICON_QUESTION, self.dialog) != wx.YES:
            return
        self.cfg.profiles.pop(name, None)
        remaining = list(self.cfg.profiles.keys())
        self.profile_combo.Clear()
        self.profile_combo.Append(remaining)
        self.profile_combo.SetValue(remaining[0])
        self._load_profile(remaining[0])

    def _save_fields_to_memory(self):
        label = self.profile_combo.GetValue()
        if not label:
            return
        profile = self.cfg.profiles.get(label)
        if profile is None:
            profile = ProviderConfig()
            self.cfg.profiles[label] = profile
        profile.name = self.provider_combo.GetValue() or profile.name
        profile.base_url = self.base_url_ctrl.GetValue().strip()
        profile.model = self.model_ctrl.GetValue().strip()
        profile.api_key = self.api_key_ctrl.GetValue().strip()
        try:
            self.cfg.temperature = float(self.temp_ctrl.GetValue())
        except ValueError:
            pass
        try:
            self.cfg.max_tokens = max(1, int(self.max_tokens_ctrl.GetValue()))
        except ValueError:
            pass
        try:
            profile.context_window = max(1000, int(self.context_ctrl.GetValue()))
        except ValueError:
            profile.context_window = None
        thinking = self.thinking_combo.GetValue()
        profile.thinking = thinking or None
        selection = self.vision_combo.GetSelection()
        if selection == 0:
            profile.vision_override = None
        elif selection == 1:
            profile.vision_override = True
        else:
            profile.vision_override = False
        self.cfg.active_profile = label

    def _on_ok(self, event):
        self._save_fields_to_memory()
        self.cfg.mode = self.mode_combo.GetValue() or "plan"
        self.cfg.viewport_capture = self.capture_combo.GetValue() or "off"
        self.cfg.viewport_resolution = self.resolution_combo.GetValue() or "medium"
        self.cfg.enable_tools = self.tools_check.GetValue()
        self.cfg.auto_save_board = self.autosave_check.GetValue()
        self.cfg.dangerous_skip_safety = self.danger_check.GetValue()
        save_current_config()
        self.dialog.EndModal(_wx().ID_OK)

    def _on_test_connection(self, event):
        self._save_fields_to_memory()
        label = self.profile_combo.GetValue()
        profile = self.cfg.profiles.get(label)
        if profile is None:
            return
        self.test_btn.Enable(False)
        self.status_label.SetLabel("正在测试连接...")

        def _run():
            try:
                client = LLMClient(
                    provider_name=profile.name,
                    base_url=profile.base_url,
                    api_key=profile.api_key or self.cfg.provider_keys.get(profile.name, ""),
                    model=profile.model,
                    max_tokens=min(64, self.cfg.max_tokens),
                    temperature=self.cfg.temperature,
                    thinking="off",
                    model_params={},
                )
                reply = client.test_connection()
                caps = client.detect_capabilities()
                profile.vision_detected = caps.get("vision")
                profile.tools_detected = caps.get("tools")
                msg = f"连接成功，模型回复: {reply[:120]}"
                if caps.get("vision") is not None:
                    msg += f"\n视觉能力: {'支持' if caps['vision'] else '不支持'}"
                if caps.get("tools") is not None:
                    msg += f"\n工具调用: {'支持' if caps['tools'] else '不支持'}"
                self._test_result = (True, msg)
            except LLMError as exc:
                self._test_result = (False, f"连接失败: {exc}")
            except Exception as exc:
                self._test_result = (False, f"连接失败: {type(exc).__name__}: {exc}")
            wx = _wx()
            wx.CallAfter(self._show_test_result)

        threading.Thread(target=_run, daemon=True).start()

    def _show_test_result(self):
        if not self._test_result:
            return
        ok, msg = self._test_result
        self.status_label.SetLabel(msg.replace("\n", "  |  "))
        self.test_btn.Enable(True)
        try:
            self.dialog.Layout()
        except Exception:
            pass

    def show_modal(self):
        return self.dialog.ShowModal()


def open_settings_dialog(parent=None) -> int:
    """打开设置对话框并返回模态结果。"""
    dlg = SettingsDialog(parent)
    return dlg.show_modal()
