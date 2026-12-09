import os
from typing import Any

from .base_client import BaseLLMClient, normalize_content
from .validators import validate_model

# Bedrock 没有全局默认区域；us-west-2 承载的模型集合最广。
_DEFAULT_REGION = "us-west-2"
_BEDROCK_CLASS = None


def _bedrock_class():
    """惰性导入 langchain-aws（可选 ``[bedrock]`` extra），返回一个带内容归一化
    的 ChatBedrockConverse 子类。

    按需导入，使包的其他部分不依赖该可选依赖（以及 boto3）；首次调用后缓存。
    """
    global _BEDROCK_CLASS
    if _BEDROCK_CLASS is not None:
        return _BEDROCK_CLASS

    try:
        from langchain_aws import ChatBedrockConverse
    except ImportError as exc:
        raise ImportError(
            "AWS Bedrock support requires the optional 'langchain-aws' dependency. "
            'Install it with: pip install "tradingagents[bedrock]"'
        ) from exc

    class NormalizedChatBedrockConverse(ChatBedrockConverse):
        """输出内容归一化为字符串的 ChatBedrockConverse。"""

        def invoke(self, input, config=None, **kwargs):
            return normalize_content(super().invoke(input, config, **kwargs))

    _BEDROCK_CLASS = NormalizedChatBedrockConverse
    return _BEDROCK_CLASS


class BedrockClient(BaseLLMClient):
    """通过 Converse API（langchain-aws）访问 Amazon Bedrock 的客户端。

    认证有两种方式：通过 ``AWS_BEARER_TOKEN_BEDROCK`` 提供 Bedrock API key
    （bearer token）——无需 AWS access key；或使用标准 AWS 凭据链
    （环境变量、``~/.aws/credentials`` 或 IAM 角色），可选用 ``AWS_PROFILE``。
    无论哪种方式都要设置 ``AWS_REGION`` / ``AWS_DEFAULT_REGION``
    （token 不携带区域）。模型名是 Bedrock 模型 ID 或跨区域推理配置 ID，
    例如 ``us.anthropic.claude-opus-4-8-v1:0``。
    """

    def get_llm(self) -> Any:
        """返回配置好的 ChatBedrockConverse 实例。"""
        self.warn_if_unknown_model()
        chat_cls = _bedrock_class()

        region = (
            os.environ.get("AWS_REGION")
            or os.environ.get("AWS_DEFAULT_REGION")
            or _DEFAULT_REGION
        )
        llm_kwargs = {"model": self.model, "region_name": region}
        # Bedrock API key 无需 AWS access key 即可认证。把它作为 api_key 传入
        # 会让 langchain-aws 优先使用 bearer 认证，
        # 环境中的 AWS_PROFILE / SigV4 凭据便无法覆盖它（#1103）。
        bearer_token = os.environ.get("AWS_BEARER_TOKEN_BEDROCK")
        if bearer_token:
            llm_kwargs["api_key"] = bearer_token
        for key in ("temperature", "max_tokens", "max_retries", "callbacks"):
            if key in self.kwargs:
                llm_kwargs[key] = self.kwargs[key]
        return chat_cls(**llm_kwargs)

    def validate_model(self) -> bool:
        """校验 Bedrock 的模型名（接受任意模型 ID）。"""
        return validate_model("bedrock", self.model)
