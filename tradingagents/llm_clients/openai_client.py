import logging
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

from langchain_core.messages import AIMessage
from langchain_openai import ChatOpenAI

from .api_key_env import get_api_key_env
from .base_client import BaseLLMClient, normalize_content
from .capabilities import get_capabilities
from .validators import validate_model

logger = logging.getLogger(__name__)


class NormalizedChatOpenAI(ChatOpenAI):
    """内容输出已归一化、且绑定逻辑感知模型能力的 ChatOpenAI。

    Responses API 会把内容返回为带类型的块列表（reasoning、text 等）。
    ``invoke`` 将其归一化为字符串，让下游处理保持一致。

    ``with_structured_output`` 会查询逐模型能力表
    （``capabilities.get_capabilities``）来选择方法，并决定是否可以发送
    ``tool_choice``。拒绝 ``tool_choice`` 的模型（例如 DeepSeek V4 与
    reasoner——依据其官方工具调用指南）仍会把 schema 绑定为工具，
    但不发送 ``tool_choice`` 参数。

    结构化输出之外、供应商特有的怪癖（例如 DeepSeek 的
    reasoning_content 往返）放在子类中，让这个基类保持精简。
    """

    def invoke(self, input, config=None, **kwargs):
        return normalize_content(super().invoke(input, config, **kwargs))

    def with_structured_output(self, schema, *, method=None, **kwargs):
        caps = get_capabilities(self.model_name)
        if caps.preferred_structured_method == "none":
            raise NotImplementedError(
                f"{self.model_name} has no structured-output method available; "
                f"agent factories will fall back to free-text generation."
            )
        method = method or caps.preferred_structured_method
        # 模型拒绝 tool_choice 时，抑制 langchain 写死的取值。schema 仍会
        # 作为工具绑定——这正是 DeepSeek 官方工具调用示例的做法。
        if method == "function_calling" and not caps.supports_tool_choice:
            kwargs.setdefault("tool_choice", None)
        return super().with_structured_output(schema, method=method, **kwargs)


class LocalCompatibleChatOpenAI(NormalizedChatOpenAI):
    """面向任意本地服务器的 OpenAI 兼容客户端（LM Studio、vLLM、
    经由通用 ``openai_compatible`` 供应商接入的 llama.cpp）。

    这些服务器的工具调用支持参差不齐，许多会拒绝 langchain 在
    function-calling 结构化输出中发送的对象形式 ``tool_choice``。
    把 schema 绑定为工具但不强制 tool_choice，让结构化输出在各种
    本地服务器上都能工作，不受模型 ID 能力所限（#1057）。
    """

    def with_structured_output(self, schema, *, method=None, **kwargs):
        resolved = method or get_capabilities(self.model_name).preferred_structured_method
        if resolved == "function_calling":
            kwargs.setdefault("tool_choice", None)
        return super().with_structured_output(schema, method=method, **kwargs)


def _input_to_messages(input_: Any) -> list:
    """把 langchain LLM 的输入归一化为消息对象列表。

    接受消息列表、``ChatPromptValue``（来自 ChatPromptTemplate），
    或其他任何对象（视为无消息）。供需要遍历出站消息历史的供应商使用；
    尤其是 DeepSeek 思考模式的传递必须对裸列表调用和
    ChatPromptTemplate 驱动的调用都生效，所以这里若只处理 ``list``，
    就会静默跳过一半的调用点。
    """
    if isinstance(input_, list):
        return input_
    if hasattr(input_, "to_messages"):
        return input_.to_messages()
    return []


class DeepSeekChatOpenAI(NormalizedChatOpenAI):
    """在 OpenAI 兼容客户端之上叠加的 DeepSeek 专属覆盖。

    思考模式往返是唯一留在本类的 DeepSeek 专属行为。当 DeepSeek 的
    思考模型返回带 ``reasoning_content`` 的响应时，该字段必须在下一轮
    作为 assistant 消息的一部分回传，否则 API 会以 HTTP 400 失败。
    ``_create_chat_result`` 在接收时捕获它，``_get_request_payload``
    在发送时重新附加它。

    V4 与 reasoner 的工具选择处理——这些模型拒绝 ``tool_choice``
    参数——由 ``NormalizedChatOpenAI.with_structured_output`` 中的
    能力分发负责，不在本类中。
    """

    def _get_request_payload(self, input_, *, stop=None, **kwargs):
        payload = super()._get_request_payload(input_, stop=stop, **kwargs)
        outgoing = payload.get("messages", [])
        for message_dict, message in zip(outgoing, _input_to_messages(input_), strict=False):
            if not isinstance(message, AIMessage):
                continue
            reasoning = message.additional_kwargs.get("reasoning_content")
            if reasoning is not None:
                message_dict["reasoning_content"] = reasoning
        return payload

    def _create_chat_result(self, response, generation_info=None):
        chat_result = super()._create_chat_result(response, generation_info)
        response_dict = (
            response
            if isinstance(response, dict)
            else response.model_dump(
                exclude={"choices": {"__all__": {"message": {"parsed"}}}}
            )
        )
        for generation, choice in zip(
            chat_result.generations, response_dict.get("choices", []), strict=False
        ):
            reasoning = choice.get("message", {}).get("reasoning_content")
            if reasoning is not None:
                generation.message.additional_kwargs["reasoning_content"] = reasoning
        return chat_result


class MinimaxChatOpenAI(NormalizedChatOpenAI):
    """在 OpenAI 兼容客户端之上叠加的 MiniMax 专属覆盖。

    M2.x 推理模型默认把 ``<think>...</think>`` 块直接嵌在
    ``message.content`` 里，会污染保存的报告。按
    platform.minimax.io/docs/api-reference/text-openai-api 的说明，
    ``reasoning_split=True`` 会把思考块改道到 ``reasoning_details``，
    让 ``content`` 保持干净。它经由 ``extra_body`` 发送（而非顶层
    kwarg），因为 openai SDK 会校验顶层参数并拒绝 reasoning_split
    这类未知参数（#826）。

    该开关由 ``ModelCapabilities.requires_reasoning_split`` 门控，
    因此只有 M2.x 推理模型会收到它；非推理的 MiniMax 端点
    （Coding Plan、MiniMax-Text-01）永远不会带上它。

    M2.x 的工具选择处理——这些模型只接受字符串枚举
    ``{"none", "auto"}``，拒绝 langchain 的函数规格 dict——由
    ``NormalizedChatOpenAI.with_structured_output`` 中的能力分发
    负责，不在本类中。
    """

    def _get_request_payload(self, input_, *, stop=None, **kwargs):
        payload = super()._get_request_payload(input_, stop=stop, **kwargs)
        if get_capabilities(self.model_name).requires_reasoning_split:
            # 经由 extra_body 传递，而不是作为顶层 kwarg：openai SDK
            # （>=1.56）会按 Completions.create 校验顶层参数，并拒绝
            # reasoning_split 这类未知参数（#826）。extra_body
            # 会原样并入请求体。
            extra_body = payload.setdefault("extra_body", {})
            extra_body.setdefault("reasoning_split", True)
        return payload


# ChatGPT 套餐拒绝接受的设置。
_PLAN_REFUSED = ("temperature", "top_p", "max_tokens")


class ChatGPTPlanChatOpenAI(NormalizedChatOpenAI):
    """通过 OpenAI Responses API 使用用户本人的 ChatGPT 套餐。

    套餐用量不接受存储响应，也不接受 ``system`` 角色，并拒绝采样与长度
    设置。响应以流式返回且不存储；system 指令以 ``developer`` 消息发送
    （OpenAI 对同一角色的叫法）；被拒绝的设置直接丢弃并给出警告；
    不发送任何 API organization 或 project。
    """

    def __init__(self, **kwargs):
        for name in _PLAN_REFUSED:
            if kwargs.pop(name, None) is not None:
                logger.warning("A ChatGPT plan does not accept %s; it is not sent.", name)
        kwargs.setdefault("streaming", True)
        kwargs.setdefault("store", False)
        super().__init__(**kwargs)
        # 登录本身已指明账号；为 API key 设置的 organization 或 project
        # （OPENAI_ORG_ID、OPENAI_PROJECT_ID）不得随请求一起发送。
        self.openai_organization = None
        for client in (self.root_client, self.root_async_client):
            client.organization = None
            client.project = None

    def _get_request_payload(self, input_, *, stop=None, **kwargs):
        payload = super()._get_request_payload(input_, stop=stop, **kwargs)
        for item in payload.get("input") or []:
            if isinstance(item, dict) and item.get("role") == "system":
                item["role"] = "developer"
        return payload


def _chatgpt_credential() -> Callable[[], str]:
    from .chatgpt_auth import credential

    return credential()


# 从用户配置透传给 ChatOpenAI 的 kwargs
_PASSTHROUGH_KWARGS = (
    "timeout", "max_retries", "reasoning_effort", "temperature", "max_tokens",
    "api_key", "callbacks", "http_client", "http_async_client",
)

# OpenAI 的 ``reasoning_effort`` 只被推理模型接受——GPT-5 及更新版本，
# 以及 o 系列。非推理模型（gpt-4.1、gpt-4o 等）会返回 400：
# "Unsupported parameter: 'reasoning.effort' is not supported with this model"。
# 对这些模型直接丢弃该 kwarg，而不是让整次运行崩溃。
_OPENAI_REASONING_MODEL = re.compile(r"^(?:gpt-(?:[5-9]|[1-9]\d)|o[1-9])(?:[.-]|$)")


def _supports_reasoning_effort(model: str) -> bool:
    """（原生 OpenAI 的）模型是否接受 ``reasoning_effort``。"""
    return bool(_OPENAI_REASONING_MODEL.match(model.lower().strip()))


@dataclass(frozen=True)
class ProviderSpec:
    """一个 OpenAI 兼容供应商的声明式配置。

    OpenAI 兼容家族（OpenAI、xAI、DeepSeek、Qwen、GLM、MiniMax、
    OpenRouter、Ollama 以及任意用户端点）都使用同一套 Chat
    Completions API，差异只体现在这些字段上——因此这里的一行配置取代
    了原先按供应商分发的 base-URL 字典、认证处理与客户端类分支。
    原生 Anthropic / Google 使用各自的客户端（API 确实不同），
    有意不放进本注册表。

    API key 的环境变量仍留在 ``api_key_env.PROVIDER_API_KEY_ENV``（本客户端
    与 CLI 提示共用的唯一来源）；这里只放供应商特有的行为
    （base URL、key 可选性、经由 ``chat_class`` 的线格式怪癖）。
    """

    chat_class: type = NormalizedChatOpenAI   # 供应商怪癖放在子类里
    base_url: str | None = None            # 默认端点（None -> SDK 默认）
    base_url_env: str | None = None        # 可覆盖 base_url 的环境变量（例如 OLLAMA_BASE_URL）
    key_optional: bool = False                # 不要求/不提示 key；未设置时发送占位符
    placeholder_key: str = "EMPTY"            # 无 key 可用时发送（无认证的本地服务器）
    require_base_url: bool = False            # 解析不出 base_url 时报错（通用端点）
    use_responses_api: bool = False           # 原生 OpenAI Responses API
    # 由用户登录的供应商：``credential()`` 返回 api_key 可调用对象
    # （每次请求生成新 token），无人登录时抛错。其 token 只发往
    # 固定的 base_url，且绝不与 API key 同时出现。
    credential: Callable[[], Callable[[], str]] | None = None
    pinned_base_url: bool = False             # 拒绝该供应商的任何其他端点


# OpenAI 兼容供应商家族的唯一事实来源。双区域供应商
# （qwen/glm/minimax）保留独立端点，因为国际站与中国区账号
# 无法共用凭证（#758）。
OPENAI_COMPATIBLE_PROVIDERS: dict[str, ProviderSpec] = {
    "openai":     ProviderSpec(use_responses_api=True),
    "xai":        ProviderSpec(base_url="https://api.x.ai/v1"),
    "deepseek":   ProviderSpec(base_url="https://api.deepseek.com", chat_class=DeepSeekChatOpenAI),
    "qwen":       ProviderSpec(base_url="https://dashscope-intl.aliyuncs.com/compatible-mode/v1"),
    "qwen-cn":    ProviderSpec(base_url="https://dashscope.aliyuncs.com/compatible-mode/v1"),
    "glm":        ProviderSpec(base_url="https://api.z.ai/api/paas/v4/"),
    "glm-cn":     ProviderSpec(base_url="https://open.bigmodel.cn/api/paas/v4/"),
    "minimax":    ProviderSpec(base_url="https://api.minimax.io/v1", chat_class=MinimaxChatOpenAI),
    "minimax-cn": ProviderSpec(base_url="https://api.minimaxi.com/v1", chat_class=MinimaxChatOpenAI),
    "openrouter": ProviderSpec(base_url="https://openrouter.ai/api/v1"),
    "mistral":    ProviderSpec(base_url="https://api.mistral.ai/v1"),
    "kimi":       ProviderSpec(base_url="https://api.moonshot.ai/v1"),
    "groq":       ProviderSpec(base_url="https://api.groq.com/openai/v1"),
    "nvidia":     ProviderSpec(base_url="https://integrate.api.nvidia.com/v1"),
    "ollama":     ProviderSpec(base_url="http://localhost:11434/v1", base_url_env="OLLAMA_BASE_URL",
                               key_optional=True, placeholder_key="ollama",
                               chat_class=LocalCompatibleChatOpenAI),
    # 用户本人的 ChatGPT 套餐，经由其自己的登录。
    "chatgpt":    ProviderSpec(base_url="https://api.openai.com/v1", chat_class=ChatGPTPlanChatOpenAI,
                               use_responses_api=True, credential=_chatgpt_credential,
                               pinned_base_url=True),
    # 通用端点：用户提供 base_url；key 可选（无认证的本地服务）。
    "openai_compatible": ProviderSpec(
        require_base_url=True, key_optional=True, chat_class=LocalCompatibleChatOpenAI
    ),
}


# 由用户登录、而非设置 API key 的供应商。
SIGNED_IN_PROVIDERS = tuple(key for key, spec in OPENAI_COMPATIBLE_PROVIDERS.items() if spec.credential)


def check_endpoint(provider: str, base_url: str | None) -> None:
    """当固定使用自身端点的供应商被指向别处时，抛出 ValueError。"""
    spec = OPENAI_COMPATIBLE_PROVIDERS.get(provider.lower())
    if spec is not None and spec.pinned_base_url and base_url and base_url != spec.base_url:
        raise ValueError(f"Provider '{provider}' only connects to {spec.base_url}; "
                         "unset backend_url / TRADINGAGENTS_LLM_BACKEND_URL for it.")


def is_openai_compatible(provider: str) -> bool:
    """``provider`` 是否由 OpenAI 兼容注册表承载。"""
    return provider.lower() in OPENAI_COMPATIBLE_PROVIDERS


def _is_native_openai_base_url(base_url: str | None) -> bool:
    """当 ``base_url`` 未设置或指向 api.openai.com 时返回 True。

    Responses API（/v1/responses）只存在于原生 OpenAI。``openai`` 供应商
    配了自定义 base_url（代理、网关或本地服务器）时只有 Chat Completions
    可用，因此即便供应商规格启用了 Responses API，那里也必须关闭它
    （#1024）。
    """
    if not base_url:
        return True
    if "://" not in base_url:
        base_url = "https://" + base_url
    host = urlparse(base_url).hostname or ""
    return host == "api.openai.com" or host.endswith(".openai.com")


class OpenAIClient(BaseLLMClient):
    """OpenAI、Ollama、OpenRouter 与 xAI 供应商的客户端。

    对原生 OpenAI 模型使用 Responses API（/v1/responses），它支持在所有
    模型家族（GPT-4.1、GPT-5）的函数工具中搭配 reasoning_effort。
    第三方兼容供应商（xAI、OpenRouter、Ollama）使用标准 Chat Completions。
    """

    def __init__(
        self,
        model: str,
        base_url: str | None = None,
        provider: str = "openai",
        **kwargs,
    ):
        super().__init__(model, base_url, **kwargs)
        self.provider = provider.lower()

    def get_llm(self) -> Any:
        """返回配置好的 ChatOpenAI 实例，由供应商注册表驱动。"""
        self.warn_if_unknown_model()
        llm_kwargs = {"model": self.model}
        spec = OPENAI_COMPATIBLE_PROVIDERS.get(self.provider)
        chat_cls = NormalizedChatOpenAI

        if spec is not None:
            chat_cls = spec.chat_class

            # base_url 优先级：客户端显式 base_url（承载配置 /
            # TRADINGAGENTS_LLM_BACKEND_URL 的值）> 供应商环境变量覆盖（例如
            # OLLAMA_BASE_URL）> 供应商默认值。None 表示使用 SDK 默认值。
            env_base_url = os.environ.get(spec.base_url_env) if spec.base_url_env else None
            base_url = self.base_url or env_base_url or spec.base_url
            check_endpoint(self.provider, base_url)
            if spec.require_base_url and not base_url:
                raise ValueError(
                    f"Provider '{self.provider}' requires a base_url. Set it via "
                    "backend_url / TRADINGAGENTS_LLM_BACKEND_URL to your endpoint, "
                    "e.g. http://localhost:8000/v1 (vLLM) or http://localhost:1234/v1 "
                    "(LM Studio)."
                )
            if base_url:
                llm_kwargs["base_url"] = base_url

            # API key：除非 key_optional，否则必需；无认证的本地服务器用占位符。
            # 环境变量名以 api_key_env 为唯一来源。
            # 登录型供应商发送自己的凭证，而且只发送它。
            api_key_env = get_api_key_env(self.provider)
            api_key = os.environ.get(api_key_env) if api_key_env else None
            if spec.credential is not None:
                if "api_key" in self.kwargs:
                    raise ValueError(f"Provider '{self.provider}' uses its sign-in, not an api_key.")
                llm_kwargs["api_key"] = spec.credential()
            elif api_key:
                llm_kwargs["api_key"] = api_key
            elif spec.key_optional:
                llm_kwargs["api_key"] = spec.placeholder_key
            elif api_key_env:
                raise ValueError(
                    f"API key for provider '{self.provider}' is not set. "
                    f"Please set the {api_key_env} environment variable "
                    f"(e.g. add {api_key_env}=your_key to your .env file)."
                )

            # Responses API 只存在于原生 OpenAI；若用户把 openai 供应商指向
            # 自定义 base_url（代理/网关/本地），那里只有 Chat Completions，
            # 因此关闭 Responses（#1024）。
            if spec.use_responses_api and _is_native_openai_base_url(base_url):
                llm_kwargs["use_responses_api"] = True
        elif self.base_url:
            llm_kwargs["base_url"] = self.base_url

        # 透传用户提供的 kwargs
        for key in _PASSTHROUGH_KWARGS:
            if key not in self.kwargs:
                continue
            if key == "reasoning_effort" and not _supports_reasoning_effort(self.model):
                continue
            llm_kwargs[key] = self.kwargs[key]

        # 子类（供应商怪癖）来自注册表规格。
        return chat_cls(**llm_kwargs)

    def validate_model(self) -> bool:
        """校验模型是否适用于该供应商。"""
        return validate_model(self.provider, self.model)
