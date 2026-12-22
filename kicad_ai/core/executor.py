"""Python 代码执行引擎（在 KiCad 的 Python 环境中运行）。

安全层：
  1. 静态检查 —— 拦截危险的 shell / 网络 / 删除模式；
  2. 执行前备份 —— 将当前 .kicad_pcb 复制到备份目录；
  3. 超时保护 —— POSIX 主线程使用 SIGALRM；
  4. 自动保存与刷新 —— 成功后保存板子并刷新画面。
"""

from __future__ import annotations

import io
import logging
import os
import re
import shutil
import signal
import sys
import threading
import time
import traceback
from dataclasses import dataclass

from ..config import get_config
from ..paths import get_backups_dir

logger = logging.getLogger(__name__)

_DANGEROUS_PATTERNS = [
    (r"\bos\.system\s*\(", "不允许调用 os.system()"),
    (r"\bos\.popen\s*\(", "不允许调用 os.popen()"),
    (r"\bsubprocess\b", "不允许使用 subprocess 模块"),
    (r"\bshutil\.rmtree\b", "不允许调用 shutil.rmtree()"),
    (r"\bos\.remove\s*\(", "不允许调用 os.remove()"),
    (r"\bos\.unlink\s*\(", "不允许调用 os.unlink()"),
    (r"\bshutil\.move\s*\(", "不允许调用 shutil.move()"),
    (r"\b__import__\s*\(\s*['\"]os['\"]\s*\)", "不允许动态导入 os"),
    (r"\b(requests|urllib|socket|http\.client)\b", "代码中不允许使用网络模块"),
]


@dataclass
class ExecutionResult:
    success: bool
    stdout: str = ""
    stderr: str = ""
    code: str = ""
    backup_path: str = ""


# ── 代码提取 ────────────────────────────────────────────────────

_FENCE_RE = re.compile(r"```(?:python|py)?\s*\n(.*?)```", re.DOTALL | re.IGNORECASE)


def extract_code_blocks(text: str) -> list[str]:
    """提取文本中的 ```python 代码块（也接受无语言标记的 ```）。"""
    return [m.group(1).strip() for m in _FENCE_RE.finditer(text or "") if m.group(1).strip()]


def extract_truncated_block(text: str) -> str | None:
    """提取被截断、没有闭合围栏的代码块。"""
    if not text:
        return None
    idx = text.find("```python")
    if idx < 0:
        idx = text.find("```")
    if idx < 0:
        return None
    rest = text[idx + 3 :]
    if "```" in rest:
        return None
    lines = rest.splitlines()
    if lines and lines[0].strip().lower() in ("python", "py"):
        lines = lines[1:]
    code = "\n".join(lines).strip()
    return code or None


# ── 静态检查 ────────────────────────────────────────────────────

def validate_code(code: str) -> list[str]:
    """静态检查代码中的危险模式，返回警告列表（空列表表示通过）。"""
    warnings = []
    for pattern, message in _DANGEROUS_PATTERNS:
        if re.search(pattern, code):
            warnings.append(message)
    return warnings


# ── 备份 ────────────────────────────────────────────────────────

def backup_board(board=None) -> str:
    """执行前备份当前板子文件，返回备份路径（无文件可备份时返回空串）。"""
    if board is None:
        return ""
    try:
        path = board.GetFileName()
    except Exception:
        return ""
    if not path or not os.path.isfile(path):
        return ""
    try:
        backup_dir = get_backups_dir()
        os.makedirs(backup_dir, exist_ok=True)
        stem = os.path.splitext(os.path.basename(path))[0]
        stamp = time.strftime("%Y%m%d_%H%M%S")
        target = os.path.join(backup_dir, f"{stem}_{stamp}.kicad_pcb")
        shutil.copy2(path, target)
        cfg = get_config()
        if cfg.max_backups > 0:
            from ..config import prune_oldest_files

            prune_oldest_files(backup_dir, cfg.max_backups, suffix=".kicad_pcb")
        return target
    except OSError as exc:
        logger.warning("备份板子失败: %s", exc)
        return ""


# ── 执行 ────────────────────────────────────────────────────────

def _build_namespace(board=None) -> dict:
    """构建执行命名空间，提供 pcbnew 与常用辅助函数。"""
    import builtins

    ns: dict = {"__name__": "__kicad_ai__", "__builtins__": builtins}
    try:
        import pcbnew

        ns["pcbnew"] = pcbnew
        if board is None:
            try:
                board = pcbnew.GetBoard()
            except Exception:
                board = None
        ns["board"] = board

        def mm(value):
            return int(round(float(value) * 1_000_000))

        def to_mm(value):
            return value / 1_000_000.0

        ns["mm"] = mm
        ns["to_mm"] = to_mm
        ns["VECTOR2I"] = pcbnew.VECTOR2I
        ns["Refresh"] = getattr(pcbnew, "Refresh", lambda: None)
        ns["SaveBoard"] = getattr(pcbnew, "SaveBoard", None)
    except ImportError:
        ns["board"] = board

    import math

    ns["math"] = math
    return ns


def _refresh_gui() -> None:
    try:
        import pcbnew

        if hasattr(pcbnew, "Refresh"):
            pcbnew.Refresh()
    except Exception:
        pass


def _autosave_board(board) -> None:
    """若配置允许且板子有文件路径，则保存到磁盘。"""
    if board is None:
        return
    try:
        cfg = get_config()
        if not cfg.auto_save_board:
            return
        path = board.GetFileName()
        if not path:
            return
        import pcbnew

        pcbnew.SaveBoard(path, board)
    except Exception as exc:
        logger.debug("自动保存板子失败: %s", exc)


def execute_code(
    code: str,
    board=None,
    timeout: int | None = None,
    dangerous: bool = False,
    static_check: bool = True,
) -> ExecutionResult:
    """在 KiCad Python 环境中执行代码，返回捕获的输出与结果。"""
    cfg = get_config()
    if timeout is None:
        timeout = cfg.execution_timeout
    skip_safety = dangerous or cfg.dangerous_skip_safety

    if not skip_safety and static_check:
        warnings = validate_code(code)
        if warnings:
            return ExecutionResult(
                success=False,
                stderr="执行前静态检查未通过：\n" + "\n".join(warnings),
                code=code,
            )

    namespace = _build_namespace(board)
    target_board = namespace.get("board")
    backup_path = backup_board(target_board)

    old_stdout, old_stderr = sys.stdout, sys.stderr
    captured_out, captured_err = io.StringIO(), io.StringIO()
    sys.stdout, sys.stderr = captured_out, captured_err
    success = True

    old_handler = None
    use_alarm = (
        not skip_safety
        and hasattr(signal, "SIGALRM")
        and threading.current_thread() is threading.main_thread()
    )
    try:
        if use_alarm:
            def _on_timeout(signum, frame):
                raise TimeoutError(f"代码执行超时（{timeout} 秒）")

            old_handler = signal.signal(signal.SIGALRM, _on_timeout)
            signal.alarm(max(1, int(timeout)))
        exec(compile(code, "<kicad-ai>", "exec"), namespace)
    except Exception:
        success = False
        traceback.print_exc(file=captured_err)
    finally:
        if use_alarm:
            try:
                signal.alarm(0)
                if old_handler is not None:
                    signal.signal(signal.SIGALRM, old_handler)
            except (OSError, ValueError):
                pass
        sys.stdout, sys.stderr = old_stdout, old_stderr

    if success:
        _autosave_board(namespace.get("board"))
        _refresh_gui()

    return ExecutionResult(
        success=success,
        stdout=captured_out.getvalue(),
        stderr=captured_err.getvalue(),
        code=code,
        backup_path=backup_path,
    )


def validate_code_only(code: str) -> ExecutionResult:
    """只做静态检查（Plan 模式的“检查”按钮）。"""
    warnings = validate_code(code)
    if warnings:
        return ExecutionResult(
            success=False,
            stderr="静态检查未通过：\n" + "\n".join(warnings),
            code=code,
        )
    try:
        compile(code, "<kicad-ai>", "exec")
    except SyntaxError as exc:
        return ExecutionResult(success=False, stderr=f"语法错误: {exc}", code=code)
    return ExecutionResult(success=True, code=code)
