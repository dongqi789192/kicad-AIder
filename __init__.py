"""KiCad AI —— KiCad PCB 编辑器 ActionPlugin 入口。

安装方式（二选一）：
  1. 将整个仓库目录（或符号链接）放到 KiCad 用户脚本插件目录：
       Linux:   ~/.local/share/kicad/9.0/scripting/plugins/kicad-ai
       macOS:   ~/Library/Application Support/kicad/9.0/scripting/plugins/kicad-ai
       Windows: %APPDATA%/kicad/9.0/scripting/plugins/kicad-ai
  2. 通过 KiCad 插件和内容管理器（PCM）安装由 tools/package_plugin.py 生成的 zip。

启动后 PCB 编辑器工具栏会出现 “KiCad AI” 按钮，点击即可打开聊天面板。
"""

import os
import sys

_PLUGIN_DIR = os.path.dirname(os.path.abspath(__file__))
if _PLUGIN_DIR not in sys.path:
    sys.path.insert(0, _PLUGIN_DIR)

_registered = False


def _register_plugin():
    global _registered
    if _registered:
        return
    try:
        import pcbnew
    except ImportError:
        # 不在 KiCad 环境中（例如运行测试或独立导入），跳过注册
        return

    try:
        import wx
    except ImportError:
        return

    from kicad_ai.paths import get_icon_path

    class KiCadAIPlugin(pcbnew.ActionPlugin):
        def defaults(self):
            self.name = "KiCad AI"
            self.category = "AI"
            self.description = (
                "AI assistant inside KiCad: chat with local/cloud LLMs, "
                "send screenshots, and operate PCB/schematic with tools."
            )
            self.show_toolbar_button = True
            self.icon_file_name = get_icon_path()

        def Run(self):
            try:
                from kicad_ai.ui.chat_panel import show_chat_panel

                show_chat_panel()
            except Exception as exc:
                import traceback

                try:
                    wx.MessageBox(
                        f"打开 KiCad AI 面板失败:\n{exc}\n\n{traceback.format_exc()}",
                        "KiCad AI",
                        wx.OK | wx.ICON_ERROR,
                    )
                except Exception:
                    pass

    KiCadAIPlugin().register()
    _registered = True


_register_plugin()
