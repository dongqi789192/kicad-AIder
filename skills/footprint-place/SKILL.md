---
name: footprint-place
description: 封装放置工作流：搜索封装库、核对焊盘、放置并检查方向与位置
---

# 放置封装

1. 先用 `get_board_info` 查看当前板框尺寸与已有封装。
2. 用 `search_footprints` 搜索目标封装（关键字可用封装名、封装尺寸或器件类型，如 `0603`、`SOT-23`、`USB_C`）。
   - 若未找到，尝试更换关键字（如 `R_0603`、`SOT-23-5`），或向用户确认所需封装库。
3. 放置前用 `get_footprint_pads`（对已有同型号器件）或根据封装名确认引脚数是否正确。
4. 用 `place_footprint` 放置：
   - `footprint` 使用 `Library:Footprint` 完整名称；
   - 给出位号 `reference` 与值 `value`；
   - 坐标单位 mm，旋转角度单位为度，底层用 `layer="B.Cu"`。
5. 放置后用 `list_footprints` 核对坐标、旋转、图层，并用 `capture_viewport` 检查画面。
6. 若位置不合适，用 `move_footprint` / `rotate_footprint` 调整；放错用 `delete_footprint` 删除。
7. 汇报放置结果（位号、封装、坐标、角度、图层）与下一步建议（布线或原理图同步）。
