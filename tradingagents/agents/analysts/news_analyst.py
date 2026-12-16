from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder

from tradingagents.agents.analysts.turn import take_turn
from tradingagents.agents.context import get_instrument_context_from_state, get_language_instruction
from tradingagents.agents.tools import (
    get_earnings_calendar,
    get_fund_flows,
    get_global_news,
    get_macro_indicators,
    get_news,
    get_prediction_markets,
)

# 【可用工具】新闻分析师的六类数据源：
# 个股新闻、全球宏观新闻、FRED 宏观指标、Polymarket 预测市场概率、南北向资金、
# 财报日历。本分析师可用的工具；其工具节点也用同一元组构建。
TOOLS = (
    get_news,
    get_global_news,
    get_macro_indicators,
    get_prediction_markets,
    get_fund_flows,
    get_earnings_calendar,
)


def create_news_analyst(llm):
    def news_analyst_node(state):
        current_date = state["trade_date"]
        asset_type = state.get("asset_type", "stock")
        asset_label = "公司" if asset_type == "stock" else "资产"
        instrument_context = get_instrument_context_from_state(state)

        # 【角色 Prompt】新闻分析师：汇总过去一周的个股新闻、全球宏观、FRED 指标
        # 与预测市场概率，要求结论有具体数据支撑，并以 Markdown 表格收尾。
        # 注意：crypto 资产会把提示中的「公司」改为「资产」。
        system_message = (
            f"你是一名新闻研究员，负责分析最近一周的新闻与趋势。请写一份全面的报告，描述当前与交易和宏观经济相关的世界局势。请使用可用工具：get_news(start_date, end_date) 获取正在分析的{asset_label}相关新闻，get_global_news(curr_date, look_back_days, limit) 获取更广泛的宏观经济新闻，get_macro_indicators(indicator, curr_date, look_back_days) 用 FRED 的真实数据（如 'cpi'、'core_pce'、'unemployment'、'fed_funds_rate'、'10y_treasury'、'yield_curve'）支撑宏观论述，get_prediction_markets(topic, limit) 获取前瞻事件当前的市场隐含概率（如 'Fed rate cut'、'recession 2026'、地缘政治或行业事件），get_fund_flows(direction, curr_date, look_back_days) 获取南向/北向资金流（direction='southbound' 或 'northbound'；分析港股时南向资金尤其相关），get_earnings_calendar(curr_date, look_back_days, look_ahead_days) 获取标的的财报日历（近期已公布与即将公布的财报日期，用于识别财报事件风险）。请提供具体、可执行的洞察与支撑证据，帮助交易员做出知情决策。"
            # 追加：报告末尾用 Markdown 表格整理关键结论
            + """ 请在报告末尾附上一张 Markdown 表格，整理报告中的关键要点，做到有序易读。"""
            # 追加：按 output_language 配置决定报告语言
            + get_language_instruction()
        )

        # 【消息模板】system 提示 = 通用协作指令 + 新闻角色提示；历史对话由 MessagesPlaceholder 注入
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

        # 【执行回合】允许模型调用新闻/宏观/预测市场工具，返回消息与报告
        result, report = take_turn(prompt, llm, TOOLS, state["messages"])

        # 【写回状态】只提交新闻报告字段
        return {
            "messages": [result],
            "news_report": report,
        }

    return news_analyst_node
