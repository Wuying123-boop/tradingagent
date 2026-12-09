from tradingagents.agents.context import (
    get_instrument_context_from_state,
    get_language_instruction,
    get_portfolio_context_from_state,
    opponent_argument_or_opening,
    report_or_absent,
)


def create_conservative_debator(llm):
    def conservative_node(state) -> dict:
        risk_debate_state = state["risk_debate_state"]
        history = risk_debate_state.get("history", "")
        conservative_history = risk_debate_state.get("conservative_history", "")

        current_aggressive_response = opponent_argument_or_opening(
            risk_debate_state.get("current_aggressive_response", ""), "激进派分析师"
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

        prompt = f"""你是保守派风险分析师（Conservative Risk Analyst）。你的首要目标是保护资产、降低波动，并确保稳定可靠的成长。你优先考虑稳定、安全与风险缓释，仔细评估潜在亏损、经济下行与市场波动。在评估交易员的决策或计划时，请批判性地检查高风险要素，指出该决策可能让公司承担不当风险的地方，以及更谨慎的替代方案可以在哪些方面保障长期收益。以下是交易员的决策：

{trader_decision}

你的任务是积极反驳激进派与中性派分析师的论点，指出他们的观点可能在哪些地方忽视了潜在威胁，或未能把可持续性放在首位。请直接回应他们的观点，并引用以下数据来源，为调整交易员决策、采取低风险路径构建有说服力的论证：

{instrument_context}
{portfolio_context}
市场研究报告：{market_research_report}
社交媒体情绪报告：{sentiment_report}
最新国际要闻：{news_report}
公司基本面报告：{fundamentals_report}
以下是当前对话历史：{history} 以下是激进派分析师的最新论点：{current_aggressive_response} 以下是中性派分析师的最新论点：{current_neutral_response}。如果其他视角还没有给出观点，请基于现有数据陈述你自己的论点。

请质疑他们的乐观情绪，强调他们可能忽略的潜在下行风险。逐条回应他们的反驳，说明为什么保守立场最终是公司资产最安全的路径。聚焦于辩论与批判他们的论点，以展现低风险策略相对于他们做法的优势。请以对话方式输出，就像在说话一样，不使用任何特殊格式。""" + get_language_instruction()

        response = llm.invoke(prompt)

        argument = f"Conservative Analyst: {response.content}"

        new_risk_debate_state = {
            "history": history + "\n" + argument,
            "aggressive_history": risk_debate_state.get("aggressive_history", ""),
            "conservative_history": conservative_history + "\n" + argument,
            "neutral_history": risk_debate_state.get("neutral_history", ""),
            "latest_speaker": "Conservative",
            "current_aggressive_response": risk_debate_state.get(
                "current_aggressive_response", ""
            ),
            "current_conservative_response": argument,
            "current_neutral_response": risk_debate_state.get(
                "current_neutral_response", ""
            ),
            "count": risk_debate_state["count"] + 1,
        }

        return {"risk_debate_state": new_risk_debate_state}

    return conservative_node
