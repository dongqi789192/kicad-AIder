"""LLM 供应商注册表。

每个供应商定义 base_url、默认模型、API 风格（anthropic 原生 / openai 兼容）以及
是否支持原生工具调用。默认优先本地模型（Ollama / LM Studio / llama.cpp / vLLM），
也可直接使用任意 OpenAI 兼容端点。
"""

PROVIDERS = {
    # ── 本地推理（默认） ────────────────────────────────────────
    "ollama": {
        "base_url": "http://localhost:11434/v1",
        "default_model": "qwen2.5vl:7b",
        "api_style": "openai",
        "supports_tools": True,
        "local": True,
    },
    "lmstudio": {
        "base_url": "http://localhost:1234/v1",
        "default_model": "local-model",
        "api_style": "openai",
        "supports_tools": True,
        "local": True,
    },
    "llamacpp": {
        "base_url": "http://localhost:8080/v1",
        "default_model": "local-model",
        "api_style": "openai",
        "supports_tools": True,
        "local": True,
    },
    "vllm": {
        "base_url": "http://localhost:8000/v1",
        "default_model": "local-model",
        "api_style": "openai",
        "supports_tools": True,
        "local": True,
    },
    # ── 云端供应商（可选） ─────────────────────────────────────
    "anthropic": {
        "base_url": "https://api.anthropic.com",
        "default_model": "claude-sonnet-4-5",
        "api_style": "anthropic",
        "supports_tools": True,
    },
    "openai": {
        "base_url": "https://api.openai.com/v1",
        "default_model": "gpt-4o",
        "api_style": "openai",
        "supports_tools": True,
    },
    "deepseek": {
        "base_url": "https://api.deepseek.com/v1",
        "default_model": "deepseek-chat",
        "api_style": "openai",
        "supports_tools": True,
    },
    "qwen": {
        "base_url": "https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
        "default_model": "qwen-plus",
        "api_style": "openai",
        "supports_tools": True,
    },
    "gemini": {
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "default_model": "gemini-2.0-flash",
        "api_style": "openai",
        "supports_tools": True,
    },
    "openrouter": {
        "base_url": "https://openrouter.ai/api/v1",
        "default_model": "anthropic/claude-sonnet-4-5",
        "api_style": "openai",
        "supports_tools": True,
    },
    "moonshot": {
        "base_url": "https://api.moonshot.ai/v1",
        "default_model": "kimi-k2.5",
        "api_style": "openai",
        "supports_tools": True,
        "default_params": {
            "temperature": 0.6,
            "top_p": 0.95,
            "n": 1,
            "presence_penalty": 0.0,
            "frequency_penalty": 0.0,
        },
    },
    "custom": {
        "base_url": "",
        "default_model": "",
        "api_style": "openai",
        "supports_tools": True,
    },
}


def get_api_style(provider_name: str) -> str:
    """返回 API 风格：'anthropic' 或 'openai'。"""
    return PROVIDERS.get(provider_name, {}).get("api_style", "openai")


def supports_tools(provider_name: str) -> bool:
    """返回供应商是否支持原生工具调用。"""
    return PROVIDERS.get(provider_name, {}).get("supports_tools", False)


def get_default_params(provider_name: str) -> dict:
    return dict(PROVIDERS.get(provider_name, {}).get("default_params", {}))


def is_local_provider(provider_name: str) -> bool:
    return bool(PROVIDERS.get(provider_name, {}).get("local", False))


def get_provider_names() -> list[str]:
    return list(PROVIDERS.keys())
