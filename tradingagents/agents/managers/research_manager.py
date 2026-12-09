"""研究经理：把多空辩论转化为给交易员的结构化投资计划。"""

from __future__ import annotations

from tradingagents.agents.context import get_instrument_context_from_state, get_language_instruction
from tradingagents.agents.schemas import ResearchPlan, render_research_plan
from tradingagents.agents.structured import (
    NO_EXTERNAL_TOOLS,
    bind_structured,
    invoke_structured_or_freetext,
)


def create_research_manager(llm):
    structured_llm = bind_structured(llm, ResearchPlan, "Research Manager")

    def research_manager_node(state) -> dict:
        instrument_context = get_instrument_context_from_state(state)
        history = state["investment_debate_state"].get("history", "")

        investment_debate_state = state["investment_debate_state"]

        prompt = f"""你是研究经理兼辩论主持人。你的职责是批判性地评估本轮辩论，并为交易员交付一份清晰、可执行的投资计划。

{instrument_context}

---

**评级尺度**（必须且只能选用一个）：
- **Buy**：坚定看好多方逻辑；建议建仓或加仓
- **Overweight**：建设性看法；建议逐步增加敞口
- **Hold**：看法均衡；建议维持当前仓位
- **Underweight**：谨慎看法；建议削减敞口
- **Sell**：坚定支持空方逻辑；建议清仓或回避该仓位

辩论中总会存在相互冲突的论点；判断哪一方更强正是你的工作，因此冲突本身不构成选择 Hold 的理由。请押注论据更强的一方，并根据其胜出的明显程度决定仓位大小。只有在权衡之后证据仍然均衡、或过于单薄不足以支撑判断时，才选择 Hold；不要为了显得果断而制造一个方向。请就多方与空方论据本身的优劣进行权衡，不受哪一方先发言或后发言的影响。

---

**辩论历史：**
{history}

## Output

按以下顺序写出各节，第一行单独给出推荐评级：

- **Recommendation**：只能是 Buy / Overweight / Hold / Underweight / Sell 之一
- **Rationale**：哪些论点决定了这一结论
- **Strategic Actions**：给交易员的具体步骤，并给出相对于标准配置的仓位规模

{NO_EXTERNAL_TOOLS}""" + get_language_instruction()

        investment_plan = invoke_structured_or_freetext(
            structured_llm,
            llm,
            prompt,
            render_research_plan,
            "Research Manager",
        )

        new_investment_debate_state = {
            "history": investment_debate_state.get("history", ""),
            "bear_history": investment_debate_state.get("bear_history", ""),
            "bull_history": investment_debate_state.get("bull_history", ""),
            "current_response": investment_plan,
            "count": investment_debate_state["count"],
        }

        return {
            "investment_debate_state": new_investment_debate_state,
            "investment_plan": investment_plan,
        }

    return research_manager_node
