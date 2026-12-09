from typing import Any

from tradingagents.agents.state import InvestDebateState, RiskDebateState


class Propagator:
    """负责状态的初始化及其在图中的传播。"""

    def __init__(self, max_recur_limit=100):
        """用配置参数初始化。"""
        self.max_recur_limit = max_recur_limit

    def create_initial_state(
        self,
        company_name: str,
        trade_date: str,
        asset_type: str = "stock",
        past_context: str = "",
        instrument_context: str = "",
        portfolio_context: str = "",
    ) -> dict[str, Any]:
        """创建 agent 图的初始状态。

        ``instrument_context`` 是运行开始时解析一次的确定性 ticker 身份字符串
        （见 ``TradingAgentsGraph.resolve_instrument_context``）。为空时，
        agent 通过 ``get_instrument_context_from_state`` 退回仅含 ticker 的上下文。
        """
        return {
            "messages": [("human", company_name)],
            "company_of_interest": company_name,
            "asset_type": asset_type,
            "instrument_context": instrument_context,
            "trade_date": str(trade_date),
            "past_context": past_context,
            "memory_note": "",
            "portfolio_context": portfolio_context,
            "investment_debate_state": InvestDebateState(
                {
                    "bull_history": "",
                    "bear_history": "",
                    "history": "",
                    "current_response": "",
                    "count": 0,
                }
            ),
            "risk_debate_state": RiskDebateState(
                {
                    "aggressive_history": "",
                    "conservative_history": "",
                    "neutral_history": "",
                    "history": "",
                    "latest_speaker": "",
                    "current_aggressive_response": "",
                    "current_conservative_response": "",
                    "current_neutral_response": "",
                    "count": 0,
                }
            ),
            "market_report": "",
            "fundamentals_report": "",
            "sentiment_report": "",
            "news_report": "",
            "quant_factor_report": "",
        }

    def get_graph_args(self, callbacks: list | None = None) -> dict[str, Any]:
        """获取调用图所需的参数。

        参数：
            callbacks: 可选的回调处理器列表，用于追踪工具执行。
                       注意：LLM 回调通过 LLM 构造函数单独处理。
        """
        config = {"recursion_limit": self.max_recur_limit}
        if callbacks:
            config["callbacks"] = callbacks
        return {
            "stream_mode": "values",
            "config": config,
        }
