"""一次运行的可视状态：消息、agent 状态与报告分节。

这些逻辑原先位于 CLI 的实时视图；Web 端只需要其中与运行状态有关的部分，
因此不依赖任何终端渲染库。
"""

from __future__ import annotations

import datetime
from collections import deque
from time import monotonic

from tradingagents.graph.analyst_execution import ANALYST_NODE_SPECS, AnalystExecutionPlan

SECTION_TITLES = {
    "market_report": "技术面分析",
    "sentiment_report": "情绪面分析",
    "news_report": "新闻分析",
    "fundamentals_report": "基本面分析",
    "quant_factor_report": "量化因子报告",
    "investment_plan": "研究团队决策",
    "trader_investment_plan": "交易计划",
    "final_trade_decision": "组合经理决策",
}

TEAM_ORDER: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("分析师团队", ("Market Analyst", "Sentiment Analyst", "News Analyst",
                    "Fundamentals Analyst", "Quant Factor Analyst")),
    ("研究团队", ("Bull Researcher", "Bear Researcher", "Research Manager")),
    ("交易团队", ("Trader",)),
    ("风控团队", ("Aggressive Analyst", "Neutral Analyst", "Conservative Analyst")),
    ("组合管理", ("Portfolio Manager",)),
)


class MessageBuffer:
    """本次运行的消息日志、agent 状态与报告分节。"""

    FIXED_AGENTS = {
        "Research Team": ["Bull Researcher", "Bear Researcher", "Research Manager"],
        "Trading Team": ["Trader"],
        "Risk Management": ["Aggressive Analyst", "Neutral Analyst", "Conservative Analyst"],
        "Portfolio Management": ["Portfolio Manager"],
    }

    ANALYST_MAPPING = {
        "market": "Market Analyst",
        "social": "Sentiment Analyst",
        "news": "News Analyst",
        "fundamentals": "Fundamentals Analyst",
        "quant": "Quant Factor Analyst",
    }

    REPORT_SECTIONS = {
        "market_report": ("market", "Market Analyst"),
        "sentiment_report": ("social", "Sentiment Analyst"),
        "news_report": ("news", "News Analyst"),
        "fundamentals_report": ("fundamentals", "Fundamentals Analyst"),
        "quant_factor_report": ("quant", "Quant Factor Analyst"),
        "investment_plan": (None, "Research Manager"),
        "trader_investment_plan": (None, "Trader"),
        "final_trade_decision": (None, "Portfolio Manager"),
    }

    def __init__(self, max_length: int = 100):
        self.messages = deque(maxlen=max_length)
        self.tool_calls = deque(maxlen=max_length)
        self.current_report = None
        self.agent_status: dict[str, str] = {}
        self.report_sections: dict[str, str | None] = {}
        self.selected_analysts: list[str] = []
        self._processed_message_ids: set = set()

    def init_for_analysis(self, selected_analysts) -> None:
        """根据选中的分析师初始化 agent 状态与报告分节。"""
        self.selected_analysts = [a.lower() for a in selected_analysts]

        self.agent_status = {}
        for analyst_key in self.selected_analysts:
            if analyst_key in self.ANALYST_MAPPING:
                self.agent_status[self.ANALYST_MAPPING[analyst_key]] = "pending"
        for team_agents in self.FIXED_AGENTS.values():
            for agent in team_agents:
                self.agent_status[agent] = "pending"

        self.report_sections = {}
        for section, (analyst_key, _) in self.REPORT_SECTIONS.items():
            if analyst_key is None or analyst_key in self.selected_analysts:
                self.report_sections[section] = None

        self.current_report = None
        self.messages.clear()
        self.tool_calls.clear()
        self._processed_message_ids.clear()

    def get_completed_reports_count(self) -> int:
        """已定稿的报告数：有内容且收尾 agent 已完成。"""
        count = 0
        for section in self.report_sections:
            if section not in self.REPORT_SECTIONS:
                continue
            _, finalizing_agent = self.REPORT_SECTIONS[section]
            has_content = self.report_sections.get(section) is not None
            agent_done = self.agent_status.get(finalizing_agent) == "completed"
            if has_content and agent_done:
                count += 1
        return count

    def add_message(self, message_type: str, content) -> None:
        timestamp = datetime.datetime.now().strftime("%H:%M:%S")
        self.messages.append((timestamp, message_type, content))

    def add_tool_call(self, tool_name: str, args) -> None:
        timestamp = datetime.datetime.now().strftime("%H:%M:%S")
        self.tool_calls.append((timestamp, tool_name, args))

    def update_agent_status(self, agent: str, status: str) -> None:
        if agent in self.agent_status:
            self.agent_status[agent] = status

    def update_report_section(self, section_name: str, content) -> None:
        if section_name in self.report_sections:
            self.report_sections[section_name] = content
            self.current_report = content


def new_buffer(analyst_keys) -> MessageBuffer:
    """为本次运行的分析师创建缓冲。"""
    buffer = MessageBuffer(max_length=500)
    buffer.init_for_analysis(list(analyst_keys))
    return buffer


def teams_for(buffer: MessageBuffer) -> list[tuple[str, list[str]]]:
    """本次运行实际拥有的团队与 agent，按展示顺序排列。"""
    listed = []
    for title, agents in TEAM_ORDER:
        present = [agent for agent in agents if agent in buffer.agent_status]
        if present:
            listed.append((title, present))
    return listed


def section_titles(buffer: MessageBuffer) -> dict[str, str]:
    """本次运行将填充的报告分节及其页面标题。"""
    return {section: SECTION_TITLES.get(section, section) for section in buffer.report_sections}


def apply_chunk_updates(message_buffer: MessageBuffer, chunk: dict, wall_time_tracker=None) -> None:
    """将一个顶层图步骤应用到本次运行的可视状态。"""
    update_analyst_statuses(message_buffer, chunk, wall_time_tracker=wall_time_tracker)

    if chunk.get("investment_debate_state"):
        debate_state = chunk["investment_debate_state"]
        bull_hist = (debate_state.get("bull_history") or "").strip()
        bear_hist = (debate_state.get("bear_history") or "").strip()
        judge = (chunk.get("investment_plan") or "").strip()

        if bull_hist or bear_hist:
            for agent in ("Bull Researcher", "Bear Researcher", "Research Manager"):
                message_buffer.update_agent_status(agent, "in_progress")
        if bull_hist:
            message_buffer.update_report_section(
                "investment_plan", f"### Bull Researcher Analysis\n{bull_hist}"
            )
        if bear_hist:
            message_buffer.update_report_section(
                "investment_plan", f"### Bear Researcher Analysis\n{bear_hist}"
            )
        if judge:
            message_buffer.update_report_section(
                "investment_plan", f"### Research Manager Decision\n{judge}"
            )
            for agent in ("Bull Researcher", "Bear Researcher", "Research Manager"):
                message_buffer.update_agent_status(agent, "completed")
            message_buffer.update_agent_status("Trader", "in_progress")

    if chunk.get("trader_investment_plan"):
        message_buffer.update_report_section(
            "trader_investment_plan", chunk["trader_investment_plan"]
        )
        if message_buffer.agent_status.get("Trader") != "completed":
            message_buffer.update_agent_status("Trader", "completed")
            message_buffer.update_agent_status("Aggressive Analyst", "in_progress")

    if chunk.get("risk_debate_state"):
        risk_state = chunk["risk_debate_state"]
        agg_hist = (risk_state.get("aggressive_history") or "").strip()
        con_hist = (risk_state.get("conservative_history") or "").strip()
        neu_hist = (risk_state.get("neutral_history") or "").strip()
        judge = (chunk.get("final_trade_decision") or "").strip()

        if agg_hist:
            if message_buffer.agent_status.get("Aggressive Analyst") != "completed":
                message_buffer.update_agent_status("Aggressive Analyst", "in_progress")
            message_buffer.update_report_section(
                "final_trade_decision", f"### Aggressive Analyst Analysis\n{agg_hist}"
            )
        if con_hist:
            if message_buffer.agent_status.get("Conservative Analyst") != "completed":
                message_buffer.update_agent_status("Conservative Analyst", "in_progress")
            message_buffer.update_report_section(
                "final_trade_decision", f"### Conservative Analyst Analysis\n{con_hist}"
            )
        if neu_hist:
            if message_buffer.agent_status.get("Neutral Analyst") != "completed":
                message_buffer.update_agent_status("Neutral Analyst", "in_progress")
            message_buffer.update_report_section(
                "final_trade_decision", f"### Neutral Analyst Analysis\n{neu_hist}"
            )
        if judge and message_buffer.agent_status.get("Portfolio Manager") != "completed":
            message_buffer.update_agent_status("Portfolio Manager", "in_progress")
            message_buffer.update_report_section(
                "final_trade_decision", f"### Portfolio Manager Decision\n{judge}"
            )
            for agent in ("Aggressive Analyst", "Conservative Analyst",
                          "Neutral Analyst", "Portfolio Manager"):
                message_buffer.update_agent_status(agent, "completed")


ANALYST_ORDER = ["market", "social", "news", "fundamentals", "quant"]

ANALYST_AGENT_NAMES = {
    "market": "Market Analyst",
    "social": "Sentiment Analyst",
    "news": "News Analyst",
    "fundamentals": "Fundamentals Analyst",
    "quant": "Quant Factor Analyst",
}

ANALYST_REPORT_MAP = {
    "market": "market_report",
    "social": "sentiment_report",
    "news": "news_report",
    "fundamentals": "fundamentals_report",
    "quant": "quant_factor_report",
}


def update_analyst_statuses(message_buffer: MessageBuffer, chunk: dict, wall_time_tracker=None) -> None:
    """根据已提交的报告更新分析师状态。"""
    selected = message_buffer.selected_analysts

    if wall_time_tracker is not None:
        sync_analyst_tracker_from_chunk(wall_time_tracker, chunk)

    all_filed = True
    for analyst_key in ANALYST_ORDER:
        if analyst_key not in selected:
            continue
        agent_name = ANALYST_AGENT_NAMES[analyst_key]
        report_key = ANALYST_REPORT_MAP[analyst_key]

        if chunk.get(report_key):
            message_buffer.update_report_section(report_key, chunk[report_key])

        if message_buffer.report_sections.get(report_key):
            message_buffer.update_agent_status(agent_name, "completed")
        else:
            message_buffer.update_agent_status(agent_name, "in_progress")
            all_filed = False

    if (all_filed and selected
            and message_buffer.agent_status.get("Bull Researcher") == "pending"):
        message_buffer.update_agent_status("Bull Researcher", "in_progress")


def extract_content_string(content) -> str | None:
    """从各种消息格式中提取字符串内容；没有可展示文本时返回 None。"""

    def is_empty(val) -> bool:
        if isinstance(val, str):
            return not val.strip()
        return val is None or not bool(val)

    if is_empty(content):
        return None
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, dict):
        text = content.get("text", "")
        return text.strip() if not is_empty(text) else None
    if isinstance(content, list):
        parts = [
            item.get("text", "").strip()
            if isinstance(item, dict) and item.get("type") == "text"
            else (item.strip() if isinstance(item, str) else "")
            for item in content
        ]
        result = " ".join(part for part in parts if part and not is_empty(part))
        return result or None
    return str(content).strip() if not is_empty(content) else None


def classify_message_type(message) -> tuple[str, str | None]:
    """将 LangChain 消息归类为展示类型并提取内容。"""
    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

    content = extract_content_string(getattr(message, "content", None))
    if isinstance(message, HumanMessage):
        if content and content.strip() == "Continue":
            return ("Control", content)
        return ("User", content)
    if isinstance(message, ToolMessage):
        return ("Data", content)
    if isinstance(message, AIMessage):
        return ("Agent", content)
    return ("System", content)


class AnalystWallTimeTracker:
    def __init__(self, plan: AnalystExecutionPlan):
        self.plan = plan
        self._started_at: dict[str, float] = {}
        self._wall_times: dict[str, float] = {}

    def mark_started(self, analyst_key: str, started_at: float | None = None) -> None:
        if analyst_key not in ANALYST_NODE_SPECS:
            raise ValueError(f"unknown analyst key: {analyst_key}")
        self._started_at.setdefault(analyst_key, monotonic() if started_at is None else started_at)

    def mark_completed(self, analyst_key: str, completed_at: float | None = None) -> None:
        if analyst_key not in ANALYST_NODE_SPECS:
            raise ValueError(f"unknown analyst key: {analyst_key}")
        if analyst_key in self._wall_times:
            return
        started_at = self._started_at.get(analyst_key)
        if started_at is None:
            return
        finished_at = monotonic() if completed_at is None else completed_at
        self._wall_times[analyst_key] = max(0.0, finished_at - started_at)

    def format_summary(self) -> str:
        parts = []
        for spec in self.plan.specs:
            duration = self._wall_times.get(spec.key)
            if duration is not None:
                label = spec.agent_node.removesuffix(" Analyst")
                parts.append(f"{label} {duration:.2f}s")
        if not parts:
            return "Analyst wall time: pending"
        return "Analyst wall time: " + " | ".join(parts)


def sync_analyst_tracker_from_chunk(tracker: AnalystWallTimeTracker, chunk: dict,
                                    now: float | None = None) -> None:
    """分析师同时启动；各自的报告落地时停止自己的计时。"""
    current_time = monotonic() if now is None else now
    for spec in tracker.plan.specs:
        tracker.mark_started(spec.key, started_at=current_time)
        if chunk.get(spec.report_key):
            tracker.mark_completed(spec.key, completed_at=current_time)
