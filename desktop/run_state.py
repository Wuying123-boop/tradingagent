"""一次运行的可视状态，以及窗口绘制它所用的团队布局。

状态本身是 ``cli.display.MessageBuffer``——终端实时视图填充的同一对象——
因此 agent 状态、消息或报告分节的含义与那里完全一致。只有团队分组
和状态的中文标签是窗口自己加的。
"""

from __future__ import annotations

from cli.display import MessageBuffer
from desktop.report_render import SECTION_TITLES

# 各团队按运行经过的顺序排列，并列出选中全部分析师时每个团队的 agent。
# 本次运行不包含的 agent 会被 ``teams_for`` 过滤掉。
TEAM_ORDER: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("分析师团队", ("Market Analyst", "Sentiment Analyst", "News Analyst", "Fundamentals Analyst",
                    "Quant Factor Analyst")),
    ("研究团队", ("Bull Researcher", "Bear Researcher", "Research Manager")),
    ("交易团队", ("Trader",)),
    ("风控团队", ("Aggressive Analyst", "Neutral Analyst", "Conservative Analyst")),
    ("组合管理", ("Portfolio Manager",)),
)

STATUS_LABELS = {
    "pending": "等待",
    "in_progress": "进行中",
    "completed": "完成",
    "error": "失败",
}


def new_buffer(analyst_keys) -> MessageBuffer:
    """为本次运行的分析师创建的缓冲，独立于 CLI 的单例。"""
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
    """本次运行将填充的报告分节及其窗口标题。"""
    return {
        section: SECTION_TITLES.get(section, section)
        for section in buffer.report_sections
    }
