"""交易员：把研究经理的投资计划转化为具体的交易提案。"""

from __future__ import annotations

from langchain_core.messages import AIMessage

from tradingagents.agents.context import (
    get_instrument_context_from_state,
    get_language_instruction,
    get_portfolio_context_from_state,
)
from tradingagents.agents.schemas import TraderProposal, render_trader_proposal
from tradingagents.agents.structured import (
    NO_EXTERNAL_TOOLS,
    bind_structured,
    invoke_structured_or_freetext,
)


def create_trader(llm):
    structured_llm = bind_structured(llm, TraderProposal, "Trader")

    def trader_node(state):
        company_name = state["company_of_interest"]
        instrument_context = get_instrument_context_from_state(state)
        investment_plan = state["investment_plan"]
        # 研究计划消化了辩论，但丢失了精确的价格结构；
        # 把技术行情报告交给交易员，让入场/止损位锚定真实的
        # ATR / 支撑阻力 / 当前价格（#1167）。用户未选择技术面分析师时
        # 该报告为空，因此只在有内容时才提供它（以及锚定指令）。
        market_report = (state["market_report"] or "").strip()
        portfolio_context = get_portfolio_context_from_state(state)

        if market_report:
            grounding = (
                "请把具体的价位（入场、止损、仓位规模）锚定在技术行情报告的"
                "价格结构中——当前价格、支撑/阻力、ATR 与波动率——并用研究计划确定方向与策略。"
            )
            report_section = f"技术行情报告：\n{market_report}\n\n"
        else:
            grounding = ""
            report_section = ""

        messages = [
            {
                "role": "system",
                "content": (
                    "你是一名交易 agent，负责分析市场数据并做出投资决策。"
                    "请基于你的分析，给出明确的买入、卖出或持有建议。"
                    + grounding
                    # 入场价/止损是数值价格字段。索要具体价位会诱发
                    # 百分比（“15%”），它不是价格，且会让结构化解析失败（#1288）。
                    + "请以标的计价货币的绝对价格水平给出入场价与止损（例如 189.5），"
                    "绝不要用百分比或区间；如果给出的是百分比距离，请换算成它对应的价位；"
                    "如果你无法给出具体数字，就省略该字段。"
                    + NO_EXTERNAL_TOOLS
                    + get_language_instruction()
                ),
            },
            {
                "role": "user",
                "content": (
                    f"这是研究团队为 {company_name} 制定的投资计划。"
                    f"{instrument_context}\n\n"
                    f"{report_section}"
                    f"{portfolio_context}\n\n"
                    f"拟议投资计划：\n{investment_plan}\n\n"
                    "请做出知情、有策略的交易决策。\n\n"
                    "## Output\n\n"
                    "按以下顺序写出各节，第一行单独给出操作：\n\n"
                    "- **Action**：只能是 Buy / Hold / Sell 之一。研究建议中的 "
                    "Overweight 对应 Buy，Underweight 对应 Sell，仓位大小按论证强度决定；"
                    "仅有分歧不构成 Hold。\n"
                    "- **Reasoning**：相对于计划和价格结构的原因\n"
                    "- **Entry Price**、**Stop Loss**、**Position Sizing**：在你能够给出时填写"
                ),
            },
        ]

        trader_plan = invoke_structured_or_freetext(
            structured_llm,
            llm,
            messages,
            render_trader_proposal,
            "Trader",
        )

        return {
            "messages": [AIMessage(content=trader_plan)],
            "trader_investment_plan": trader_plan,
        }

    return trader_node
