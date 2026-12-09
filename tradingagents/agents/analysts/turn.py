"""使用工具的分析师的一个回合，以及工具轮次用尽后的最后一回合。"""

import json

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

WRAP_UP = (
    "本次报告允许的工具调用轮次已全部用完。请立即根据上面的工具结果写出最终报告，"
    "并说明哪些数据你未能获取。"
)


def take_turn(prompt, llm, tools, messages):
    """返回分析师的回复与其报告；在调用工具期间报告保持为空。

    被要求收尾时，它在不绑定工具的情况下作答：只要提供了工具，模型就可能
    无视叮嘱去调用。此前的工具调用及其结果以纯文本形式送达它，
    因为部分供应商在没有绑定工具时会拒收含工具调用的历史。
    """
    if messages and isinstance(messages[-1], HumanMessage) and messages[-1].content == WRAP_UP:
        # 提示里会列出可用的工具；被告知有工具却无法调用的模型可能仍会尝试，
        # 某些供应商随后会返回空内容。
        prompt = prompt.partial(tool_names="无；你的工具调用轮次已用完")
        result = (prompt | llm).invoke(_as_text(messages))
        return result, result.content
    result = (prompt | llm.bind_tools(tools)).invoke(messages)
    return result, "" if result.tool_calls else result.content


def _as_text(messages):
    """把历史里的工具调用与工具结果写成普通消息后的对话历史。"""
    written = []
    for message in messages:
        if isinstance(message, AIMessage) and message.tool_calls:
            said = message.content if isinstance(message.content, str) else ""
            calls = "; ".join(f"{c['name']}({json.dumps(c['args'], default=str)})" for c in message.tool_calls)
            written.append(AIMessage(content=f"{said}\n[已调用 {calls}]".strip()))
        elif isinstance(message, ToolMessage):
            written.append(HumanMessage(content=f"[{message.name or '工具'} 返回]\n{message.content}"))
        else:
            written.append(message)
    return written
