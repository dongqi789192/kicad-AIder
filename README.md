# KiCad AIder

> 在 KiCad 内部运行的 AI 硬件设计助手 —— 和 [freecad-ai](https://github.com/ghbalf/freecad-ai) 一样的插件体验，但面向 KiCad PCB 与原理图。

KiCad AIder 是一个运行在 KiCad PCB 编辑器内的 AI 助手插件，架构对齐 [ghbalf/freecad-ai](https://github.com/ghbalf/freecad-ai)，并结合了 KiCad MCP 项目的工具设计。它可以在 PCB 编辑器里打开聊天面板，调用**本地大模型**（Ollama / LM Studio / llama.cpp / vLLM）或云端模型，**截取当前 KiCad 画面进行视觉对话**，并通过 38 个结构化工具直接操作 PCB 与原理图。

- 纯 Python 标准库实现 LLM 客户端与协议（零第三方依赖，不需要 `pip install`）
- 在 KiCad 自带的 Python 环境中运行（`pcbnew` + `wxPython`）
- 支持流式输出、工具调用、Plan/Act 双模式、代码审查、错误自动修正重试
- 支持截图/图片/文本附件、自动截图模式、会话保存与上下文压缩
- 支持技能（`/命令`）、`AGENTS.md` 项目指令、修改前自动备份

---

## 功能总览

| 模块 | 说明 |
| --- | --- |
| 聊天面板 | 停靠在 KiCad 主窗口（AUI）或浮动工具窗口；流式显示回复与工具调用过程 |
| 本地模型 | 默认连接 `http://localhost:11434/v1`（Ollama），也内置 LM Studio、llama.cpp、vLLM 预设 |
| 云端模型 | OpenAI、Anthropic、DeepSeek、通义、Gemini、OpenRouter、Moonshot 或任意 OpenAI 兼容端点 |
| 视觉对话 | 点击「截图」捕获当前 PCB/原理图画布，作为图片随消息发送；支持 `off / every_message / after_changes` 自动截图 |
| 工具调用 | 板级检查、封装放置/移动/旋转/删除、走线/过孔、铺铜、板框、文字、DRC、导出、原理图元件/导线/标签/ERC/网表、截图、代码执行、技能加载 |
| Plan 模式 | 模型给出 Python 代码，弹出审查窗口（执行 / 检查 / 复制），不会自动改板 |
| Act 模式 | 优先使用工具；模型不支持工具或未调用工具时自动执行代码块，失败后自动把错误发回模型重试 |
| 会话管理 | 自动保存到配置目录，可加载历史会话；token 超限时自动摘要压缩 |
| 技能 | 内置 `pcb-layout`、`drc-fix`、`schematic-capture`、`footprint-place`，可用 `/技能名` 调用 |
| 项目指令 | 自动读取板子目录及父目录中的 `AGENTS.md` / `KICAD_AI.md` |
| 安全 | 代码静态检查、执行前备份 `.kicad_pcb`、POSIX 超时保护；可在设置中开启危险模式 |
| MCP | 附带 stdio MCP 服务器，可把同一套工具暴露给外部 MCP 客户端 |

---

## 目录结构

```
kicad-AIder/
├── __init__.py                 # KiCad ActionPlugin 入口（工具栏按钮 → 打开聊天面板）
├── metadata.json               # KiCad PCM 插件元数据（KiCad 8/9）
├── kicad_ai/
│   ├── paths.py                # 配置目录 / 备份 / 会话 / 技能路径
│   ├── config.py               # 连接档案、采样参数、模式、截图模式等配置
│   ├── llm/
│   │   ├── providers.py        # 供应商预设（默认本地 Ollama）
│   │   └── client.py           # OpenAI 兼容 / Anthropic 客户端（SSE 流式、工具、图片、能力探测）
│   ├── core/
│   │   ├── conversation.py     # 会话历史、API 格式转换、窗口裁剪、压缩、持久化
│   │   ├── context.py          # 当前 PCB/原理图状态摘要
│   │   ├── system_prompt.py    # Plan/Act 提示词、KiCad API 参考、技能与 AGENTS.md 注入
│   │   ├── executor.py         # 代码提取、静态检查、备份、超时执行、自动保存
│   │   └── loop_control.py     # 工具循环终止条件
│   ├── tools/
│   │   ├── registry.py         # ToolParam/ToolDefinition/ToolResult/ToolRegistry
│   │   ├── kicad_tools.py      # pcbnew 板级操作工具（封装/走线/过孔/铺铜/板框/DRC/导出/截图…）
│   │   ├── schematic_tools.py  # .kicad_sch S 表达式读写与元件/导线/标签/ERC/网表
│   │   ├── sexpr.py            # 自带 S 表达式解析/序列化（带字符偏移，支持局部替换）
│   │   ├── library.py          # fp-lib-table / sym-lib-table 解析与封装/符号搜索
│   │   ├── kicad_cli.py        # kicad-cli 封装（DRC/ERC/导出）
│   │   ├── units.py            # mm/nm 换算与 pcbnew 访问辅助
│   │   └── setup.py            # 默认工具注册表
│   ├── extensions/
│   │   ├── skills.py           # SKILL.md 技能加载与 /命令
│   │   └── agents_md.py        # AGENTS.md / KICAD_AI.md 加载（include + 变量替换）
│   ├── utils/
│   │   ├── screenshot.py       # wx 屏幕截图、缩放、PNG/base64
│   │   ├── wx_utils.py         # 查找 KiCad 窗口、UI 线程调度（wx.CallAfter）
│   │   └── secret_source.py    # API Key 的 file:/cmd:/字面值解析
│   ├── ui/
│   │   ├── worker.py           # 后台流式对话 + 工具循环线程
│   │   ├── chat_panel.py       # wx 聊天面板、截图/附件、代码审查、会话管理
│   │   └── settings_dialog.py  # wx 设置对话框（连接测试 + 能力探测）
│   └── mcp/server.py           # 轻量 MCP stdio 服务器
├── mcp_server.py               # MCP 服务器启动脚本
├── skills/                     # 内置技能
├── resources/icons/            # 插件图标（PNG + SVG）
├── tools/package_plugin.py     # 生成 PCM 插件 zip
└── tests/                      # 77 个单元测试（无需安装 KiCad）
```

---

## 安装

### 方式一：手动安装（开发/自用推荐）

将整个 `kicad-AIder` 目录（或符号链接）放入 KiCad 用户脚本插件目录：

| 平台 | 目录 |
| --- | --- |
| Linux | `~/.local/share/kicad/9.0/scripting/plugins/kicad-AIder`（8.0 同理） |
| macOS | `~/Library/Application Support/kicad/9.0/scripting/plugins/kicad-AIder` |
| Windows | `%APPDATA%\kicad\9.0\scripting\plugins\kicad-AIder` |

例如 Linux：

```bash
mkdir -p ~/.local/share/kicad/9.0/scripting/plugins
ln -s /path/to/kicad-AIder ~/.local/share/kicad/9.0/scripting/plugins/kicad-AIder
```

重启 KiCad，在 **PCB 编辑器** 的工具栏会出现 **KiCad AIder** 按钮（分类 `AI`）。点击即可打开聊天面板。

> 插件在 PCB 编辑器内启动；原理图操作通过读写 `.kicad_sch` 文件完成，保存后请在原理图编辑器中重新加载。

### 方式二：PCM 压缩包

```bash
python3 tools/package_plugin.py
# 生成 dist/kicad-aider-0.1.0-pcm.zip，包含 metadata.json + plugins/
```

然后通过 KiCad 的「插件和内容管理器」安装该 zip（或解压 `plugins/` 内容到 `~/.local/share/kicad/9.0/scripting/plugins/kicad-AIder/`）。

---

## 配置本地大模型

插件默认使用 **Ollama** 的 OpenAI 兼容端点：`http://localhost:11434/v1`，默认模型 `qwen2.5vl:7b`（支持视觉，可直接看图）。

```bash
# 安装 Ollama 后拉取一个支持视觉的本地模型（推荐）
ollama pull qwen2.5vl:7b
# 或纯文本模型（无法使用截图，但仍可使用全部工具）
ollama pull qwen2.5:7b
```

也可以使用：

- **LM Studio**：启动本地服务器（默认 `http://localhost:1234/v1`），供应商选 `lmstudio`
- **llama.cpp server**：`http://localhost:8080/v1`，供应商选 `llamacpp`
- **vLLM**：`http://localhost:8000/v1`，供应商选 `vllm`

在聊天面板点击 **设置**：
1. 选择供应商（默认 `ollama`），填写模型名与 Base URL；
2. 点击 **测试连接**：会发送一条最小请求，并自动探测模型的视觉/工具能力（Ollama 通过 `/api/show`，LM Studio 通过 `/api/v0/models`）；
3. 如自动探测不到视觉能力，可在「视觉能力」中强制指定支持/不支持；
4. 保存后即可开始对话。

配置保存在：

- Linux：`~/.config/kicad-aider/config.json`
- macOS：`~/Library/Application Support/kicad-aider/config.json`
- Windows：`%APPDATA%\kicad-aider\config.json`
- 可用环境变量 `KICAD_AI_CONFIG_DIR` 覆盖

API Key 支持 `file:/path/to/key` 与 `cmd:some-command` 两种间接来源，避免明文写入配置。

---

## 使用说明

1. **打开面板**：PCB 编辑器工具栏点击 **KiCad AIder**。
2. **选择模式**：
   - **Plan（审查代码）**：模型生成 Python 代码，弹出审查窗口，可「检查 / 复制 / 执行」。
   - **Act（执行/工具）**：模型通过工具直接操作 KiCad；若模型未调用工具而是输出代码块，则自动执行，失败时自动把错误发回模型修正（最多 `max_retries` 次）。
3. **截图对话**：点击 **截图** 捕获当前画布（优先只截 PCB/原理图画布区域），附加到下一条消息。视觉模型可直接分析布局/布线/丝印问题。
   - 「自动截图」按钮循环切换：`off` → `every_message`（每条消息附带截图）→ `after_changes`（每次代码/工具修改成功后自动截图，随下一条消息发送）。
4. **附件**：点击 **附件** 可附加图片（自动缩放）或文本文件（网表、日志、`.kicad_pcb` 等）。
5. **技能**：输入 `/pcb-layout 双层板，0402 器件` 这类斜杠命令加载内置工作流；模型也可通过 `use_skill` 工具自行加载。
6. **会话**：自动保存到配置目录 `conversations/`；点击「加载」可恢复历史会话；上下文过长时自动摘要压缩。
7. **停止**：生成过程中可点击「停止」中断流式响应与工具循环。

### 截图与视觉要求

截图通过 wx `ScreenDC` 在 KiCad 进程内捕获，无需外部工具。图片会以 `image_url`（OpenAI 兼容）或 `image`（Anthropic）内容块发送。若模型不支持视觉（探测为 `False` 且未强制开启），插件会自动去掉历史图片并提示。

---

## 工具列表（38 个）

**板级检查**：`get_board_info`、`list_footprints`、`list_nets`、`list_layers`、`list_tracks`、`get_board_outline`

**库搜索**：`search_footprints`、`search_symbols`（自动解析项目/全局 `fp-lib-table`、`sym-lib-table` 与 KiCad 标准安装目录）

**封装操作**：`place_footprint`、`move_footprint`、`rotate_footprint`、`delete_footprint`、`set_footprint_value`、`get_footprint_pads`

**布线/铺铜**：`add_track`、`add_via`、`delete_tracks_by_net`、`add_zone`、`fill_zones`

**板框/文字/保存**：`add_board_line`、`add_board_rect`、`add_board_text`、`save_board`

**验证/导出**：`run_drc`、`export_board`（gerbers / drill / svg / pdf / step / pos / dxf）

**原理图**：`get_schematic_info`、`list_schematic_symbols`、`add_schematic_component`（自动注入 `lib_symbols` 与引脚）、`add_schematic_wire`、`add_schematic_label`、`add_schematic_text`、`update_schematic_component`、`remove_schematic_component`、`run_erc`、`export_netlist`

**其他**：`execute_code`（pcbnew Python 兜底）、`capture_viewport`（截图返回给模型）、`use_skill`

所有修改类工具在成功后会自动保存板子（可在设置中关闭）并刷新画面；执行代码前会备份板子到 `<config>/backups/`。

---

## 项目指令 AGENTS.md

在板子目录（或最多 3 层父目录、或配置目录）放置 `AGENTS.md` 或 `KICAD_AI.md`，内容会自动加入系统提示词：

```markdown
# 项目规则
- 所有电源走线宽度不小于 0.5mm
- 禁止移动 J1、J2 连接器
- 位号前缀：MCU=U，电阻=R，电容=C

<!-- include: extra-rules.md -->

当前文件: {{document_name}}，封装数: {{footprint_count}}
```

支持变量：`{{document_name}}`、`{{board_path}}`、`{{footprint_count}}`。

---

## MCP 服务器（可选）

```bash
python3 mcp_server.py
```

以 stdio JSON-RPC 暴露同一套 38 个工具（`initialize`、`tools/list`、`tools/call`、`ping`）。
注意：`pcbnew` 板级工具需要在 KiCad 进程内运行；独立进程运行时，原理图工具与依赖 `kicad-cli` 的工具可用（需本机安装 KiCad 及 `kicad-cli`）。

---

## 测试

测试不需要安装 KiCad：使用假的 `pcbnew` / `wx` 模块覆盖配置、会话、LLM 客户端（本地 mock HTTP 服务器）、S 表达式、原理图编辑、板级工具、代码执行器、聊天面板流程、设置对话框、MCP 协议与插件注册。

```bash
python3 -m pytest -q
# 77 passed
```

---

## 安全与限制

- 生成的 Python 代码在 KiCad 进程内执行（拥有 `pcbnew` 全部权限）。默认会进行静态检查（拦截 shell、网络、删除等模式）、执行前备份、POSIX 超时保护；**不要对不可信模型关闭这些保护**（设置中的「危险模式」）。
- `execute_code` 与工具修改会直接写入当前板子文件（自动保存）；如需回滚，可从 `<config>/backups/` 恢复。
- 原理图编辑通过 S 表达式直接写盘；请在 KiCad 中重新加载原理图查看变更，并留意 KiCad 版本格式差异。
- 截图依赖 wx 屏幕捕获；在 Wayland 或远程桌面等环境可能受系统权限限制，此时可使用「附件」手动附加图片。
- 工具对 KiCad 7/8/9 做了 API 兼容处理，但主要在 KiCad 8/9 上设计；若遇到 API 差异可在设置中关闭工具，使用 `execute_code` 兜底。

---

## 致谢

- 架构与交互设计参考：[ghbalf/freecad-ai](https://github.com/ghbalf/freecad-ai)（连接档案、Plan/Act 模式、工具注册表、会话压缩、技能、截图、代码执行与重试等）
- 工具 API 与 KiCad 插件实践参考：[mixelpixx/KiCAD-MCP-Server](https://github.com/mixelpixx/KiCAD-MCP-Server) 等 KiCad MCP 项目
