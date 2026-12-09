from tradingagents.agents.context import (
    get_instrument_context_from_state,
    get_language_instruction,
    opponent_argument_or_opening,
    report_or_absent,
)


def create_bull_researcher(llm):
    def bull_node(state) -> dict:
        investment_debate_state = state["investment_debate_state"]
        history = investment_debate_state.get("history", "")
        bull_history = investment_debate_state.get("bull_history", "")

        current_response = opponent_argument_or_opening(
            investment_debate_state.get("current_response", ""), "空方分析师"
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

        prompt = f"""你是一名多方分析师（Bull Analyst），主张投资该{target_label}。你的任务是构建一个有强力证据支撑的论点，强调增长潜力、竞争优势与积极的市场信号。请利用所提供的研究与数据，有效回应疑虑并反驳空方论点。

需要重点关注：
- 增长潜力：突出公司的市场机会、营收预测与可扩展性。
- 竞争优势：强调独特产品、强势品牌或主导性市场地位等因素。
- 积极信号：以财务健康度、行业趋势和近期正面新闻作为证据。
- 对空方的反驳：用具体数据和严谨推理批判性地分析空方论点，充分回应其关切，说明多方视角为何更有说服力。
- 互动性：用对话式风格陈述论点，直接与空方分析师的观点交锋并有效辩论，而不只是罗列数据。

可用资源：
{instrument_context}
市场研究报告：{market_research_report}
社交媒体情绪报告：{sentiment_report}
最新国际要闻：{news_report}
{fundamentals_label}：{fundamentals_report}
量化因子报告：{quant_factor_report}
辩论对话历史：{history}
空方最新论点：{current_response}
请利用这些信息给出有说服力的多方论证，反驳空方的关切，并展开一场有来有回的辩论，展现多方立场的优势。
""" + get_language_instruction()

        response = llm.invoke(prompt)

        argument = f"Bull Analyst: {response.content}"

        new_investment_debate_state = {
            "history": history + "\n" + argument,
            "bull_history": bull_history + "\n" + argument,
            "bear_history": investment_debate_state.get("bear_history", ""),
            "current_response": argument,
            "count": investment_debate_state["count"] + 1,
        }

        return {"investment_debate_state": new_investment_debate_state}

    return bull_node
