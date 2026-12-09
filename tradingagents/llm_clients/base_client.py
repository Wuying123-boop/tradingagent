import warnings
from abc import ABC, abstractmethod
from typing import Any


def normalize_content(response):
    """把 LLM 响应内容归一化为纯字符串。

    多家供应商（OpenAI Responses API、Google Gemini 3）会把内容返回为
    类型化块的列表，例如 [{'type': 'reasoning', ...}, {'type': 'text', 'text': '...'}]。
    下游 agent 期望 response.content 是字符串。此函数抽取并拼接文本块，
    丢弃 reasoning/元数据块。
    """
    content = response.content
    if isinstance(content, list):
        texts = [
            item.get("text", "") if isinstance(item, dict) and item.get("type") == "text"
            else item if isinstance(item, str) else ""
            for item in content
        ]
        response.content = "\n".join(t for t in texts if t)
    return response


class BaseLLMClient(ABC):
    """LLM 客户端的抽象基类。"""

    def __init__(self, model: str, base_url: str | None = None, **kwargs):
        self.model = model
        self.base_url = base_url
        self.kwargs = kwargs

    def get_provider_name(self) -> str:
        """返回告警消息中使用的供应商名称。"""
        provider = getattr(self, "provider", None)
        if provider:
            return str(provider)
        return self.__class__.__name__.removesuffix("Client").lower()

    def warn_if_unknown_model(self) -> None:
        """当模型不在该供应商的已知列表内时发出告警。"""
        if self.validate_model():
            return

        warnings.warn(
            (
                f"Model '{self.model}' is not in the known model list for "
                f"provider '{self.get_provider_name()}'. Continuing anyway."
            ),
            RuntimeWarning,
            stacklevel=2,
        )

    @abstractmethod
    def get_llm(self) -> Any:
        """返回配置好的 LLM 实例。"""
        pass

    @abstractmethod
    def validate_model(self) -> bool:
        """校验该客户端是否支持指定模型。"""
        pass
