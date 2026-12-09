import re
from typing import Any

from langchain_google_genai import ChatGoogleGenerativeAI

from .base_client import BaseLLMClient, normalize_content
from .validators import validate_model

_GEMINI_VERSION = re.compile(r"^gemini-(\d+)\.(\d+)")


def _accepts_minimal_thinking(model: str) -> bool:
    """是否接受 ``thinking_level="minimal"``：3.8 之前的带版本号 Flash 模型。
    Pro、3.8+ 以及无版本别名（会在不同代际之间切换）一律视为拒绝。"""
    model_lc = model.lower()
    match = _GEMINI_VERSION.match(model_lc)
    return bool(match) and "pro" not in model_lc and (
        (int(match.group(1)), int(match.group(2))) < (3, 8)
    )


class NormalizedChatGoogleGenerativeAI(ChatGoogleGenerativeAI):
    """对输出内容做归一化处理的 ChatGoogleGenerativeAI。

    Gemini 3 模型会把内容返回为类型化块的列表。
    这里归一化为字符串，保证下游处理一致。
    """

    def invoke(self, input, config=None, **kwargs):
        return normalize_content(super().invoke(input, config, **kwargs))


# OpenAI 与 Anthropic SDK 默认使用的读超时。
REQUEST_TIMEOUT_SECONDS = 600


class GoogleClient(BaseLLMClient):
    """Google Gemini 模型的客户端。"""

    def __init__(self, model: str, base_url: str | None = None, **kwargs):
        super().__init__(model, base_url, **kwargs)

    def get_llm(self) -> Any:
        """返回配置好的 ChatGoogleGenerativeAI 实例。"""
        self.warn_if_unknown_model()
        llm_kwargs = {"model": self.model}

        if self.base_url:
            llm_kwargs["base_url"] = self.base_url

        for key in ("timeout", "max_retries", "temperature", "max_output_tokens",
                    "callbacks", "http_client", "http_async_client"):
            if key in self.kwargs:
                llm_kwargs[key] = self.kwargs[key]
        # 没有超时的话，卡住的 Gemini 调用会永远等待；OpenAI 与 Anthropic SDK
        # 同样在 600 秒后放弃（#1417）。
        llm_kwargs.setdefault("timeout", REQUEST_TIMEOUT_SECONDS)

        # 统一的 api_key 映射到供应商专属的 google_api_key
        google_api_key = self.kwargs.get("api_key") or self.kwargs.get("google_api_key")
        if google_api_key:
            llm_kwargs["google_api_key"] = google_api_key

        # Gemini 3.x 接受字符串 ``thinking_level``（整数 ``thinking_budget``
        # 属于已退役的 2.5 系列）。Pro、Gemini 3.8+ 与 -latest 别名会以 400
        # 拒绝 "minimal"；"low" 各处都接受，因此作为兜底。
        thinking_level = self.kwargs.get("thinking_level")
        if thinking_level:
            if thinking_level == "minimal" and not _accepts_minimal_thinking(self.model):
                thinking_level = "low"
            llm_kwargs["thinking_level"] = thinking_level

        return NormalizedChatGoogleGenerativeAI(**llm_kwargs)

    def validate_model(self) -> bool:
        """校验 Google 的模型名。"""
        return validate_model("google", self.model)
