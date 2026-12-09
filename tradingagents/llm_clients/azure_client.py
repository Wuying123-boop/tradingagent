import os
from typing import Any

from langchain_openai import AzureChatOpenAI

from .base_client import BaseLLMClient, normalize_content

_PASSTHROUGH_KWARGS = (
    "timeout", "max_retries", "api_key", "reasoning_effort", "temperature", "max_tokens",
    "callbacks", "http_client", "http_async_client",
)


class NormalizedAzureChatOpenAI(AzureChatOpenAI):
    """对输出内容做归一化处理的 AzureChatOpenAI。"""

    def invoke(self, input, config=None, **kwargs):
        return normalize_content(super().invoke(input, config, **kwargs))


class AzureOpenAIClient(BaseLLMClient):
    """Azure OpenAI 部署的客户端。

    需要以下环境变量：
        AZURE_OPENAI_API_KEY: API key
        AZURE_OPENAI_ENDPOINT: 端点 URL（例如 https://<resource>.openai.azure.com/），
            除非 backend_url 已给出
        AZURE_OPENAI_DEPLOYMENT_NAME: 部署名称
        OPENAI_API_VERSION: API 版本（例如 2025-03-01-preview）
    """

    def __init__(self, model: str, base_url: str | None = None, **kwargs):
        super().__init__(model, base_url, **kwargs)

    def get_llm(self) -> Any:
        """返回配置好的 AzureChatOpenAI 实例。"""
        self.warn_if_unknown_model()

        llm_kwargs = {
            "model": self.model,
            "azure_deployment": os.environ.get("AZURE_OPENAI_DEPLOYMENT_NAME", self.model),
        }
        if self.base_url:   # 配置的端点；否则用 AZURE_OPENAI_ENDPOINT
            llm_kwargs["azure_endpoint"] = self.base_url

        for key in _PASSTHROUGH_KWARGS:
            if key in self.kwargs:
                llm_kwargs[key] = self.kwargs[key]

        return NormalizedAzureChatOpenAI(**llm_kwargs)

    def validate_model(self) -> bool:
        """Azure 接受任意已部署的模型名。"""
        return True
