---
name: pcb-layout
description: PCB 布局与布线工作流：检查板子、确认封装、布局、走线、铺铜、DRC 与截图验证
---

# PCB 布局与布线

按以下步骤完成任务（每一步先用工具确认现状，再动手）：

1. **了解现状**：调用 `get_board_info`、`list_footprints`、`list_layers`、`get_board_outline`。
   - 如果板子为空，先用 `add_board_rect` 在 Edge.Cuts 上创建板框。
   - 如果没有封装，先用 `search_footprints` 确认封装名，再用 `place_footprint` 放置。
2. **布局规划**：
   - 连接器/接口靠板边；MCU 居中；去耦电容紧贴电源引脚；晶振靠近 MCU 且下方不走线。
   - 使用 `move_footprint` / `rotate_footprint` 调整，坐标单位 mm。
   - 布局完成后调用 `capture_viewport` 查看画面，检查是否有重叠、出界或丝印遮挡。
3. **布线**：
   - 先用 `list_nets` 确认网络名，用 `get_footprint_pads` 获取焊盘坐标。
   - 用 `add_track` 逐段布线，信号线宽 0.15~0.25mm，电源线加宽到 0.4~0.8mm。
   - 需要换层时用 `add_via`；两层板优先顶层走横线、底层走竖线。
   - 走线尽量短、避免锐角与环路；完成后 `capture_viewport` 检查。
4. **铺铜**：用 `add_zone` 给 GND 铺铜（顶层/底层），必要时 `fill_zones` 重新填充。
5. **验证**：调用 `run_drc`；逐条修复违规（见 `drc-fix` 技能），再次运行直到通过。
6. **总结**：汇报放置/移动的封装、添加的走线/过孔/铺铜、DRC 结果与仍需人工确认的事项。

注意：不要删除用户未要求删除的对象；所有修改会先自动备份到配置目录的 backups/。
