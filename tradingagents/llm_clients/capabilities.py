"""OpenAI 兼容供应商的声明式逐模型能力表。

这里是唯一知道“哪些模型 ID 拒绝哪些 API 参数、或要求哪种结构化输出方式”
的地方。LLM 客户端子类查询 ``get_capabilities(model_name)``，而不是硬编码
按模型名的 ``if`` 阶梯，因此新增模型（或新的供应商怪癖）只需编辑这张表，
而不用改客户端代码。

该模式改编自 DeepSeek 在官方集成指南中发布的逐模型 ``compat:`` 标记
（例如 Oh My Pi 配置 schema 以声明式逐模型字段记录 ``supportsToolChoice``、
``requiresReasoningContentForToolCalls``）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

StructuredMethod = Literal[
    "function_calling",  # 使用工具；遵循 supports_tool_choice
    "json_mode",         # 使用 response_format={"type":"json_object"}
    "json_schema",       # 使用 response_format={"type":"json_schema",...}
    "none",              # 无可用结构化输出；调用方退回自由文本
]


@dataclass(frozen=True)
class ModelCapabilities:
    """OpenAI 兼容模型在 API 层面接受的能力。"""

    supports_tool_choice: bool
    supports_json_mode: bool
    supports_json_schema: bool
    preferred_structured_method: StructuredMethod
    # DeepSeek 思考模式模型在下一次请求未回传此前 assistant 回合的
    # reasoning_content 时会返回 400。
    requires_reasoning_content_roundtrip: bool = False
    # MiniMax M2.x 推理模型需要 ``reasoning_split=True``，让 <think> 块
    # 落入 ``reasoning_details`` 而不污染 ``content``。非推理型 MiniMax 模型
    # （Coding Plan、MiniMax-Text-01 等）会拒绝该开关，
    # 因此只在模型真正消费它时才设置。（#826）
    requires_reasoning_split: bool = False


# DeepSeek 的思考模型接受 ``tools`` 数组，但拒绝 ``tool_choice`` 参数
# （官方 Oh My Pi 集成指南与 issue #678 中的 400 响应均可佐证）。其官方工具调用
# 示例（api-docs.deepseek.com/guides/tool_calls）只传 ``tools=[...]`` 而不传
# ``tool_choice``——我们照此处理：把 supports_tool_choice 设为 False，
# 由客户端抑制该 kwarg。
_DEEPSEEK_THINKING = ModelCapabilities(
    supports_tool_choice=False,
    supports_json_mode=True,
    supports_json_schema=False,
    preferred_structured_method="function_calling",
    requires_reasoning_content_roundtrip=True,
)

_DEEPSEEK_CHAT = ModelCapabilities(
    supports_tool_choice=True,
    supports_json_mode=True,
    supports_json_schema=False,
    preferred_structured_method="function_calling",
)

# MiniMax M2.x 推理模型接受 tools 数组，但其 tool_choice 参数被限制为
# 枚举 {"none", "auto"}（platform.minimax.io/docs/api-reference/text-post）。
# Langchain 的 function_calling 路径会把 tool_choice 作为函数规格字典发送，
# MiniMax 会返回 400——与 DeepSeek 的问题形态相同。supports_tool_choice=False
# 让 NormalizedChatOpenAI 的分发流程抑制该 kwarg；schema 仍作为工具下发。
# json_mode 的 response_format 仅适用于 MiniMax-Text-01，不适用于 M2.x。
_MINIMAX_THINKING = ModelCapabilities(
    supports_tool_choice=False,
    supports_json_mode=False,
    supports_json_schema=False,
    preferred_structured_method="function_calling",
    requires_reasoning_split=True,
)

_DEFAULT = ModelCapabilities(
    supports_tool_choice=True,
    supports_json_mode=True,
    supports_json_schema=True,
    preferred_structured_method="function_calling",
)


# 精确 ID 匹配优先于模式匹配。
_BY_ID: dict[str, ModelCapabilities] = {
    "deepseek-chat": _DEEPSEEK_CHAT,
    "deepseek-reasoner": _DEEPSEEK_THINKING,
    "deepseek-flash": _DEEPSEEK_THINKING,
    "deepseek-v4-flash": _DEEPSEEK_THINKING,
    "deepseek-v4-pro": _DEEPSEEK_THINKING,
    # MiniMax——按官方文档的完整型号列表
    # platform.minimax.io/docs/api-reference/text-openai-api
    "MiniMax-M2.7": _MINIMAX_THINKING,
    "MiniMax-M2.7-highspeed": _MINIMAX_THINKING,
    "MiniMax-M2.5": _MINIMAX_THINKING,
    "MiniMax-M2.5-highspeed": _MINIMAX_THINKING,
    "MiniMax-M2.1": _MINIMAX_THINKING,
    "MiniMax-M2.1-highspeed": _MINIMAX_THINKING,
    "MiniMax-M2": _MINIMAX_THINKING,
}

# 向前兼容的模式。新的 ``deepseek-v5-*`` / ``deepseek-reasoner-*`` /
# ``deepseek-flash-*`` 或 ``MiniMax-M3*`` 变体会自动继承思考模式的怪癖。
# ``deepseek-flash`` 是模型选择器为 V4.1 Flash 提供的无版本别名；
# 它同样走思考模式，因此和带版本的 ``deepseek-v4-flash`` 一样拒绝 ``tool_choice``。
_BY_PATTERN: list[tuple[re.Pattern[str], ModelCapabilities]] = [
    (re.compile(r"^deepseek-v\d"), _DEEPSEEK_THINKING),
    (re.compile(r"^deepseek-reasoner"), _DEEPSEEK_THINKING),
    (re.compile(r"^deepseek-flash"), _DEEPSEEK_THINKING),
    (re.compile(r"^MiniMax-M\d"), _MINIMAX_THINKING),
]


def get_capabilities(model_name: str) -> ModelCapabilities:
    """按精确 ID、模式、默认值依次解析能力。"""
    # OpenRouter 把官方 DeepSeek 模型命名为 ``deepseek/<id>``，剥掉该前缀
    # 即可复用与原生供应商相同的怪癖——例如 ``deepseek/deepseek-v4-flash``
    # 必须像 ``deepseek-v4-flash`` 一样抑制 tool_choice，而不是落到 _DEFAULT（#1199）。
    # 只剥官方命名空间；其他发布者的第三方微调（如 ``tngtech/deepseek-...``）
    # 保留 _DEFAULT，因为其怪癖未知。
    if model_name.startswith("deepseek/"):
        model_name = model_name.removeprefix("deepseek/")

    if model_name in _BY_ID:
        return _BY_ID[model_name]
    for pattern, caps in _BY_PATTERN:
        if pattern.match(model_name):
            return caps
    return _DEFAULT
