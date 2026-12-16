"""供应商、端点与模型选项。

供应商表原先由 CLI 模块提供；CLI 已移除，这里保留同一张表，
模型选项继续取自共享目录，避免出现第二份会过期的列表。
"""

from __future__ import annotations

import os

from tradingagents.llm_clients.model_catalog import get_model_options
from tradingagents.llm_clients.openai_client import OPENAI_COMPATIBLE_PROVIDERS

# 有两个区域账号的供应商分两步选择：先在供应商列表里选基础条目，
# 再选区域——区域 key 即所用的账号。
REGIONS: dict[str, tuple[tuple[str, str], ...]] = {
    "qwen": (("国际 (dashscope-intl)", "qwen"), ("中国 (dashscope)", "qwen-cn")),
    "glm": (("国际 (Z.AI)", "glm"), ("中国 (BigModel)", "glm-cn")),
    "minimax": (("国际 (minimax.io)", "minimax"), ("中国 (minimax.com)", "minimax-cn")),
}

# 模型凭账号凭证实时列出的供应商。
LIVE_MODEL_PROVIDERS = frozenset({"openrouter", "chatgpt"})


def _provider_table() -> list[tuple[str, str, str | None]]:
    """每个受支持供应商的 (显示名, 供应商键, base_url)。"""
    ollama_url = os.environ.get("OLLAMA_BASE_URL") or "http://localhost:11434/v1"
    return [
        ("OpenAI", "openai", "https://api.openai.com/v1"),
        ("Google", "google", None),
        ("Anthropic", "anthropic", "https://api.anthropic.com/"),
        ("ChatGPT (Plus or Pro plan)", "chatgpt", "https://api.openai.com/v1"),
        ("xAI", "xai", "https://api.x.ai/v1"),
        ("DeepSeek", "deepseek", "https://api.deepseek.com"),
        ("Qwen", "qwen", "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"),
        ("GLM", "glm", "https://api.z.ai/api/paas/v4/"),
        ("MiniMax", "minimax", "https://api.minimax.io/v1"),
        ("OpenRouter", "openrouter", "https://openrouter.ai/api/v1"),
        ("Mistral", "mistral", "https://api.mistral.ai/v1"),
        ("Kimi (Moonshot)", "kimi", "https://api.moonshot.ai/v1"),
        ("Groq", "groq", "https://api.groq.com/openai/v1"),
        ("NVIDIA NIM", "nvidia", "https://integrate.api.nvidia.com/v1"),
        ("Azure OpenAI", "azure", None),
        ("Amazon Bedrock", "bedrock", None),
        ("Ollama", "ollama", ollama_url),
        ("OpenAI-compatible (vLLM, LM Studio, llama.cpp, custom relay)",
         "openai_compatible", None),
    ]


def provider_choices() -> list[tuple[str, str]]:
    """供应商选择器的（显示名, 供应商 key），按表格顺序。"""
    return [(display, key) for display, key, _url in _provider_table()]


def provider_keys() -> list[str]:
    return [key for _display, key, _url in _provider_table()]


def base_provider(provider: str) -> str:
    """区域 key 所属的表格条目（``qwen-cn`` 视作 ``qwen``）。"""
    return (provider or "").lower().split("-cn")[0]


def regions_for(provider: str) -> tuple[tuple[str, str], ...]:
    return REGIONS.get(base_provider(provider), ())


def display_name(provider: str) -> str:
    """供应商（包括区域 key）的显示名称。"""
    base = base_provider(provider)
    for display, key, _url in _provider_table():
        if key == base:
            return f"{display} · 中国" if provider.endswith("-cn") else display
    return provider


def default_url(provider: str) -> str | None:
    """用户未另行指定时供应商使用的端点。"""
    spec = OPENAI_COMPATIBLE_PROVIDERS.get(provider.lower())
    if spec is not None and spec.base_url:
        if spec.base_url_env:
            return os.environ.get(spec.base_url_env) or spec.base_url
        return spec.base_url
    base = base_provider(provider)
    for _display, key, url in _provider_table():
        if key == base:
            return url
    return None


def requires_endpoint(provider: str) -> bool:
    """该供应商没有显式 base URL 是否就无法启动。"""
    spec = OPENAI_COMPATIBLE_PROVIDERS.get(provider.lower())
    return bool(spec and spec.require_base_url)


def models_for(provider: str, mode: str) -> list[tuple[str, str]]:
    """供应商与档位的（标签, 模型 ID）选项，自定义条目录在最后。"""
    try:
        return list(get_model_options(base_provider(provider), mode))
    except KeyError:
        return [("自定义模型 ID", "custom")]


def default_model(provider: str, mode: str) -> str:
    """供应商提供的第一个真实模型；只能填自定义 ID 时返回 ""。"""
    for _label, value in models_for(provider, mode):
        if value != "custom":
            return value
    return ""


def fetch_live_models(provider: str) -> list[tuple[str, str]]:
    """为依赖账号的供应商实时列出模型；会访问网络。"""
    base = base_provider(provider)
    if base == "openrouter":
        import requests

        response = requests.get("https://openrouter.ai/api/v1/models", timeout=15)
        response.raise_for_status()
        models = response.json().get("data", [])
        models.sort(key=lambda item: item.get("created") or 0, reverse=True)
        return [(item.get("name") or item["id"], item["id"]) for item in models]
    if base == "chatgpt":
        from tradingagents.llm_clients import chatgpt_auth

        return chatgpt_auth.list_models()
    return []
