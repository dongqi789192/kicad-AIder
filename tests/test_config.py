import json
import os
import stat

from kicad_ai.config import (
    AppConfig,
    ProviderConfig,
    get_config,
    load_config,
    prune_oldest_files,
    profile_supports_tools,
    profile_supports_vision,
    reload_config,
    save_config,
    save_current_config,
)
from kicad_ai.paths import get_config_dir, get_config_file
from kicad_ai.utils.secret_source import resolve_secret


def test_default_config_is_local_ollama():
    cfg = AppConfig()
    assert cfg.provider.name == "ollama"
    assert "localhost:11434" in cfg.provider.base_url
    assert cfg.mode == "plan"
    assert cfg.active_profile in cfg.profiles


def test_config_dir_env_override(isolated_config):
    assert get_config_dir() == str(isolated_config)
    assert get_config_file() == str(isolated_config / "config.json")


def test_save_and_load_roundtrip(isolated_config):
    cfg = AppConfig()
    cfg.profiles["lm"] = ProviderConfig(
        name="lmstudio",
        base_url="http://localhost:1234/v1",
        model="qwen-vl",
        api_key="file:/tmp/key",
        params={"top_p": 0.9},
        vision_override=True,
    )
    cfg.active_profile = "lm"
    cfg.mode = "act"
    cfg.max_tokens = 2048
    cfg.temperature = 0.7
    save_config(cfg)

    path = get_config_file()
    assert os.path.isfile(path)
    if os.name == "posix":
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600

    loaded = load_config()
    assert loaded.active_profile == "lm"
    assert loaded.provider.name == "lmstudio"
    assert loaded.provider.params == {"top_p": 0.9}
    assert loaded.provider.api_key == "file:/tmp/key"
    assert loaded.mode == "act"
    assert loaded.max_tokens == 2048
    assert loaded.temperature == 0.7


def test_corrupt_config_falls_back(isolated_config):
    isolated_config.mkdir(parents=True, exist_ok=True)
    (isolated_config / "config.json").write_text("{broken", encoding="utf-8")
    cfg = load_config()
    assert cfg.provider.name == "ollama"


def test_legacy_provider_migration():
    cfg = AppConfig.from_dict(
        {"provider": {"name": "openai", "base_url": "http://x/v1", "model": "m", "api_key": "k"}}
    )
    assert cfg.provider.name == "openai"
    assert cfg.provider.model == "m"
    assert cfg.active_profile == "openai"


def test_singleton_and_save_current():
    cfg = get_config()
    cfg.temperature = 0.9
    save_current_config()
    cfg2 = reload_config()
    assert cfg2.temperature == 0.9


def test_capability_helpers():
    p = ProviderConfig(name="ollama")
    assert profile_supports_tools(p) is True
    assert profile_supports_vision(p) is False
    p.vision_detected = True
    assert profile_supports_vision(p) is True
    p.vision_override = False
    assert profile_supports_vision(p) is False


def test_prune_oldest_files(tmp_path):
    for i in range(5):
        p = tmp_path / f"f{i}.json"
        p.write_text(str(i), encoding="utf-8")
        os.utime(p, (1000 + i, 1000 + i))
    removed = prune_oldest_files(str(tmp_path), 2, suffix=".json")
    assert len(removed) == 3
    remaining = sorted(p.name for p in tmp_path.glob("*.json"))
    assert remaining == ["f3.json", "f4.json"]


def test_secret_source(tmp_path):
    key_file = tmp_path / "key.txt"
    key_file.write_text(" secret-value \n", encoding="utf-8")
    assert resolve_secret("file:" + str(key_file)) == "secret-value"
    assert resolve_secret("literal") == "literal"
    assert resolve_secret("") == ""
    assert resolve_secret("cmd:echo cmd-secret") == "cmd-secret"
