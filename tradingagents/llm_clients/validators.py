"""各供应商的模型名校验器。"""

from .model_catalog import get_known_models

# 模型名由用户自定义的供应商（本地服务、中转服务、承载多模型托管的
# OpenAI 兼容端点），任何模型字符串都会被接受且不告警。
_ANY_MODEL_PROVIDERS = (
    "ollama", "openrouter", "openai_compatible",
    "mistral", "kimi", "groq", "nvidia", "bedrock", "chatgpt",
)

VALID_MODELS = {
    provider: models
    for provider, models in get_known_models().items()
    if provider not in _ANY_MODEL_PROVIDERS
}


def validate_model(provider: str, model: str) -> bool:
    """检查模型名对给定供应商是否有效。

    对 ollama、openrouter 与 openai_compatible 而言，任何模型都会被接受。
    """
    provider_lower = provider.lower()

    if provider_lower in _ANY_MODEL_PROVIDERS:
        return True

    if provider_lower not in VALID_MODELS:
        return True

    return model in VALID_MODELS[provider_lower]
