"""KiCad AI 聊天面板（wxPython）。

功能：
- 可停靠到 KiCad 主窗口（尝试 AUI），否则以浮动工具窗口显示；
- 流式对话、Plan/Act 模式、工具调用过程展示；
- 截图（当前画布）、附加图片/文本文件、自动截图模式；
- Plan 模式代码审查（执行 / 检查 / 复制），Act 模式自动执行与失败重试；
- 会话新建/加载/自动保存、上下文压缩。
"""

from __future__ import annotations

import logging
import os
import threading

from ..config import (
    compaction_threshold,
    get_config,
    save_current_config,
)
from ..core.context import get_document_context
from ..core.conversation import Conversation
from ..core.executor import (
    execute_code,
    extract_code_blocks,
    extract_truncated_block,
    validate_code_only,
)
from ..core.system_prompt import build_system_prompt
from ..extensions.agents_md import load_agents_md
from ..extensions.skills import SkillsRegistry
from ..tools.setup import create_default_registry
from ..utils.screenshot import (
    RESOLUTION_PRESETS,
    capture_frame_png,
    make_image_content_block,
    resize_image_bytes,
)
from ..utils.wx_utils import find_kicad_frame, run_on_ui_thread
from .worker import ChatWorker, compact_conversation

logger = logging.getLogger(__name__)

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}
TEXT_EXTS = {
    ".txt", ".md", ".csv", ".json", ".py", ".log", ".net", ".kicad_pro",
    ".kicad_pcb", ".kicad_sch", ".kicad_sym", ".kicad_mod", ".dru", ".lib",
}


def _wx():
    import wx

    return wx


class ChatPanel:
    """聊天面板控制器（包装实际的 wx 窗口）。"""

    def __init__(self, parent, frame=None):
        wx = _wx()
        self.panel = wx.Panel(parent)
        self.frame = frame or find_kicad_frame()
        self.conversation = Conversation()
        self.worker: ChatWorker | None = None
        self.registry = None
        self.pending_images: list[dict] = []
        self.pending_documents: list[dict] = []
        self._pending_viewport_image: dict | None = None
        self._streaming = False
        self._used_tools = False
        self._retry_count = 0
        self._rich = False
        self._colors = self._compute_colors()
        self._build_ui()
        self._render_welcome()
        self._update_status()

    # ── 主题颜色 ────────────────────────────────────────────────

    def _compute_colors(self) -> dict:
        wx = _wx()
        dark = False
        try:
            bg = wx.SystemSettings.GetColour(wx.SYS_COLOUR_WINDOW)
            dark = (bg.Red() + bg.Green() + bg.Blue()) / 3 < 128
        except Exception:
            pass
        if dark:
            return {
                "user": "#64b5f6",
                "ai": "#81c784",
                "tool": "#ffb74d",
                "system": "#bdbdbd",
                "error": "#ef5350",
                "thinking": "#9e9e9e",
            }
        return {
            "user": "#1565c0",
            "ai": "#2e7d32",
            "tool": "#e65100",
            "system": "#757575",
            "error": "#c62828",
            "thinking": "#9e9e9e",
        }

    # ── 界面构建 ────────────────────────────────────────────────

    def _build_ui(self):
        wx = _wx()
        panel = self.panel
        root = wx.BoxSizer(wx.VERTICAL)

        # 顶部工具栏
        top = wx.BoxSizer(wx.HORIZONTAL)
        top.Add(wx.StaticText(panel, label="模式:"), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 4)
        self.mode_combo = wx.ComboBox(
            panel, style=wx.CB_READONLY, choices=["Plan（审查代码）", "Act（执行/工具）"]
        )
        self.mode_combo.SetSelection(1 if get_config().mode == "act" else 0)
        top.Add(self.mode_combo, 0, wx.RIGHT, 8)
        self.profile_label = wx.StaticText(panel, label="")
        top.Add(self.profile_label, 1, wx.ALIGN_CENTER_VERTICAL)
        for label, handler, tip in (
            ("新建", self._on_new_chat, "新建会话"),
            ("加载", self._on_load_chat, "加载历史会话"),
            ("设置", self._on_open_settings, "打开 AI 设置"),
        ):
            btn = wx.Button(panel, label=label, style=wx.BU_EXACTFIT)
            btn.SetToolTip(tip)
            btn.Bind(wx.EVT_BUTTON, handler)
            top.Add(btn, 0, wx.LEFT, 4)
        root.Add(top, 0, wx.EXPAND | wx.ALL, 6)

        # 消息记录区
        self.transcript = self._make_transcript(panel)
        root.Add(self.transcript, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 6)

        # 附件与截图工具条
        tools_row = wx.BoxSizer(wx.HORIZONTAL)
        self.capture_btn = wx.Button(panel, label="截图", style=wx.BU_EXACTFIT)
        self.capture_btn.SetToolTip("截取当前 KiCad 画面并附加到下一条消息")
        self.capture_btn.Bind(wx.EVT_BUTTON, lambda e: self._capture_now(announce=True))
        tools_row.Add(self.capture_btn, 0, wx.RIGHT, 4)
        self.attach_btn = wx.Button(panel, label="附件", style=wx.BU_EXACTFIT)
        self.attach_btn.SetToolTip("附加图片或文本文件")
        self.attach_btn.Bind(wx.EVT_BUTTON, self._on_attach_file)
        tools_row.Add(self.attach_btn, 0, wx.RIGHT, 4)
        self.capture_mode_btn = wx.Button(panel, label="", style=wx.BU_EXACTFIT)
        self.capture_mode_btn.SetToolTip("切换自动截图模式：off / every_message / after_changes")
        self.capture_mode_btn.Bind(wx.EVT_BUTTON, self._on_cycle_capture_mode)
        tools_row.Add(self.capture_mode_btn, 0, wx.RIGHT, 8)
        self.attach_label = wx.StaticText(panel, label="")
        tools_row.Add(self.attach_label, 1, wx.ALIGN_CENTER_VERTICAL)
        self.clear_attach_btn = wx.Button(panel, label="清除附件", style=wx.BU_EXACTFIT)
        self.clear_attach_btn.Bind(wx.EVT_BUTTON, lambda e: self._clear_attachments())
        tools_row.Add(self.clear_attach_btn, 0)
        root.Add(tools_row, 0, wx.EXPAND | wx.ALL, 6)

        # 输入框
        self.input = wx.TextCtrl(
            panel,
            style=wx.TE_MULTILINE | wx.TE_PROCESS_ENTER | wx.TE_PROCESS_TAB,
            size=(-1, 96),
        )
        self.input.SetToolTip("输入问题或指令；Ctrl+Enter 发送，Enter 换行")
        self.input.Bind(wx.EVT_KEY_DOWN, self._on_input_key)
        root.Add(self.input, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 6)

        # 底部按钮
        bottom = wx.BoxSizer(wx.HORIZONTAL)
        self.status_label = wx.StaticText(panel, label="")
        bottom.Add(self.status_label, 1, wx.ALIGN_CENTER_VERTICAL)
        self.send_btn = wx.Button(panel, label="发送 (Ctrl+Enter)")
        self.send_btn.Bind(wx.EVT_BUTTON, self._on_send)
        bottom.Add(self.send_btn, 0, wx.RIGHT, 4)
        self.stop_btn = wx.Button(panel, label="停止")
        self.stop_btn.Disable()
        self.stop_btn.Bind(wx.EVT_BUTTON, self._on_stop)
        bottom.Add(self.stop_btn, 0)
        root.Add(bottom, 0, wx.EXPAND | wx.ALL, 6)

        panel.SetSizer(root)

        # 事件
        self.mode_combo.Bind(wx.EVT_COMBOBOX, self._on_mode_changed)

    def _make_transcript(self, parent):
        wx = _wx()
        try:
            import wx.richtext as rt

            ctrl = rt.RichTextCtrl(
                parent,
                style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_NO_VSCROLL | wx.BORDER_SUNKEN,
            )
            ctrl.SetEditable(False)
            self._rich = True
            return ctrl
        except Exception:
            self._rich = False
            style = wx.TE_MULTILINE | wx.TE_READONLY | getattr(wx, "TE_RICH2", 0)
            return wx.TextCtrl(parent, style=style)

    # ── 文本输出辅助 ────────────────────────────────────────────

    def _tx(self, text: str, color: str | None = None, bold: bool = False):
        if not text:
            return
        wx = _wx()
        try:
            if self._rich:
                if color:
                    self.transcript.BeginTextColour(wx.Colour(color))
                if bold:
                    self.transcript.BeginBold()
                self.transcript.WriteText(text)
                if bold:
                    self.transcript.EndBold()
                if color:
                    self.transcript.EndTextColour()
                self.transcript.ShowPosition(self.transcript.GetLastPosition())
            else:
                if color:
                    self.transcript.SetDefaultStyle(wx.TextAttr(wx.Colour(color)))
                self.transcript.AppendText(text)
                self.transcript.ShowPosition(self.transcript.GetLastPosition())
        except Exception:
            try:
                self.transcript.AppendText(text)
            except Exception:
                pass

    def _txln(self, text: str, color: str | None = None, bold: bool = False):
        self._tx(text + "\n", color, bold)

    def _clear_transcript(self):
        try:
            if self._rich:
                self.transcript.Clear()
            else:
                self.transcript.SetValue("")
        except Exception:
            pass

    def _render_welcome(self):
        cfg = get_config()
        profile = cfg.provider
        self._txln("KiCad AI 已就绪", self._colors["ai"], bold=True)
        self._txln(f"当前模型: {profile.name} / {profile.model} @ {profile.base_url}", self._colors["system"])
        self._txln(
            "使用提示：Ctrl+Enter 发送；点击“截图”把当前画面发给模型；"
            "Act 模式可调用 KiCad 工具直接操作 PCB/原理图；输入 /技能名 可加载工作流。",
            self._colors["system"],
        )
        self._txln("")

    # ── 状态与附件 ──────────────────────────────────────────────

    def _update_status(self):
        cfg = get_config()
        profile = cfg.provider
        self.profile_label.SetLabel(f"{profile.name} / {profile.model}")
        tokens = self.conversation.estimated_tokens()
        base = f"{profile.name}/{profile.model} | ~{tokens} tokens | {len(self.conversation.messages)} 条消息"
        if self.worker and self.worker.is_alive():
            base = "正在生成..." + " | " + base
        self.status_label.SetLabel(base)
        self.capture_mode_btn.SetLabel(f"自动截图: {cfg.viewport_capture}")
        try:
            self.panel.Layout()
        except Exception:
            pass

    def _update_attachment_label(self):
        parts = []
        if self.pending_images:
            parts.append(f"截图/图片 x{len(self.pending_images)}")
        if self.pending_documents:
            parts.append("文件: " + ", ".join(d["filename"] for d in self.pending_documents))
        if self._pending_viewport_image:
            parts.append("自动截图 x1")
        self.attach_label.SetLabel("已附加: " + "；".join(parts) if parts else "")

    def _clear_attachments(self):
        self.pending_images.clear()
        self.pending_documents.clear()
        self._pending_viewport_image = None
        self._update_attachment_label()

    def _capture_now(self, announce: bool = False) -> dict | None:
        cfg = get_config()
        w, h = RESOLUTION_PRESETS.get(cfg.viewport_resolution, (1024, 768))
        try:
            captured = capture_frame_png(w, h)
        except Exception as exc:
            captured = None
            if announce:
                self._txln(f"截图失败: {exc}", self._colors["error"])
        if not captured:
            if announce:
                self._txln("截图失败：未能捕获 KiCad 窗口。", self._colors["error"])
            return None
        png_bytes, actual_w, actual_h = captured
        block = make_image_content_block(png_bytes)
        self.pending_images.append(block)
        self._update_attachment_label()
        if announce:
            self._txln(f"已截取当前画面 ({actual_w}x{actual_h})，将随下一条消息发送。", self._colors["system"])
        return block

    def _on_attach_file(self, event):
        wx = _wx()
        style = wx.FD_OPEN | wx.FD_FILE_MUST_EXIST | wx.FD_MULTIPLE
        dlg = wx.FileDialog(self.panel, "选择要附加的文件", wildcard="所有文件 (*.*)|*.*", style=style)
        if dlg.ShowModal() != wx.ID_OK:
            dlg.Destroy()
            return
        paths = dlg.GetPaths()
        dlg.Destroy()
        for path in paths:
            self._attach_path(path)

    def _attach_path(self, path: str):
        ext = os.path.splitext(path)[1].lower()
        if ext in IMAGE_EXTS:
            try:
                with open(path, "rb") as f:
                    data = f.read()
                data = resize_image_bytes(data, 1600, 1200)
                import base64

                self.pending_images.append(
                    {
                        "type": "image",
                        "source": "base64",
                        "media_type": "image/png",
                        "data": base64.b64encode(data).decode("ascii"),
                    }
                )
            except OSError as exc:
                self._txln(f"读取图片失败: {exc}", self._colors["error"])
        elif ext in TEXT_EXTS or ext == "":
            try:
                if os.path.getsize(path) > 1_000_000:
                    self._txln(f"文件过大（>1MB），已跳过: {path}", self._colors["system"])
                    return
                with open(path, "r", encoding="utf-8", errors="replace") as f:
                    text = f.read()
                self.pending_documents.append({"filename": os.path.basename(path), "text": text})
            except OSError as exc:
                self._txln(f"读取文件失败: {exc}", self._colors["error"])
        else:
            self._txln(f"不支持的文件类型: {ext}（支持图片与文本文件）", self._colors["error"])
        self._update_attachment_label()

    # ── 发送流程 ────────────────────────────────────────────────

    def _on_input_key(self, event):
        wx = _wx()
        key = event.GetKeyCode()
        if key in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and event.ControlDown():
            self._on_send(None)
            return
        event.Skip()

    def _on_mode_changed(self, event):
        cfg = get_config()
        cfg.mode = "act" if self.mode_combo.GetSelection() == 1 else "plan"
        save_current_config()
        self._update_status()

    def _on_cycle_capture_mode(self, event):
        modes = ["off", "every_message", "after_changes"]
        cfg = get_config()
        try:
            idx = modes.index(cfg.viewport_capture)
        except ValueError:
            idx = 0
        cfg.viewport_capture = modes[(idx + 1) % len(modes)]
        save_current_config()
        self._update_status()
        self._txln(f"自动截图模式: {cfg.viewport_capture}", self._colors["system"])

    def _on_stop(self, event):
        if self.worker and self.worker.is_alive():
            self.worker.cancel()
            self._txln("正在停止...", self._colors["system"])

    def _on_send(self, event):
        if self.worker and self.worker.is_alive():
            self.worker.cancel()
            self._txln("正在停止...", self._colors["system"])
            return

        text = self.input.GetValue().strip()
        if not text and not self.pending_images:
            return
        self.input.SetValue("")
        self._retry_count = 0

        # 技能命令
        if text.startswith("/"):
            registry = SkillsRegistry()
            match = registry.match_command(text)
            if match:
                skill, args = match
                self._txln(f"你: {text}", self._colors["user"], bold=True)
                handler_path = os.path.join(skill.path, "handler.py") if skill.path else ""
                if handler_path and os.path.isfile(handler_path):
                    result = registry.execute_skill(skill.name, args)
                    if result.get("success"):
                        self._txln(f"AI: {result.get('output', '')}", self._colors["ai"])
                        self.conversation.add_user_message(text)
                        self.conversation.add_assistant_message(result.get("output", ""))
                        self.conversation.save()
                    else:
                        self._txln(f"错误: {result.get('error')}", self._colors["error"])
                    self._update_status()
                    return
                prompt = (
                    f"请按照技能 `{skill.name}` 的指令完成任务。\n\n{skill.content}"
                    + (f"\n\n用户参数/要求: {args}" if args else "")
                )
                self._dispatch_user_message(text, prompt)
                return

        self._dispatch_user_message(text, text)

    def _dispatch_user_message(self, display_text: str, conversation_text: str):
        cfg = get_config()
        # 自动截图
        if cfg.viewport_capture == "every_message":
            self._capture_now(announce=False)
        images = list(self.pending_images)
        if self._pending_viewport_image is not None:
            images.append(self._pending_viewport_image)
            self._pending_viewport_image = None
        documents = list(self.pending_documents)
        self._clear_attachments()

        self.conversation.add_user_message(
            conversation_text, images=images or None, documents=documents or None
        )
        suffix = ""
        if images:
            suffix += f"  [附图片 x{len(images)}]"
        if documents:
            suffix += f"  [附文件 x{len(documents)}]"
        self._txln(f"你: {display_text}{suffix}", self._colors["user"], bold=True)
        self._update_status()

        if self.conversation.needs_compaction(compaction_threshold(cfg)):
            self._txln("上下文较长，正在压缩历史对话...", self._colors["system"])
            self._start_compaction()
            return
        self._continue_send()

    def _start_compaction(self):
        conv = self.conversation

        def _run():
            try:
                compact_conversation(conv)
                wx = _wx()
                wx.CallAfter(self._on_compaction_done, None)
            except Exception as exc:
                wx = _wx()
                wx.CallAfter(self._on_compaction_done, str(exc))

        threading.Thread(target=_run, daemon=True).start()

    def _on_compaction_done(self, error):
        if error:
            self._txln(f"压缩失败（继续发送）: {error}", self._colors["system"])
        else:
            self._txln("历史对话已压缩。", self._colors["system"])
        self._continue_send()

    def _continue_send(self):
        cfg = get_config()
        mode = "act" if self.mode_combo.GetSelection() == 1 else "plan"
        use_tools = bool(cfg.enable_tools and mode == "act" and cfg.supports_tools)
        self.registry = create_default_registry() if use_tools else None
        self._used_tools = self.registry is not None

        # 在 UI 线程收集文档上下文与项目指令
        doc_ctx = get_document_context()
        board_path = None
        footprint_count = 0
        try:
            from ..tools.units import get_board

            board = get_board()
            if board is not None:
                board_path = board.GetFileName() or None
                footprint_count = len(list(board.GetFootprints()))
        except Exception:
            pass
        variables = {
            "document_name": os.path.basename(board_path) if board_path else "",
            "board_path": board_path or "",
            "footprint_count": footprint_count,
        }
        try:
            agents_md = load_agents_md(board_path, variables=variables, merge=cfg.merge_agents_md)
        except Exception:
            agents_md = ""
        system_prompt = build_system_prompt(
            mode=mode,
            agents_md=agents_md,
            tools_enabled=use_tools,
            override=cfg.system_prompt_override,
            document_context=doc_ctx,
        )

        profile = cfg.provider
        strip_images = profile.vision_detected is False and profile.vision_override is not True

        worker = ChatWorker(
            self.conversation,
            system_prompt,
            registry=self.registry,
            strip_images=strip_images,
            on_token=lambda chunk: self._ui(self._on_token, chunk),
            on_thinking=lambda chunk: self._ui(self._on_thinking, chunk),
            on_tool_start=lambda name, cid: self._ui(self._on_tool_start, name, cid),
            on_tool_end=lambda name, cid, ok, text, elapsed: self._ui(
                self._on_tool_end, name, cid, ok, text, elapsed
            ),
            on_finished=lambda text, rounds, truncated: self._ui(
                self._on_finished, text, rounds, truncated
            ),
            on_error=lambda msg: self._ui(self._on_error, msg),
            execute_tool=self._execute_tool,
        )
        self.worker = worker
        self._streaming = False
        self._set_loading(True)
        worker.start()

    def _ui(self, fn, *args):
        """从工作线程安全地调度到 UI 线程。"""
        wx = _wx()
        wx.CallAfter(fn, *args)

    def _execute_tool(self, name: str, arguments: dict) -> dict:
        """在工作线程中调用，通过 run_on_ui_thread 在 UI 线程执行工具。"""
        registry = self.registry
        if registry is None:
            return {"success": False, "output": "", "error": "工具未启用", "images": []}

        def _run():
            result = registry.execute(name, arguments)
            return {
                "success": result.success,
                "output": result.output,
                "error": result.error,
                "images": result.images,
            }

        try:
            return run_on_ui_thread(_run, timeout=300.0)
        except Exception as exc:
            return {"success": False, "output": "", "error": str(exc), "images": []}

    # ── 工作线程回调（UI 线程） ─────────────────────────────────

    def _on_token(self, chunk: str):
        if not self._streaming:
            self._tx("\nAI: ", self._colors["ai"], bold=True)
            self._streaming = True
        self._tx(chunk, self._colors["ai"])

    def _on_thinking(self, chunk: str):
        if not getattr(self, "_thinking_started", False):
            self._tx("\n[思考] ", self._colors["thinking"])
            self._thinking_started = True
        self._tx(chunk, self._colors["thinking"])

    def _on_tool_start(self, name: str, call_id: str):
        self._txln(f"\n[调用工具] {name}", self._colors["tool"], bold=True)

    def _on_tool_end(self, name: str, call_id: str, success: bool, text: str, elapsed: float):
        preview = text if len(text) <= 1500 else text[:1500] + "..."
        status = "成功" if success else "失败"
        self._txln(f"  -> {status} ({elapsed:.1f}s): {preview}", self._colors["tool"])
        if not success:
            self._txln("", self._colors["tool"])

    def _on_finished(self, full_response: str, tool_rounds: list, truncated: bool):
        self._thinking_started = False
        # 合并本轮消息到主会话
        if tool_rounds:
            for rnd in tool_rounds:
                self.conversation.add_assistant_message(
                    rnd.get("assistant_text", ""),
                    tool_calls=rnd.get("tool_calls") or None,
                    reasoning_content=rnd.get("reasoning") or None,
                )
                for res in rnd.get("results", []):
                    self.conversation.add_tool_result(res["tool_call_id"], res["content"])
                for img in rnd.get("images", []):
                    self.conversation.add_system_message(img["text"], images=img["images"])
        else:
            self.conversation.add_assistant_message(full_response)

        if truncated:
            self._txln("\n[警告] 回复因达到最大输出 token 被截断。", self._colors["error"])
        self._txln("")
        self.conversation.save()
        self._set_loading(False)
        self._streaming = False
        self.worker = None
        self._update_status()

        mode = "act" if self.mode_combo.GetSelection() == 1 else "plan"
        blocks = extract_code_blocks(full_response)
        if not blocks:
            truncated_code = extract_truncated_block(full_response)
            if truncated_code:
                blocks = [truncated_code]
        if not blocks:
            return
        had_tool_calls = any(r.get("tool_calls") for r in (tool_rounds or []))
        if mode == "act" and not had_tool_calls:
            self._execute_generated_code(blocks[0])
        elif mode == "plan":
            self._review_generated_code(blocks[0])

    def _on_error(self, error_msg: str):
        self._thinking_started = False
        self._txln(f"\n错误: {error_msg}", self._colors["error"])
        self.conversation.add_system_message(f"上一次请求失败: {error_msg}")
        self.conversation.save()
        self._set_loading(False)
        self._streaming = False
        self.worker = None
        self._update_status()

    # ── 代码执行与审查 ──────────────────────────────────────────

    def _review_generated_code(self, code: str):
        wx = _wx()
        dlg = wx.Dialog(self.panel, title="AI 生成的代码 — 审查后执行", style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        dlg.SetSize((760, 520))
        sizer = wx.BoxSizer(wx.VERTICAL)
        text = wx.TextCtrl(dlg, value=code, style=wx.TE_MULTILINE | wx.TE_READONLY)
        try:
            text.SetFont(wx.Font(10, wx.FONTFAMILY_TELETYPE, wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_NORMAL))
        except Exception:
            pass
        sizer.Add(text, 1, wx.EXPAND | wx.ALL, 8)
        row = wx.BoxSizer(wx.HORIZONTAL)
        check_btn = wx.Button(dlg, label="检查")
        copy_btn = wx.Button(dlg, label="复制")
        exec_btn = wx.Button(dlg, label="执行")
        cancel_btn = wx.Button(dlg, id=wx.ID_CANCEL, label="关闭")
        row.Add(check_btn, 0, wx.RIGHT, 6)
        row.Add(copy_btn, 0, wx.RIGHT, 6)
        row.AddStretchSpacer(1)
        row.Add(exec_btn, 0, wx.RIGHT, 6)
        row.Add(cancel_btn, 0)
        sizer.Add(row, 0, wx.EXPAND | wx.ALL, 8)
        dlg.SetSizer(sizer)

        choice = {"action": None}

        def _check(e):
            res = validate_code_only(code)
            msg = "检查通过：语法与静态检查均无问题。" if res.success else (res.stderr or "检查失败")
            wx.MessageBox(msg, "代码检查", wx.OK | wx.ICON_INFORMATION, dlg)

        def _copy(e):
            if wx.TheClipboard.Open():
                wx.TheClipboard.SetData(wx.TextDataObject(code))
                wx.TheClipboard.Close()
                wx.MessageBox("已复制到剪贴板", "KiCad AI", wx.OK | wx.ICON_INFORMATION, dlg)

        def _exec(e):
            choice["action"] = "execute"
            dlg.EndModal(wx.ID_OK)

        check_btn.Bind(wx.EVT_BUTTON, _check)
        copy_btn.Bind(wx.EVT_BUTTON, _copy)
        exec_btn.Bind(wx.EVT_BUTTON, _exec)

        dlg.ShowModal()
        dlg.Destroy()
        if choice["action"] == "execute":
            self._execute_generated_code(code)

    def _execute_generated_code(self, code: str):
        cfg = get_config()
        self._txln("正在执行 AI 生成的代码...", self._colors["system"])
        result = execute_code(code)
        if result.success:
            output = (result.stdout or "").strip()
            msg = "代码执行成功。"
            if output:
                msg += f"\n输出:\n{output}"
            self._txln(msg, self._colors["ai"])
            self.conversation.add_system_message(msg)
            self.conversation.save()
            if cfg.viewport_capture == "after_changes":
                block = self._capture_now(announce=False)
                if block is not None:
                    self._pending_viewport_image = block
                    self._update_attachment_label()
                    self._txln("已自动截取修改后的画面，将随下一条消息发送。", self._colors["system"])
        else:
            err = (result.stderr or result.stdout or "未知错误").strip()
            self._txln(f"代码执行失败:\n{err}", self._colors["error"])
            if self._retry_count < cfg.max_retries:
                self._retry_count += 1
                self._txln(
                    f"正在请求 AI 修正代码（第 {self._retry_count}/{cfg.max_retries} 次）...",
                    self._colors["system"],
                )
                self.conversation.add_system_message(
                    f"代码执行失败:\n{err}\n请修正错误并重新给出完整代码。"
                )
                self._continue_send()
            else:
                self.conversation.add_system_message(f"代码执行失败:\n{err}")
                self.conversation.save()
        self._update_status()

    # ── 会话管理 ────────────────────────────────────────────────

    def _on_new_chat(self, event):
        if self.worker and self.worker.is_alive():
            self.worker.cancel()
        self.conversation = Conversation()
        self._streaming = False
        self.worker = None
        self._clear_transcript()
        self._render_welcome()
        self._update_status()

    def _on_load_chat(self, event):
        wx = _wx()
        saved = Conversation.list_saved()[:20]
        if not saved:
            wx.MessageBox("没有已保存的会话。", "KiCad AI", wx.OK | wx.ICON_INFORMATION, self.panel)
            return
        dlg = wx.SingleChoiceDialog(self.panel, "选择要加载的会话（最新在前）", "加载会话", saved)
        if dlg.ShowModal() != wx.ID_OK:
            dlg.Destroy()
            return
        selected = dlg.GetStringSelection()
        dlg.Destroy()
        try:
            self.conversation = Conversation.load(selected)
        except Exception as exc:
            wx.MessageBox(f"加载会话失败: {exc}", "KiCad AI", wx.OK | wx.ICON_ERROR, self.panel)
            return
        self._render_conversation()
        self._update_status()

    def _render_conversation(self):
        self._clear_transcript()
        colors = self._colors
        for msg in self.conversation.messages:
            role = msg.get("role")
            content = msg.get("content")
            if isinstance(content, list):
                parts = []
                image_count = 0
                for block in content:
                    if block.get("type") == "text":
                        parts.append(block.get("text", ""))
                    elif block.get("type") == "image":
                        image_count += 1
                text = "\n".join(parts)
                if image_count:
                    text += f"  [图片 x{image_count}]"
            else:
                text = content or ""
            if role == "user":
                self._txln(f"你: {text}", colors["user"], bold=True)
            elif role == "assistant":
                if text:
                    self._txln(f"AI: {text}", colors["ai"], bold=True)
                for tc in msg.get("tool_calls") or []:
                    self._txln(f"[调用工具] {tc.get('name')} {tc.get('arguments')}", colors["tool"])
            elif role == "tool_result":
                preview = text if len(text) <= 1500 else text[:1500] + "..."
                self._txln(f"[工具结果] {preview}", colors["tool"])
        self._txln("")

    def _on_open_settings(self, event):
        from .settings_dialog import open_settings_dialog

        open_settings_dialog(self.frame or self.panel)
        cfg = get_config()
        self.mode_combo.SetSelection(1 if cfg.mode == "act" else 0)
        self._update_status()

    # ── 加载状态 ────────────────────────────────────────────────

    def _set_loading(self, loading: bool):
        try:
            self.send_btn.Enable(not loading)
            self.stop_btn.Enable(loading)
            if loading:
                self.status_label.SetLabel("正在生成...")
            else:
                self._update_status()
        except Exception:
            pass


# ── 面板显示 / 停靠管理 ─────────────────────────────────────────

_chat_panel: ChatPanel | None = None
_host_frame = None
_aui_manager = None
_docked = False


def _save_geometry():
    global _host_frame
    if _chat_panel is None or _host_frame is None:
        return
    try:
        rect = _host_frame.GetRect()
        cfg = get_config()
        cfg.chat_panel_geometry = [rect.x, rect.y, rect.width, rect.height]
        save_current_config()
    except Exception:
        pass


def _on_floating_close(event):
    global _chat_panel, _host_frame, _docked
    if _chat_panel is not None and _chat_panel.worker and _chat_panel.worker.is_alive():
        _chat_panel.worker.cancel()
    _save_geometry()
    frame = _host_frame
    _chat_panel = None
    _host_frame = None
    _docked = False
    event.Skip()


def show_chat_panel(frame=None) -> ChatPanel | None:
    """显示（或重新显示）KiCad AI 聊天面板。"""
    global _chat_panel, _host_frame, _aui_manager, _docked
    wx = _wx()

    if _chat_panel is not None:
        try:
            if _docked and _aui_manager is not None:
                _aui_manager.ShowPane(_chat_panel.panel, True)
                _aui_manager.Update()
            if _host_frame is not None:
                _host_frame.Show()
                _host_frame.Raise()
            _chat_panel.panel.Refresh()
            return _chat_panel
        except Exception:
            _chat_panel = None
            _host_frame = None
            _docked = False

    if frame is None:
        frame = find_kicad_frame()
    if frame is None:
        wx.MessageBox("找不到 KiCad 主窗口，无法打开 KiCad AI 面板。", "KiCad AI", wx.OK | wx.ICON_ERROR)
        return None

    cfg = get_config()

    # 1) 尝试停靠到 KiCad 的 AUI 管理器
    mgr = None
    try:
        getter = getattr(frame, "GetAuiManager", None)
        if callable(getter):
            mgr = getter()
    except Exception:
        mgr = None
    if mgr is None:
        try:
            import wx.aui

            if hasattr(wx.aui.AuiManager, "GetManager"):
                mgr = wx.aui.AuiManager.GetManager(frame)
        except Exception:
            mgr = None

    if mgr is not None:
        try:
            import wx.aui

            panel = ChatPanel(frame, frame=frame)
            pane = (
                wx.aui.AuiPaneInfo()
                .Name("KiCadAIChat")
                .Caption("KiCad AI")
                .Right()
                .Layer(1)
                .MinSize((380, 420))
                .BestSize((440, 760))
                .CloseButton(True)
                .MaximizeButton(False)
                .Floatable(True)
            )
            mgr.AddPane(panel.panel, pane)
            mgr.Update()
            _chat_panel = panel
            _host_frame = frame
            _aui_manager = mgr
            _docked = True
            return panel
        except Exception as exc:
            logger.debug("AUI 停靠失败，回退为浮动窗口: %s", exc)

    # 2) 回退：浮动工具窗口
    style = wx.DEFAULT_FRAME_STYLE | wx.FRAME_TOOL_WINDOW
    if hasattr(wx, "FRAME_FLOAT_ON_PARENT"):
        style |= wx.FRAME_FLOAT_ON_PARENT
    win = wx.Frame(frame, title="KiCad AI", style=style)
    panel = ChatPanel(win, frame=frame)
    sizer = wx.BoxSizer(wx.VERTICAL)
    sizer.Add(panel.panel, 1, wx.EXPAND)
    win.SetSizer(sizer)
    win.SetMinSize((420, 520))
    geom = cfg.chat_panel_geometry
    if isinstance(geom, list) and len(geom) == 4:
        try:
            win.SetGeometry(tuple(int(v) for v in geom))
        except Exception:
            win.SetSize((460, 760))
    else:
        win.SetSize((460, 760))
        try:
            rect = frame.GetScreenRect()
            x = max(0, rect.x + rect.width - 480)
            y = rect.y + 80
            win.SetPosition((x, y))
        except Exception:
            pass
    icon_path = ""
    try:
        from ..paths import get_icon_path

        icon_path = get_icon_path()
        if icon_path and icon_path.lower().endswith(".png"):
            win.SetIcon(wx.Icon(icon_path, wx.BITMAP_TYPE_PNG))
    except Exception:
        pass
    win.Bind(wx.EVT_CLOSE, _on_floating_close)
    win.Show()
    _chat_panel = panel
    _host_frame = win
    _docked = False
    return panel


def close_chat_panel():
    """关闭聊天面板（供插件卸载/调试使用）。"""
    global _chat_panel, _host_frame, _aui_manager, _docked
    if _chat_panel is None:
        return
    if _chat_panel.worker and _chat_panel.worker.is_alive():
        _chat_panel.worker.cancel()
    try:
        if _docked and _aui_manager is not None:
            _aui_manager.DetachPane(_chat_panel.panel)
            _aui_manager.Update()
            _chat_panel.panel.Destroy()
        elif _host_frame is not None:
            _host_frame.Destroy()
    except Exception:
        pass
    _chat_panel = None
    _host_frame = None
    _aui_manager = None
    _docked = False


def get_chat_panel(create: bool = True) -> ChatPanel | None:
    if _chat_panel is None and create:
        return show_chat_panel()
    return _chat_panel
