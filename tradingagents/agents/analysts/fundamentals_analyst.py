from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder

from tradingagents.agents.analysts.turn import take_turn
from tradingagents.agents.context import get_instrument_context_from_state, get_language_instruction
from tradingagents.agents.tools import (
    get_balance_sheet,
    get_cashflow,
    get_fundamentals,
    get_income_statement,
    get_insider_transactions,
)

# 【可用工具】基本面分析师的财报工具：公司概览、资产负债表、现金流、
# 利润表，以及内部人买卖记录。
# 本分析师可用的工具；其工具节点也用同一元组构建。
TOOLS = (
    get_fundamentals,
    get_balance_sheet,
    get_cashflow,
    get_income_statement,
    get_insider_transactions,
)


def create_fundamentals_analyst(llm):
    def fundamentals_analyst_node(state):
        current_date = state["trade_date"]
        instrument_context = get_instrument_context_from_state(state)

        # 【角色 Prompt】基本面分析师：围绕财务报表、公司概况、财务历史
        # 与内部人交易写一份尽可能详尽的基本面报告，并给出可执行结论。
        # 结构：① 角色与任务 ② Markdown 表格要求 ③ 工具用途说明 ④ 输出语言指令。
        system_message = (
            "你是一名研究员，负责分析某家公司最近一周的基本面信息。请写一份全面的报告，涵盖财务报表、公司概况、基本财务数据与财务历史等基本面信息，帮助交易员全面了解公司基本面。请尽可能包含更多细节。提供具体、可执行的洞察与支撑证据，帮助交易员做出知情决策。"
            + " 请在报告末尾附上一张 Markdown 表格，整理报告中的关键要点，做到有序易读。"   # 追加：表格化关键结论
            + " 请使用可用工具：`get_fundamentals` 做公司综合分析，`get_balance_sheet`、`get_cashflow`、`get_income_statement` 获取具体财务报表，`get_insider_transactions` 获取近期内部人买卖记录。"   # 追加：说明每个工具的用途
            + get_language_instruction()   # 追加：按 output_language 输出报告
        )

        # 【消息模板】system 提示 = 通用协作指令 + 基本面角色提示；历史消息由 MessagesPlaceholder 注入
        prompt = ChatPromptTemplate.from_messages(
            [
                (
                    "system",
                    "你是一名乐于助人的 AI 助手，与其他助手协作完成任务。"
                    " 请使用提供的工具推进问题解答。"
                    " 如果你无法完整回答，没关系；另一位拥有不同工具的助手会接着完成。"
                    " 尽力推进你能完成的部分。"
                    " 只报告工具支持的内容；交易决策由其他 agent 做出。"
                    " 你可以使用以下工具：{tool_names}。"
                    " 今天是 {current_date}；所有分析以及工具调用的日期范围都以它为“现在”。{instrument_context}\n"
                    "{system_message}",
                ),
                MessagesPlaceholder(variable_name="messages"),
            ]
        )

        # 【填充占位符】注入角色提示、工具名、分析日期与标的身份上下文
        prompt = prompt.partial(system_message=system_message)
        prompt = prompt.partial(tool_names=", ".join([tool.name for tool in TOOLS]))
        prompt = prompt.partial(current_date=current_date)
        prompt = prompt.partial(instrument_context=instrument_context)

        # 【执行回合】允许模型查询财报与内部人交易工具，返回消息与报告
        result, report = take_turn(prompt, llm, TOOLS, state["messages"])

        # 【写回状态】只提交基本面报告字段
        return {
            "messages": [result],
            "fundamentals_report": report,
        }

    return fundamentals_analyst_node
