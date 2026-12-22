"""API 密钥来源解析（与 freecad-ai 一致的 file: / cmd: 前缀）。

- ``file:/path/to/key``  —— 每次调用时从文件读取；
- ``cmd:some command``   —— 执行命令，取 stdout 作为密钥；
- 其他值                  —— 直接作为字面密钥使用。
"""

from __future__ import annotations

import os
import subprocess


class SecretSourceError(Exception):
    """密钥来源无法读取。"""


def resolve_secret(value: str) -> str:
    """解析密钥值。"""
    if not value:
        return ""
    if value.startswith("file:"):
        path = os.path.expandvars(os.path.expanduser(value[5:].strip()))
        try:
            with open(path, "r", encoding="utf-8") as f:
                return f.read().strip()
        except OSError as exc:
            raise SecretSourceError(f"无法读取密钥文件 {path}: {exc}") from exc
    if value.startswith("cmd:"):
        command = value[4:].strip()
        try:
            proc = subprocess.run(
                command,
                shell=True,
                capture_output=True,
                text=True,
                timeout=15,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise SecretSourceError(f"执行密钥命令失败: {exc}") from exc
        if proc.returncode != 0:
            raise SecretSourceError(
                f"密钥命令返回 {proc.returncode}: {proc.stderr.strip()}"
            )
        return proc.stdout.strip()
    return value
