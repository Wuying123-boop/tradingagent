
from typing import Any

from .base_client import BaseLLMClient


def create_llm_client(
    provider: str,
    model: str,
    base_url: str | None = None,
    **kwargs,
) -> BaseLLMClient:
    """为指定供应商创建 LLM 客户端。

    各供应商模块采用惰性导入，因此仅仅导入本工厂（例如在测试收集阶段）
    不会拉入沉重的 LLM SDK，也不会在其 API key 缺失时失败。

    参数：
        provider: LLM 供应商名称
        model: 模型名称/标识
        base_url: 可选的 API 端点 base URL
        **kwargs: 额外的供应商专属参数

    返回：
        配置好的 BaseLLMClient 实例

    抛出：
        ValueError: 供应商不受支持时
    """
    provider_lower = provider.lower()

    # 原生（非 OpenAI）API 优先匹配，这样它们的字符串检查不会导入 OpenAI 客户端。
    # 其余供应商都是 OpenAI 兼容的，经由供应商注册表（唯一事实来源）路由。
    if provider_lower == "anthropic":
        from .anthropic_client import AnthropicClient
        return AnthropicClient(model, base_url, **kwargs)

    if provider_lower == "google":
        from .google_client import GoogleClient
        return GoogleClient(model, base_url, **kwargs)

    if provider_lower == "azure":
        from .azure_client import AzureOpenAIClient
        return AzureOpenAIClient(model, base_url, **kwargs)

    if provider_lower == "bedrock":
        from .bedrock_client import BedrockClient
        return BedrockClient(model, base_url, **kwargs)

    from .openai_client import OpenAIClient, is_openai_compatible
    if is_openai_compatible(provider_lower):
        return OpenAIClient(model, base_url, provider=provider_lower, **kwargs)

    raise ValueError(f"Unsupported LLM provider: {provider}")


def _coerce_max_retries(value):
    """把 ``llm_max_retries`` 值校验为非负整数。

    接受整数或数字字符串（环境变量以字符串到达）。显式拒绝布尔值与负数，
    让错误配置在启动时就失败，而不是悄悄禁用重试。
    """
    if isinstance(value, bool):
        raise ValueError(f"llm_max_retries must be an integer, not a boolean: {value!r}")
    try:
        n = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"llm_max_retries must be an integer, got {value!r}") from exc
    if n < 0:
        raise ValueError(f"llm_max_retries must be >= 0, got {n}")
    return n


def _coerce_max_tokens(value):
    """把 ``max_tokens`` 值校验为正整数（环境变量是字符串）。"""
    if isinstance(value, bool):
        raise ValueError(f"max_tokens must be an integer, not a boolean: {value!r}")
    try:
        n = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"max_tokens must be an integer, got {value!r}") from exc
    if n <= 0:
        raise ValueError(f"max_tokens must be > 0, got {n}")
    return n


# 接受 OpenAI ``openai_reasoning_effort`` 的供应商。
REASONING_EFFORT_PROVIDERS = ("openai", "chatgpt")


def build_llm_kwargs(config: dict) -> dict[str, Any]:
    """从 TradingAgents 配置构造传给 ``create_llm_client`` 的关键字参数。"""
    kwargs = {}
    provider = config.get("llm_provider", "").lower()

    if provider == "google":
        thinking_level = config.get("google_thinking_level")
        if thinking_level:
            kwargs["thinking_level"] = thinking_level

    elif provider in REASONING_EFFORT_PROVIDERS:
        reasoning_effort = config.get("openai_reasoning_effort")
        if reasoning_effort:
            kwargs["reasoning_effort"] = reasoning_effort

    elif provider == "anthropic":
        effort = config.get("anthropic_effort")
        if effort:
            kwargs["effort"] = effort

    # 采样温度是跨供应商的：只要设置就转发。
    # 这里用 float() 转换，使来自 TRADINGAGENTS_TEMPERATURE 环境字符串（"0.2"）
    # 的值与程序化传入的 float 行为一致。
    temperature = config.get("temperature")
    if temperature is not None and temperature != "":
        kwargs["temperature"] = float(temperature)

    # SDK 重试次数是跨供应商的。只在显式设置时转发，
    # 否则让各家供应商保留自己的默认值（通常是 2）（#1091）。
    max_retries = config.get("llm_max_retries")
    if max_retries is not None and max_retries != "":
        kwargs["max_retries"] = _coerce_max_retries(max_retries)

    # 输出 token 上限是跨供应商的，但 Gemini 把它叫作 ``max_output_tokens``；
    # 设置后以正确的键名转发（#1204）。
    max_tokens = config.get("max_tokens")
    if max_tokens is not None and max_tokens != "":
        key = "max_output_tokens" if provider == "google" else "max_tokens"
        kwargs[key] = _coerce_max_tokens(max_tokens)

    return kwargs


def tier_provider(config: dict, tier: str) -> str:
    """``quick`` 或 ``deep`` 模型层级的供应商：优先其自身设置，否则用 ``llm_provider``。"""
    return (config.get(f"{tier}_think_provider") or config["llm_provider"]).lower()


def create_tier_client(config: dict, tier: str, **extra) -> BaseLLMClient:
    """``quick`` 或 ``deep`` 模型层级的客户端（#1440）。

    层级使用独立供应商时，采用该供应商的设置（思考级别、推理强度、
    输出 token 上限的键名）及其自己的端点；否则用默认供应商的设置：
    ``backend_url`` 属于 ``llm_provider``。
    """
    provider = tier_provider(config, tier)
    if provider == config["llm_provider"].lower():
        base_url = config.get(f"{tier}_think_backend_url") or config.get("backend_url")
    else:
        base_url = config.get(f"{tier}_think_backend_url")
    kwargs = build_llm_kwargs({**config, "llm_provider": provider})
    return create_llm_client(provider=provider, model=config[f"{tier}_think_llm"], base_url=base_url,
                             **kwargs, **extra)
