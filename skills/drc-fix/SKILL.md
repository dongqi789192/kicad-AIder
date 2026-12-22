---
name: drc-fix
description: 运行 DRC 并按优先级修复违规（间距、未连接、丝印、板框等）
---

# DRC 检查与修复

1. 调用 `run_drc`（必要时 `refill=True` 先重新填充铺铜）。
2. 按严重程度处理违规：
   - **error / 短路 / 间距**：先用 `list_footprints`、`list_tracks`、`get_footprint_pads` 定位坐标，
     再移动封装、删除或重布走线（`delete_tracks_by_net` 后重新 `add_track`），或调整线宽/间距。
   - **unconnected（未连接）**：根据网络名与焊盘坐标补充 `add_track` / `add_via`；
     注意核对 `list_nets` 中网络名，避免连错网络。
   - **丝印/装配**：用 `move_footprint` 微调或 `add_board_text` 重新放置；
     若只是非关键警告，可向用户说明后保留。
   - **板框/Edge.Cuts**：用 `get_board_outline` 检查是否闭合，必要时 `add_board_line` 补齐。
3. 每轮修改后重新 `run_drc`，直到错误清零或只剩可接受警告。
4. 最后 `capture_viewport` 截图确认，并汇报：修复了哪些违规、剩余哪些以及原因。

不要为了消除 DRC 而随意删除器件或短接网络；不确定时先向用户说明。
