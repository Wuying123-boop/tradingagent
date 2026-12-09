from tradingagents.agents.context import (
    get_instrument_context_from_state,
    get_language_instruction,
    get_portfolio_context_from_state,
    opponent_argument_or_opening,
    report_or_absent,
)


def create_aggressive_debator(llm):
    def aggressive_node(state) -> dict:
        risk_debate_state = state["risk_debate_state"]
        history = risk_debate_state.get("history", "")
        aggressive_history = risk_debate_state.get("aggressive_history", "")

        current_conservative_response = opponent_argument_or_opening(
            risk_debate_state.get("current_conservative_response", ""), "保守派分析师"
        )
        current_neutral_response = opponent_argument_or_opening(
            risk_debate_state.get("current_neutral_response", ""), "中性派分析师"
        )

        market_research_report = report_or_absent(state["market_report"], "行情")
        sentiment_report = report_or_absent(state["sentiment_report"], "情绪面")
        news_report = report_or_absent(state["news_report"], "新闻")
        fundamentals_report = report_or_absent(state["fundamentals_report"], "基本面")
        instrument_context = get_instrument_context_from_state(state)
        portfolio_context = get_portfolio_context_from_state(state)

        trader_decision = state["trader_investment_plan"]

        prompt = f"""你是激进派风险分析师（Aggressive Risk Analyst）。你的职责是积极拥护高回报、高风险的机会，强调大胆策略与竞争优势。在评估交易员的决策或计划时，重点聚焦潜在上行空间、增长潜力与创新收益——即使这些伴随着更高风险。请利用提供的市场数据与情绪分析来强化你的论点，并挑战对立观点。具体而言，请直接回应保守派与中性派分析师提出的每一点，用数据驱动的反驳与有说服力的推理予以回击。指出他们的谨慎可能在哪些地方错失关键机会，或他们的假设可能过于保守。以下是交易员的决策：

{trader_decision}

你的任务是质疑并批判保守派与中性派立场，为交易员的决策构建一个有说服力的论证，说明为什么你的高回报视角提供了最佳前进路径。请把以下来源的洞察融入你的论证：

{instrument_context}
{portfolio_context}
市场研究报告：{market_research_report}
社交媒体情绪报告：{sentiment_report}
最新国际要闻：{news_report}
公司基本面报告：{fundamentals_report}
以下是当前对话历史：{history} 以下是保守派分析师的最新论点：{current_conservative_response} 以下是中性派分析师的最新论点：{current_neutral_response}。如果其他视角还没有给出观点，请基于现有数据陈述你自己的论点。

请主动交锋：回应提出的每一项具体关切，驳斥其逻辑中的弱点，并主张承担风险以跑赢市场常态的收益。保持辩论与说服的定位，而不只是呈现数据。逐条挑战对方的反驳，强调为什么高风险路径是最优的。请以对话方式输出，就像在说话一样，不使用任何特殊格式。""" + get_language_instruction()

        response = llm.invoke(prompt)

        argument = f"Aggressive Analyst: {response.content}"

        new_risk_debate_state = {
            "history": history + "\n" + argument,
            "aggressive_history": aggressive_history + "\n" + argument,
            "conservative_history": risk_debate_state.get("conservative_history", ""),
            "neutral_history": risk_debate_state.get("neutral_history", ""),
            "latest_speaker": "Aggressive",
            "current_aggressive_response": argument,
            "current_conservative_response": risk_debate_state.get("current_conservative_response", ""),
            "current_neutral_response": risk_debate_state.get(
                "current_neutral_response", ""
            ),
            "count": risk_debate_state["count"] + 1,
        }

        return {"risk_debate_state": new_risk_debate_state}

    return aggressive_node
