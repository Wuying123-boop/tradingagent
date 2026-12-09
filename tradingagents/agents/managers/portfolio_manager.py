"""组合经理：把风险分析师的辩论综合成最终决策。

使用 LangChain 的 ``with_structured_output``，让 LLM 在一次调用中直接产出
带类型的 ``PortfolioDecision``。其评级即本次运行的 ``final_rating``，
决策被渲染成 markdown 存入 ``final_trade_decision``，供记忆日志、CLI 展示
和保存的报告使用。供应商不提供结构化输出时，agent 退回自由文本生成，
评级从该文本中解析。
"""

from __future__ import annotations

from tradingagents.agents.context import (
    get_instrument_context_from_state,
    get_language_instruction,
    get_portfolio_context_from_state,
)
from tradingagents.agents.rating import parse_rating
from tradingagents.agents.schemas import PortfolioDecision, render_pm_decision
from tradingagents.agents.structured import NO_EXTERNAL_TOOLS, bind_structured, invoke_structured


def create_portfolio_manager(llm):
    structured_llm = bind_structured(llm, PortfolioDecision, "Portfolio Manager")

    def portfolio_manager_node(state) -> dict:
        instrument_context = get_instrument_context_from_state(state)
        portfolio_context = get_portfolio_context_from_state(state)

        history = state["risk_debate_state"]["history"]
        risk_debate_state = state["risk_debate_state"]
        research_plan = state["investment_plan"]
        trader_plan = state["trader_investment_plan"]

        past_context = state.get("past_context", "")
        lessons_line = (
            f"- 过往决策与结果的教训：\n{past_context}\n"
            if past_context
            else ""
        )

        prompt = f"""你是组合经理。请综合风险分析师的辩论，给出最终交易决策。

{instrument_context}

{portfolio_context}

---

**评级尺度**（必须且只能选用一个）：
- **Buy**：有强烈信心建仓或加仓
- **Overweight**：前景有利，逐步增加敞口
- **Hold**：维持当前仓位，无需操作
- **Underweight**：降低敞口，部分止盈
- **Sell**：清仓或避免建仓

**上下文：**
- 研究经理的投资计划：**{research_plan}**
- 交易员的交易提案：**{trader_plan}**
{lessons_line}
**风险分析师辩论历史：**
{history}

---

每一条结论都必须以分析师的具体证据为依据。风险辩论中总会存在相互冲突的立场；判断哪一方更强正是你的工作，因此冲突本身不构成选择 Hold 的理由。请押注更强的一方，并根据其胜出的明显程度决定仓位大小。只有在权衡之后证据仍然均衡、或过于单薄不足以支撑判断时，才选择 Hold；不要为了显得果断而强行给出方向。请就分析师论证本身的优劣进行权衡，不受发言顺序影响。

## Output

按以下顺序写出各节，第一行单独给出评级：

- **Rating**：只能是 Buy / Overweight / Hold / Underweight / Sell 之一
- **Executive Summary**：结论以及如何据此行动
- **Investment Thesis**：决定该结论的证据，以及什么会改变它

{NO_EXTERNAL_TOOLS}{get_language_instruction()}"""

        # 带类型的评级才是决策本身；渲染出的文本只是承载它。
        # 若从文本反读，投资论术中引用的某个评级可能会把它替换掉。
        decision = invoke_structured(structured_llm, prompt, "Portfolio Manager")
        if decision is not None:
            final_trade_decision = render_pm_decision(decision)
            final_rating = decision.rating.value
        else:
            final_trade_decision = llm.invoke(prompt).content
            final_rating = parse_rating(final_trade_decision)

        new_risk_debate_state = {
            "history": risk_debate_state["history"],
            "aggressive_history": risk_debate_state["aggressive_history"],
            "conservative_history": risk_debate_state["conservative_history"],
            "neutral_history": risk_debate_state["neutral_history"],
            "latest_speaker": "Judge",
            "current_aggressive_response": risk_debate_state["current_aggressive_response"],
            "current_conservative_response": risk_debate_state["current_conservative_response"],
            "current_neutral_response": risk_debate_state["current_neutral_response"],
            "count": risk_debate_state["count"],
        }

        return {
            "risk_debate_state": new_risk_debate_state,
            "final_trade_decision": final_trade_decision,
            "final_rating": final_rating,
        }

    return portfolio_manager_node
