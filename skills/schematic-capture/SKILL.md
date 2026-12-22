---
name: schematic-capture
description: 原理图绘制工作流：读取现状、搜索符号、放置元件、连线、加标签、ERC 与导出网表
---

# 原理图绘制

1. 调用 `get_schematic_info` 查看现有符号、标签与层次页（若提示找不到原理图，请用户先保存工程）。
2. 设计电路前先列出所需器件清单（位号前缀、值、封装）。
3. 对每个器件：
   - 先用 `search_symbols` 搜索符号，例如 `R`、`C`、`AMS1117`、`GND`、`+3V3`；
   - 用 `add_schematic_component` 放置，`lib_id` 用 `Library:Symbol` 形式（如 `Device:R`），
     并同时填写 `value` 与 `footprint`（封装名需在封装库中存在，可用 `search_footprints` 确认）。
   - 坐标按 1.27mm（50mil）网格对齐，给后续连线留出空间。
4. 用 `add_schematic_wire` 连接引脚（坐标单位为 mm，端点对齐引脚位置）；
   电源/地优先使用 `power:GND`、`power:+3V3` 等电源符号；
   需要跨页或标识网络时用 `add_schematic_label`。
5. 用 `add_schematic_text` 添加必要的电路说明。
6. 调用 `run_erc` 检查；根据违规补充电源符号、网络标签或连接。
7. 需要时用 `export_netlist` 导出网表，并汇报完成的器件与网络。

注意：原理图文件由插件直接写入磁盘，完成后请用户在 KiCad 中重新加载原理图以查看更新。
