"""配置管理（与 freecad-ai 相同的“连接配置档案”设计）。

所有设置保存在 ``<config dir>/config.json``，包含若干命名连接档案（profiles）、
当前激活档案、Plan/Act 模式、采样参数、工具开关、截图模式等。
写入采用临时文件 + ``os.replace`` 原子替换，并以 0600 权限保存（可能含 API Key）。
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field, fields

from .llm.providers import (
    PROVIDERS,
    get_api_style,
    get_default_params,
    supports_tools as provider_supports_tools,
)
from .paths import ensure_dirs, get_config_file

logger = logging.getLogger(__name__)

PROVIDER_PRESETS = {
    name: {
        "base_url": p["base_url"],
        "default_model": p["default_model"],
        "default_params": p.get("default_params", {}),
    }
    for name, p in PROVIDERS.items()
}


@dataclass
class ProviderConfig:
    """一个连接档案：供应商、端点、密钥、模型与采样参数。"""

    name: str = "ollama"
    api_key: str = ""
    base_url: str = "http://localhost:11434/v1"
    model: str = "qwen2.5vl:7b"
    params: dict = field(default_factory=dict)
    # 能力探测结果 / 手动覆盖
    vision_detected: bool | None = None
    vision_override: bool | None = None
    tools_detected: bool | None = None
    thinking_detected: bool | None = None
    # 该档案独立的上下文压缩阈值（tokens），None 表示使用全局值
    context_window: int | None = None
    # 该档案独立的思考模式，None 表示使用全局值
    thinking: str | None = None

    CAPABILITY_FIELDS = (
        "vision_detected",
        "vision_override",
        "tools_detected",
        "thinking_detected",
    )

    def apply_preset(self, provider_name: str) -> None:
        """应用供应商预设，重置 base_url / model 到默认值。"""
        preset = PROVIDER_PRESETS.get(provider_name, {})
        self.name = provider_name
        self.base_url = preset.get("base_url", self.base_url)
        self.model = preset.get("default_model", self.model)


def _profile_from_dict(raw) -> ProviderConfig:
    if not isinstance(raw, dict):
        return ProviderConfig()
    known = {f.name for f in fields(ProviderConfig)}
    kept = {k: v for k, v in raw.items() if k in known}
    return ProviderConfig(**kept)


def profile_supports_vision(profile: ProviderConfig) -> bool:
    """该档案的模型是否支持图片输入。"""
    if profile.vision_override is not None:
        return bool(profile.vision_override)
    if profile.vision_detected is not None:
        return bool(profile.vision_detected)
    return False


def profile_supports_tools(profile: ProviderConfig) -> bool:
    """该档案的模型是否支持工具调用。"""
    if profile.tools_detected is not None:
        return bool(profile.tools_detected)
    return provider_supports_tools(profile.name)


def context_window_for(cfg: "AppConfig", profile: ProviderConfig) -> int:
    return profile.context_window or cfg.context_window


def compaction_threshold(cfg: "AppConfig") -> int:
    return context_window_for(cfg, cfg.provider)


@dataclass
class AppConfig:
    profiles: dict = field(default_factory=dict)  # 标签 -> ProviderConfig
    active_profile: str = ""
    provider_keys: dict = field(default_factory=dict)  # 供应商 -> 默认 API Key
    mode: str = "plan"  # "plan" 或 "act"
    max_tokens: int = 4096
    context_window: int = 64000
    temperature: float = 0.3
    auto_execute: bool = False
    max_retries: int = 3
    max_tool_turns: int = 30  # 0 = 无限循环
    execution_timeout: int = 30
    enable_tools: bool = True
    auto_save_board: bool = True
    thinking: str = "off"  # "off", "on", "extended"
    strip_thinking_history: bool | None = None
    viewport_capture: str = "off"  # "off", "every_message", "after_changes"
    viewport_resolution: str = "medium"  # "low", "medium", "high"
    dangerous_skip_safety: bool = False
    system_prompt_override: str = ""
    merge_agents_md: bool = False
    extra_skill_dirs: list = field(default_factory=list)
    # 面板窗口位置记忆
    chat_panel_geometry: list = field(default_factory=list)  # [x, y, w, h]
    chat_panel_floating: bool = True
    settings_dialog_size: list = field(default_factory=list)
    # 保留策略（0 = 不限制）
    max_saved_conversations: int = 50
    max_backups: int = 20

    def __post_init__(self):
        self._ensure_profile()

    def _ensure_profile(self) -> None:
        if not self.profiles:
            default = ProviderConfig()
            self.profiles = {"ollama-local": default}
            self.active_profile = "ollama-local"
        if self.active_profile not in self.profiles:
            self.active_profile = next(iter(self.profiles))

    @property
    def provider(self) -> ProviderConfig:
        """当前激活的连接档案。"""
        self._ensure_profile()
        return self.profiles[self.active_profile]

    @property
    def supports_vision(self) -> bool:
        return profile_supports_vision(self.provider)

    @property
    def supports_tools(self) -> bool:
        return profile_supports_tools(self.provider)

    def to_dict(self) -> dict:
        data = {}
        for f in fields(self):
            value = getattr(self, f.name)
            if f.name == "profiles":
                data[f.name] = {
                    label: {pf.name: getattr(p, pf.name) for pf in fields(ProviderConfig)}
                    for label, p in value.items()
                }
            else:
                data[f.name] = value
        return data

    @classmethod
    def from_dict(cls, data: dict) -> "AppConfig":
        data = dict(data or {})
        legacy_provider = data.pop("provider", None)
        raw_profiles = data.pop("profiles", None)
        profiles = {}
        if isinstance(raw_profiles, dict):
            profiles = {label: _profile_from_dict(p) for label, p in raw_profiles.items()}
        known = {f.name for f in fields(cls)} - {"profiles"}
        filtered = {k: v for k, v in data.items() if k in known}
        cfg = cls(profiles=profiles, **filtered)
        if not raw_profiles and isinstance(legacy_provider, dict):
            main = ProviderConfig(
                **{
                    k: v
                    for k, v in legacy_provider.items()
                    if k in {"name", "api_key", "base_url", "model"}
                }
            )
            cfg.profiles = {main.name: main}
            cfg.active_profile = main.name
        return cfg


# ── 加载 / 保存 ───────────────────────────────────────────────

_config: AppConfig | None = None
_config_path: str = ""
_listeners: list = []


def load_config() -> AppConfig:
    """从磁盘加载配置；文件缺失或损坏时返回默认值。"""
    ensure_dirs()
    path = get_config_file()
    cfg = AppConfig()
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            cfg = AppConfig.from_dict(data)
        except (OSError, json.JSONDecodeError, TypeError, KeyError) as exc:
            logger.warning("配置文件无法读取，使用默认配置: %s", exc)
    return cfg


def save_config(config: AppConfig) -> None:
    """原子写入 config.json（0600 权限）。"""
    ensure_dirs()
    path = get_config_file()
    data = config.to_dict()
    tmp = path + ".tmp"
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            if hasattr(os, "fchmod"):
                os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
        finally:
            pass
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def prune_oldest_files(directory: str, keep: int, suffix: str = "") -> list[str]:
    """按修改时间保留最新的 ``keep`` 个文件，删除其余；返回被删除的文件列表。"""
    if keep <= 0 or not os.path.isdir(directory):
        return []
    files = [
        os.path.join(directory, name)
        for name in os.listdir(directory)
        if os.path.isfile(os.path.join(directory, name))
        and (not suffix or name.endswith(suffix))
    ]
    if len(files) <= keep:
        return []
    files.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    removed = []
    for path in files[keep:]:
        try:
            os.remove(path)
            removed.append(path)
        except OSError:
            pass
    return removed


def get_config() -> AppConfig:
    """返回全局配置单例；若配置目录变化则自动重载。"""
    global _config, _config_path
    path = get_config_file()
    if _config is None or _config_path != path:
        _config = load_config()
        _config_path = path
    return _config


def save_current_config() -> None:
    """保存当前单例配置。"""
    global _config
    cfg = get_config()
    save_config(cfg)
    notify_config_changed()


def reload_config() -> AppConfig:
    """强制重新读取磁盘配置。"""
    global _config, _config_path
    _config = load_config()
    _config_path = get_config_file()
    return _config


def add_config_listener(fn) -> None:
    if fn not in _listeners:
        _listeners.append(fn)


def remove_config_listener(fn) -> None:
    if fn in _listeners:
        _listeners.remove(fn)


def notify_config_changed() -> None:
    for fn in list(_listeners):
        try:
            fn()
        except Exception:  # pragma: no cover - 监听器失败不影响保存
            logger.exception("配置监听器执行失败")
