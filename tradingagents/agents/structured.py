"""以结构化输出调用 agent 并提供优雅兜底的共用辅助函数。

组合经理、交易员和研究经理都遵循同一个标准模式：

1. 创建 agent 时，用 ``with_structured_output(Schema)`` 包装 LLM，
   让模型返回类型化的 Pydantic 实例。如果供应商不支持结构化输出
   （少见；主要是较老的 Ollama 模型），跳过包装，agent 改用自由文本生成。
2. 调用时，执行结构化调用并把结果渲染回 markdown。如果结构化调用本身
   因任何原因失败（弱模型产出坏 JSON、供应商临时故障），回退到普通的
   ``llm.invoke``，让流水线永不阻塞。

把该模式集中在这里，让各 agent 工厂保持精简，并确保三个 agent 在触发
兜底时记录相同的警告。
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any, TypeVar

from pydantic import BaseModel

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

# 仅含 schema 的结构化输出恰好只绑定一个工具（schema 本身），所以伸手去
# 拿搜索工具的模型会发出未知工具调用，整个结构化尝试被丢弃并改走自由文本
# 重试。走这条路径的 agent 会显式声明该约束，而不是只依赖绑定本身（#1130）。
NO_EXTERNAL_TOOLS = (
    "只使用本提示中提供的证据。不要调用外部工具，也不要联网搜索；"
    "如果缺少某项信息，请明确指出缺什么。"
)


def bind_structured(llm: Any, schema: type[T], agent_name: str) -> Any | None:
    """返回 ``llm.with_structured_output(schema)``；不支持时返回 ``None``。

    绑定失败时记录警告，让用户明白该 agent 之后每次调用都会用自由文本生成，
    而不是一次性兜底。
    """
    try:
        return llm.with_structured_output(schema)
    except (NotImplementedError, AttributeError) as exc:
        logger.warning(
            "%s: provider does not support with_structured_output (%s); "
            "falling back to free-text generation",
            agent_name, exc,
        )
        return None


def invoke_structured(structured_llm: Any | None, prompt: Any, agent_name: str) -> T | None:
    """执行结构化调用；没有结构化调用或它失败时返回 ``None``。

    ``prompt`` 是底层 LLM 接受的任何形式（chat 调用用字符串；
    接受消息列表的 chat 模型用消息 dict 列表），这样调用方可以把同一个值
    转交给它的自由文本兜底。
    """
    if structured_llm is None:
        return None
    try:
        result = structured_llm.invoke(prompt)
        if result is None:
            # 思考型模型可能用纯文本作答而不调用工具，让解析器没有东西可返回。
            # 把它当作结构化未命中并兜底，附上明确原因。
            raise ValueError("structured output returned no parsed result")
        return result
    except Exception as exc:
        logger.warning(
            "%s: structured-output invocation failed (%s); retrying once as free text",
            agent_name, exc,
        )
        return None


def invoke_structured_or_freetext(
    structured_llm: Any | None,
    plain_llm: Any,
    prompt: Any,
    render: Callable[[T], str],
    agent_name: str,
) -> str:
    """执行结构化调用并渲染为 markdown；任何失败都回退到自由文本。"""
    result = invoke_structured(structured_llm, prompt, agent_name)
    if result is not None:
        return render(result)
    return plain_llm.invoke(prompt).content
