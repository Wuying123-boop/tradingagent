import re
from typing import Any

from langchain_anthropic import ChatAnthropic

from .base_client import BaseLLMClient, normalize_content
from .validators import validate_model

_PASSTHROUGH_KWARGS = (
    "timeout", "max_retries", "api_key", "max_tokens", "temperature",
    "callbacks", "http_client", "http_async_client", "effort",
)

# Anthropic 的扩展思考 ``effort`` 参数被 Opus 4.5+、Sonnet 4.6+ 以及
# Claude 5 系列（Sonnet 5、Opus 5.5、Fable 5）接受。Sonnet 4.5 与任何版本的
# Haiku 会以 ``"This model does not support the effort parameter"`` 返回 400（#831）。
# 版本号可能是点分（``opus-4-8``）或单数字（``sonnet-5``、``fable-5``），
# 快照名带有日期（``sonnet-4-20250514``），它不是次版本号；
# 下方按系列设定的最低版本可向前兼容。
_EFFORT_EXACT = {
    "claude-mythos-preview",  # 非标准预览名；支持 effort
    "claude-mythos-5",        # Fable 5 的孪生型号（Project Glasswing）；支持 effort
}
_EFFORT_MODEL = re.compile(r"^claude-(opus|sonnet|fable)-(\d+)(?:-(\d{1,2}))?(?:-\d{8})?$")
_EFFORT_MIN_VERSION = {"opus": (4, 5), "sonnet": (4, 6), "fable": (5, 0)}


def _supports_effort(model: str) -> bool:
    """Anthropic 是否对该模型接受 ``effort`` 参数。"""
    model_lc = model.lower()
    if model_lc in _EFFORT_EXACT:
        return True
    match = _EFFORT_MODEL.match(model_lc)
    if not match:
        return False
    family = match.group(1)
    major = int(match.group(2))
    minor = int(match.group(3)) if match.group(3) else 0
    return (major, minor) >= _EFFORT_MIN_VERSION[family]


class NormalizedChatAnthropic(ChatAnthropic):
    """对输出内容做归一化处理的 ChatAnthropic。

    启用扩展思考或工具调用的 Claude 模型会把内容返回为类型化块的列表。
    这里归一化为字符串，保证下游处理一致。
    """

    def invoke(self, input, config=None, **kwargs):
        return normalize_content(super().invoke(input, config, **kwargs))


class AnthropicClient(BaseLLMClient):
    """Anthropic Claude 模型的客户端。"""

    def __init__(self, model: str, base_url: str | None = None, **kwargs):
        super().__init__(model, base_url, **kwargs)

    def get_llm(self) -> Any:
        """返回配置好的 ChatAnthropic 实例。"""
        self.warn_if_unknown_model()
        llm_kwargs = {"model": self.model}

        if self.base_url:
            llm_kwargs["base_url"] = self.base_url

        for key in _PASSTHROUGH_KWARGS:
            if key not in self.kwargs:
                continue
            if key == "effort" and not _supports_effort(self.model):
                continue
            llm_kwargs[key] = self.kwargs[key]

        return NormalizedChatAnthropic(**llm_kwargs)

    def validate_model(self) -> bool:
        """校验 Anthropic 的模型名。"""
        return validate_model("anthropic", self.model)
