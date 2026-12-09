"""供应商、端点与模型选项，取自 CLI 已在使用的表格。

单一事实来源：选择器的条目来自 ``cli.prompts`` 的供应商表，模型选项来自
共享目录，因此为终端新增的供应商或模型无需维护第二份列表就会出现在这里。
"""

from __future__ import annotations

import os

from cli.prompts import get_provider_table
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


def provider_choices() -> list[tuple[str, str]]:
    """供应商选择器的（显示名, 供应商 key），按表格顺序。"""
    return [(display, key) for display, key, _url in get_provider_table()]


def provider_keys() -> list[str]:
    return [key for _display, key, _url in get_provider_table()]


def base_provider(provider: str) -> str:
    """区域 key 所属的表格条目（``qwen-cn`` 视作 ``qwen``）。"""
    return (provider or "").lower().split("-cn")[0]


def regions_for(provider: str) -> tuple[tuple[str, str], ...]:
    return REGIONS.get(base_provider(provider), ())


def display_name(provider: str) -> str:
    """供应商（包括区域 key）在窗口中的显示名称。"""
    base = base_provider(provider)
    for display, key, _url in get_provider_table():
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
    for _display, key, url in get_provider_table():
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
    """供应商提供的第一个真实模型；只能填自定义 ID 时返回 ""。

    用于用户切换供应商时填充模型字段，避免把上一家供应商的模型
    发给新的供应商。
    """
    for _label, value in models_for(provider, mode):
        if value != "custom":
            return value
    return ""


def fetch_live_models(provider: str) -> list[tuple[str, str]]:
    """为依赖账号的供应商实时列出模型；会访问网络。

    OpenRouter 的列表是公开的；ChatGPT 套餐的列表需用已登录的 token 读取。
    其他情况返回空列表，调用方因此可以把"没有实时列表"和"账号没有模型"
    同等对待。
    """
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
