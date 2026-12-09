"""供应商 -> API key 环境变量的权威映射。

这是“每个受支持的 LLM 供应商的 API key 存在哪个环境变量里”的
唯一事实来源。CLI 的交互式 key 提示（cli/prompts.ensure_api_key）
以及任何需要回答“该供应商是否要求 key、是哪个环境变量”的代码都依赖它。

新增供应商时在此登记其环境变量，让 CLI 流程自动提示输入，
而不是在第一次 API 调用时才失败。
"""

from __future__ import annotations

PROVIDER_API_KEY_ENV: dict[str, str | None] = {
    "openai":     "OPENAI_API_KEY",
    "anthropic":  "ANTHROPIC_API_KEY",
    "google":     "GOOGLE_API_KEY",
    "azure":      "AZURE_OPENAI_API_KEY",
    # Bedrock 通过 AWS 凭据链认证，而非单一 key 环境变量。
    "bedrock":    None,
    "xai":        "XAI_API_KEY",
    "deepseek":   "DEEPSEEK_API_KEY",
    # 双区域供应商各自有独立账号；国际站与中国区端点的 key 不可互换。
    "qwen":       "DASHSCOPE_API_KEY",
    "qwen-cn":    "DASHSCOPE_CN_API_KEY",
    "glm":        "ZHIPU_API_KEY",
    "glm-cn":     "ZHIPU_CN_API_KEY",
    "minimax":    "MINIMAX_API_KEY",
    "minimax-cn": "MINIMAX_CN_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
    # 其他托管的 OpenAI 兼容供应商（模型由用户指定）。
    # kimi -> Moonshot AI；nvidia -> NVIDIA NIM。
    "mistral":    "MISTRAL_API_KEY",
    "kimi":       "MOONSHOT_API_KEY",
    "groq":       "GROQ_API_KEY",
    "nvidia":     "NVIDIA_API_KEY",
    # ChatGPT 订阅用个人登录态认证，而非 key。
    "chatgpt":    None,
    # 本地运行时不做认证。
    "ollama":     None,
    # 通用 OpenAI 兼容端点：设置后客户端会读取（带 key 的中转服务），
    # 但在供应商注册表中标记为可选 key，使 CLI 不会强制提示，
    # 无 key 的本地服务也能工作。
    "openai_compatible": "OPENAI_COMPATIBLE_API_KEY",
}


def get_api_key_env(provider: str) -> str | None:
    """返回 `provider` 的 API key 环境变量名；不适用时返回 None。

    未知供应商同样返回 None——调用方应把它理解为“无法做 key 检查”，
    而不是“不需要 key”。
    """
    return PROVIDER_API_KEY_ENV.get(provider.lower())
