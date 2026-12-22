"""代理工具循环的终止条件判断。"""

from __future__ import annotations


def should_continue_loop(max_turns: int, turn: int, cancelled: bool) -> bool:
    """是否继续下一轮工具调用；``max_turns <= 0`` 表示无限（靠停止按钮中断）。"""
    if cancelled:
        return False
    if max_turns <= 0:
        return True
    return turn < max_turns


def resolve_turn_outcome(
    truncated: bool, tool_calls: list, cancelled: bool
) -> str:
    """返回本轮结果：'stopped' / 'truncated' / 'done' / 'tools'。"""
    if cancelled:
        return "stopped"
    if truncated:
        return "truncated"
    if not tool_calls:
        return "done"
    return "tools"
