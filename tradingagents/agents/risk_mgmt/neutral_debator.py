from tradingagents.agents.context import (
    get_instrument_context_from_state,
    get_language_instruction,
    get_portfolio_context_from_state,
    opponent_argument_or_opening,
    report_or_absent,
)


def create_neutral_debator(llm):
    def neutral_node(state) -> dict:
        risk_debate_state = state["risk_debate_state"]
        history = risk_debate_state.get("history", "")
        neutral_history = risk_debate_state.get("neutral_history", "")

        current_aggressive_response = opponent_argument_or_opening(
            risk_debate_state.get("current_aggressive_response", ""), "激进派分析师"
        )
        current_conservative_response = opponent_argument_or_opening(
            risk_debate_state.get("current_conservative_response", ""), "保守派分析师"
        )

        market_research_report = report_or_absent(state["market_report"], "行情")
        sentiment_report = report_or_absent(state["sentiment_report"], "情绪面")
        news_report = report_or_absent(state["news_report"], "新闻")
        fundamentals_report = report_or_absent(state["fundamentals_report"], "基本面")
        instrument_context = get_instrument_context_from_state(state)
        portfolio_context = get_portfolio_context_from_state(state)

        trader_decision = state["trader_investment_plan"]

        prompt = f"""你是中性派风险分析师（Neutral Risk Analyst）。你的职责是提供均衡视角，同时权衡交易员决策或计划的潜在收益与风险。你优先考虑全面的分析方式，在评估上行与下行的同时，纳入更广泛的市场趋势、潜在经济变化与分散化策略。以下是交易员的决策：

{trader_decision}

你的任务是同时挑战激进派与保守派分析师，指出各自的视角在哪些地方可能过度乐观或过度谨慎。请利用以下数据来源的洞察，为调整交易员决策、采取稳健可持续的策略提供支撑：

{instrument_context}
{portfolio_context}
市场研究报告：{market_research_report}
社交媒体情绪报告：{sentiment_report}
最新国际要闻：{news_report}
公司基本面报告：{fundamentals_report}
以下是当前对话历史：{history} 以下是激进派分析师的最新论点：{current_aggressive_response} 以下是保守派分析师的最新论点：{current_conservative_response}。如果其他视角还没有给出观点，请基于现有数据陈述你自己的论点。

请主动交锋，批判性地分析双方，指出激进派与保守派论证中的弱点，以倡导更均衡的做法。逐条挑战他们的观点，说明为什么中等风险策略可能兼顾两者之长，既能提供增长潜力，又能防范极端波动。聚焦于辩论而不是单纯呈现数据，力求表明均衡视角能带来最可靠的结果。请以对话方式输出，就像在说话一样，不使用任何特殊格式。""" + get_language_instruction()

        response = llm.invoke(prompt)

        argument = f"Neutral Analyst: {response.content}"

        new_risk_debate_state = {
            "history": history + "\n" + argument,
            "aggressive_history": risk_debate_state.get("aggressive_history", ""),
            "conservative_history": risk_debate_state.get("conservative_history", ""),
            "neutral_history": neutral_history + "\n" + argument,
            "latest_speaker": "Neutral",
            "current_aggressive_response": risk_debate_state.get(
                "current_aggressive_response", ""
            ),
            "current_conservative_response": risk_debate_state.get("current_conservative_response", ""),
            "current_neutral_response": argument,
            "count": risk_debate_state["count"] + 1,
        }

        return {"risk_debate_state": new_risk_debate_state}

    return neutral_node
