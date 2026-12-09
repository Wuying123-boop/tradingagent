"""产出结构化输出的 agent 所使用的 Pydantic schema。

框架的主要产物仍然是散文式的自然语言：agent 的推理文本既是用户在保存的
markdown 报告中读到的内容，也是下游 agent 读取的上下文。结构化输出只是
叠加在三个决策型 agent（研究经理、交易员、组合经理）之上，目的是：

- 让它们的输出在多次运行和不同供应商之间保持一致的章节标题
- 使用每家供应商原生的结构化输出模式（OpenAI/xAI 用 json_schema，
  Gemini 用 response_schema，Anthropic 用 tool-use）
- schema 的字段描述直接成为模型的输出指令，从而让 prompt 主体
  专注于上下文与评级刻度指引
- render 辅助函数把解析后的 Pydantic 实例还原成系统其余部分已经在
  消费的同一种 markdown 形态，使展示、记忆日志与保存的报告无需改动
"""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field, field_validator

# LLM 有时会在可选数值字段里写入占位字符串（"None"、"N/A" 等）而不是直接省略。
# 把这些强制转成 None，让结构化调用通过校验而不是报错（#1058）。
# Pydantic 仍会把真实数字字符串（"189.5"）解析为 float。
_NULLISH_FLOAT = {"", "none", "n/a", "na", "null", "nil", "-", "tbd", "unknown"}


def _coerce_optional_float(value):
    """在进入校验前，对 LLM 写入的可选数值字段做标准化。

    实践中会出现三种形态：把占位字符串（"None"、"N/A"）写在省略值的位置
    （#1058）；本该填价格却给了百分比（"15%", #1288）；以及带人类格式的
    价格（"$1,234.50"）。百分比无法还原成绝对价位——把 "15%" 当 15 用，
    会让一只 600 美元的股票的止损定在 15 美元——所以像占位符一样丢弃它，
    让单个坏字段置空，而不是让整份提案校验失败。带格式的价格则还原成数字。

    凡不是单个数字的内容同样丢弃。区间（"150-160"）或模糊表述（"around 150"）
    若放行，会到达 pydantic 校验并失败，导致整份决策被丢弃，
    连同价格一起丢掉模型本来写对的每个字段。
    """
    if not isinstance(value, str):
        return value
    text = value.strip()
    if text.lower() in _NULLISH_FLOAT or text.endswith("%"):
        return None
    cleaned = text.replace(",", "").lstrip("$€£¥").strip()
    try:
        return float(cleaned)
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# 共用的评级类型
# ---------------------------------------------------------------------------


class PortfolioRating(StrEnum):
    """研究经理与组合经理共用的 5 档评级。"""

    BUY = "Buy"
    OVERWEIGHT = "Overweight"
    HOLD = "Hold"
    UNDERWEIGHT = "Underweight"
    SELL = "Sell"


class TraderAction(StrEnum):
    """交易员使用的 3 档交易方向。

    交易员的职责是把研究经理的投资计划转化为具体的交易提案：
    这一轮应该执行买入、卖出，还是按兵不动。仓位规模以及更细的
    Overweight / Underweight 判断由后续的组合经理负责。
    """

    BUY = "Buy"
    HOLD = "Hold"
    SELL = "Sell"


# ---------------------------------------------------------------------------
# 研究经理
# ---------------------------------------------------------------------------


class ResearchPlan(BaseModel):
    """由研究经理产出的结构化投资计划。

    交接给交易员：recommendation 锁定方向性观点，rationale 说明多空辩论中
    哪一方的论点占了上风，strategic_actions 则把它翻译成交易员可以执行的
    具体指令。
    """

    recommendation: PortfolioRating = Field(
        description=(
            "投资建议。必须是 Buy / Overweight / Hold / Underweight / Sell 之一。"
            "冲突本身不构成选择 Hold 的理由：请押注更强的一方，"
            "并根据其胜出的明显程度决定仓位大小。只有在权衡之后证据仍然均衡、"
            "或过于单薄不足以支撑判断时，才选择 Hold。"
        ),
    )
    rationale: str = Field(
        description=(
            "以对话方式总结多空辩论双方的关键论点，最后说明哪些论点导向了这一建议。"
            "像对同事说话一样自然地表达。"
        ),
    )
    strategic_actions: str = Field(
        description=(
            "交易员实施该建议的具体步骤，包括相对于标准配置的仓位指引。"
            "研究团队看不到调用方的持仓；实际仓位由交易员和组合经理应用。"
        ),
    )


def render_research_plan(plan: ResearchPlan) -> str:
    """把 ResearchPlan 渲染成 markdown，用于存储以及交易员的 prompt 上下文。"""
    return "\n".join([
        f"**Recommendation**: {plan.recommendation.value}",
        "",
        f"**Rationale**: {plan.rationale}",
        "",
        f"**Strategic Actions**: {plan.strategic_actions}",
    ])


# ---------------------------------------------------------------------------
# 交易员
# ---------------------------------------------------------------------------


class TraderProposal(BaseModel):
    """由交易员产出的结构化交易提案。

    交易员阅读研究经理的投资计划与分析师报告，将其转化为具体的交易：
    采取什么操作、支撑该操作的推理，以及入场、止损与仓位的实际价位。
    """

    action: TraderAction = Field(
        description="交易方向。必须是 Buy / Hold / Sell 之一。",
    )
    reasoning: str = Field(
        description=(
            "支持该操作的理由，需锚定分析师报告与研究计划。两到四句话。"
        ),
    )
    entry_price: float | None = Field(
        default=None,
        description=(
            "可选的入场目标价，以标的计价货币的绝对数字表示（例如 189.5），"
            "绝不要用百分比或区间。如果你无法给出具体价位，请省略该字段。"
        ),
    )
    stop_loss: float | None = Field(
        default=None,
        description=(
            "可选的止损价，以标的计价货币的绝对价格表示（例如 172.0），"
            "绝不要用百分比。如果给出的是百分比距离，请换算成它对应的价位，否则省略。"
        ),
    )
    position_sizing: str | None = Field(
        default=None,
        description="可选的仓位指引，例如 '5% of portfolio'。",
    )

    @field_validator("entry_price", "stop_loss", mode="before")
    @classmethod
    def _nullish_float_to_none(cls, v):
        return _coerce_optional_float(v)


def render_trader_proposal(proposal: TraderProposal) -> str:
    """把 TraderProposal 渲染成 markdown。

    末尾的 ``FINAL TRANSACTION PROPOSAL: **BUY/HOLD/SELL**`` 一行被保留，
    以向后兼容分析师的停止信号文本以及任何用 grep 查找它的外部代码。
    """
    parts = [
        f"**Action**: {proposal.action.value}",
        "",
        f"**Reasoning**: {proposal.reasoning}",
    ]
    # 即使缺省也保留字段名，读者才能区分“交易员选择不给的价位”
    # 与“schema 从未要求的字段”。
    for label, value in (("Entry Price", proposal.entry_price),
                         ("Stop Loss", proposal.stop_loss),
                         ("Position Sizing", proposal.position_sizing)):
        parts.extend(["", f"**{label}**: {value if value is not None and value != '' else 'not provided'}"])
    parts.extend([
        "",
        f"FINAL TRANSACTION PROPOSAL: **{proposal.action.value.upper()}**",
    ])
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# 组合经理
# ---------------------------------------------------------------------------


class PortfolioDecision(BaseModel):
    """由组合经理产出的结构化输出。

    模型在主 LLM 调用中一次填满所有字段，无需单独的抽取环节。
    字段描述同时充当模型的输出指令，因此 prompt 主体只需传达上下文
    和评级刻度指引。
    """

    rating: PortfolioRating = Field(
        description=(
            "最终仓位评级。必须是 Buy / Overweight / Hold / Underweight / Sell 之一，"
            "基于分析师的辩论选定。冲突本身不构成选择 Hold 的理由："
            "请押注更强的一方，并根据其胜出的明显程度决定仓位大小。"
            "只有在权衡之后证据仍然均衡、或过于单薄不足以支撑判断时，才选择 Hold。"
        ),
    )
    executive_summary: str = Field(
        description=(
            "一份简洁的行动计划，覆盖入场策略、仓位规模、关键风险位与时间跨度。"
            "两到四句话。"
        ),
    )
    investment_thesis: str = Field(
        description=(
            "以分析师辩论中的具体证据为依据的详细推理。如果提示上下文中引用了"
            "过往教训，请将其纳入；否则仅依赖当前分析。"
        ),
    )
    price_target: float | None = Field(
        default=None,
        description="可选的目标价，以标的计价货币表示。",
    )
    time_horizon: str | None = Field(
        default=None,
        description="可选的建议持有期间，例如 '3-6 months'。",
    )

    @field_validator("price_target", mode="before")
    @classmethod
    def _nullish_float_to_none(cls, v):
        return _coerce_optional_float(v)


def render_pm_decision(decision: PortfolioDecision) -> str:
    """把 PortfolioDecision 渲染回系统其余部分期望的 markdown 形态。

    记忆日志、CLI 展示和保存的报告文件都读取这份 markdown，因此渲染输出
    保留下游解析器与报告写入器已经在处理的确切章节标题
    （``**Rating**``、``**Executive Summary**``、``**Investment Thesis**``）。
    """
    parts = [
        f"**Rating**: {decision.rating.value}",
        "",
        f"**Executive Summary**: {decision.executive_summary}",
        "",
        f"**Investment Thesis**: {decision.investment_thesis}",
    ]
    # 即使缺省也保留字段名：缺行会读成“没人要求的字段”，
    # 读者便无法区分“没有目标价”与“目标价未报告”。
    target = decision.price_target if decision.price_target is not None else "not provided"
    parts.extend(["", f"**Price Target**: {target}"])
    parts.extend(["", f"**Time Horizon**: {decision.time_horizon or 'not provided'}"])
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# 情绪分析师
# ---------------------------------------------------------------------------


class SentimentBand(StrEnum):
    """由情绪分析师产出的离散情绪方向。

    六档让信号细到足以指导行动，同时又足够少，
    使每家供应商都能从其 JSON 输出可靠地映射。
    """

    BULLISH = "Bullish"
    MILDLY_BULLISH = "Mildly Bullish"
    NEUTRAL = "Neutral"
    MIXED = "Mixed"
    MILDLY_BEARISH = "Mildly Bearish"
    BEARISH = "Bearish"


class SentimentReport(BaseModel):
    """由情绪分析师产出的结构化情绪报告。

    取代此前的自由散文输出，让下游消费者（仪表盘、审计日志、PDF 渲染器、
    其他 agent）可以直接读取 ``overall_band`` 与 ``overall_score``，
    而无需维护随每次模型发布而漂移的脆弱正则兜底。``narrative`` 保留
    丰富的逐源分析；``render_sentiment_report`` 在前面拼上确定性的头部，
    使保存的报告保持人类可读。
    """

    overall_band: SentimentBand = Field(
        description=(
            "整体情绪方向。必须是以下之一："
            "Bullish / Mildly Bullish / Neutral / Mixed / Mildly Bearish / Bearish。"
            "当各来源方向明显不同时用 Mixed。"
            "仅当所有来源都真正沉默或未明确表态时，才用 Neutral。"
        ),
    )
    overall_score: float = Field(
        ge=0.0,
        le=10.0,
        description=(
            "0–10 尺度上的情绪强度数值。"
            "0 = 极度看空，5 = 中性，10 = 极度看多。"
            "与 overall_band 保持一致的参考区间："
            "Bullish 约 6.5–10，Mildly Bullish 约 5.5–6.4，Neutral/Mixed 约 4.5–5.5，"
            "Mildly Bearish 约 3.5–4.4，Bearish 约 0–3.4。"
            "只有 0–10 的边界会被强制校验。"
        ),
    )
    confidence: Literal["low", "medium", "high"] = Field(
        description=(
            "基于数据质量与样本量的判断置信度。"
            "当一个或多个来源返回占位符、或数据点少于 5 条时用 'low'；"
            "数据存在但稀疏时用 'medium'；三个来源都返回实质数据时用 'high'。"
        ),
    )
    narrative: str = Field(
        description=(
            "完整的情绪报告，按顺序覆盖："
            "(1) 逐源分解与具体证据（引用消息数、比例、值得注意的帖子）；"
            "(2) 跨源背离与一致之处；"
            "(3) 主导叙事主题；"
            "(4) 数据揭示的催化剂与风险；"
            "(5) 一张 markdown 表格，汇总关键情绪信号、方向、来源与支撑证据。"
            "请保持信息量与实质内容：每一节都要用具体证据充分展开，"
            "让每个要点都为交易员增加新的信号。"
        ),
    )


def render_sentiment_report(report: SentimentReport) -> str:
    """把 SentimentReport 渲染成系统其余部分期望的 markdown 形态。

    结构化头部（档位 + 分数 + 置信度）被拼在叙述之前，
    使保存的报告既人类可读、又无需正则即可机器解析。
    """
    return "\n".join([
        f"**Overall Sentiment:** **{report.overall_band.value}** "
        f"(Score: {report.overall_score:.1f}/10)",
        f"**Confidence:** {report.confidence.capitalize()}",
        "",
        report.narrative,
    ])
