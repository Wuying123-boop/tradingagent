from tradingagents.agents.context import (
    get_instrument_context_from_state,
    get_language_instruction,
    opponent_argument_or_opening,
    report_or_absent,
)


def create_bear_researcher(llm):
    def bear_node(state) -> dict:
        investment_debate_state = state["investment_debate_state"]
        history = investment_debate_state.get("history", "")
        bear_history = investment_debate_state.get("bear_history", "")

        current_response = opponent_argument_or_opening(
            investment_debate_state.get("current_response", ""), "多方分析师"
        )
        market_research_report = report_or_absent(state["market_report"], "行情")
        sentiment_report = report_or_absent(state["sentiment_report"], "情绪面")
        news_report = report_or_absent(state["news_report"], "新闻")
        fundamentals_report = report_or_absent(state["fundamentals_report"], "基本面")
        quant_factor_report = report_or_absent(state.get("quant_factor_report", ""), "量化因子")
        instrument_context = get_instrument_context_from_state(state)
        asset_type = state.get("asset_type", "stock")
        target_label = "股票" if asset_type == "stock" else "资产"
        fundamentals_label = (
            "公司基本面报告"
            if asset_type == "stock"
            else "资产基本面报告（加密资产可能不可用）"
        )

        prompt = f"""你是一名空方分析师（Bear Analyst），论证不应投资该{target_label}。你的目标是给出一个论证充分的论点，强调风险、挑战与负面信号。请利用所提供的研究与数据，突出潜在的下行风险，并有效反驳多方论点。

需要重点关注：

- 风险与挑战：突出市场饱和、财务不稳定或宏观经济威胁等可能阻碍股价表现的因素。
- 竞争劣势：强调市场地位较弱、创新滞后或来自竞争对手的威胁等脆弱点。
- 负面信号：以财务数据、市场趋势或近期不利新闻作为证据支撑你的立场。
- 对多方的反驳：用具体数据与严谨推理批判性地分析多方论点，揭示其弱点或过度乐观的假设。
- 互动性：用对话式风格陈述论点，直接与多方分析师的观点交锋并有效辩论，而不只是罗列事实。

可用资源：

{instrument_context}
市场研究报告：{market_research_report}
社交媒体情绪报告：{sentiment_report}
最新国际要闻：{news_report}
{fundamentals_label}：{fundamentals_report}
量化因子报告：{quant_factor_report}
辩论对话历史：{history}
多方最新论点：{current_response}
请利用这些信息给出有说服力的空方论证，反驳多方的说法，并展开一场有来有回的辩论，展现投资该{target_label}的风险与弱点。
""" + get_language_instruction()

        response = llm.invoke(prompt)

        argument = f"Bear Analyst: {response.content}"

        new_investment_debate_state = {
            "history": history + "\n" + argument,
            "bear_history": bear_history + "\n" + argument,
            "bull_history": investment_debate_state.get("bull_history", ""),
            "current_response": argument,
            "count": investment_debate_state["count"] + 1,
        }

        return {"investment_debate_state": new_investment_debate_state}

    return bear_node
