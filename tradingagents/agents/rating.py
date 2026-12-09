"""共用的 5 档评级词汇表与一个确定性的启发式解析器。

同一个五档刻度（Buy、Overweight、Hold、Underweight、Sell）被以下各方使用：
- 研究经理（投资计划建议）
- 组合经理（最终仓位决策；它的自由文本兜底在此读取）
- 记忆日志（每条决策条目旁保存的评级标签）

集中在这里可以避免各处调用点之间出现漂移。

``extract_rating`` 找不到评级时返回 ``None``，所有调用方都会把它转成
``REVIEW`` 而不是可交易的仓位：没人读得懂的决策不是 Hold，
把 Hold 记在它的位置，下次运行会把它当作一个从未做出的结论引述（#1170）。
"""

from __future__ import annotations

import re
import unicodedata

# 规范的有序 5 档刻度（从最看多到最看空）。
RATINGS_5_TIER: tuple[str, ...] = (
    "Buy", "Overweight", "Hold", "Underweight", "Sell",
)

# 模型的决策没有可识别评级时发出的信号。它不是可交易仓位：它标记的是
# 需要人工处理/重跑的产出，而不是静默降级成 Hold。把该信号映射到 5 档
# 枚举的调用方（如 ``PortfolioRating(signal)``）应先以 ``is_review`` 守卫。
RATING_REVIEW = "REVIEW"

_RATING_SET = {r.lower() for r in RATINGS_5_TIER}

# 匹配 "Rating: X" / "rating - X" / "Rating — **X**"——容忍 markdown
# 加粗包裹以及模型用做分隔符的任何破折号或冒号。"rating" 必须是一个词的
# 开头，所以 "Operating margin: Sell-side" 不会被当成标签。
_RATING_LABEL_RE = re.compile(r"(?<![a-z])rating\b[^:\-\u2010-\u2015]*[:\-\u2010-\u2015][\s*]*(\w+)",
                              re.IGNORECASE)

# 决策自己的评级行，形状是组合经理被要求用作开头的（"- **Rating**: X"、
# "**Final Rating**: X"、"## Our rating - X"）：可选列表标记、强调和标题
# 符号，以及 "rating" 之前只允许命名该决策本身的词。
# "Consensus rating: Buy" 或 "Trader's rating: Buy" 是别人的评级。
_OWN_QUALIFIER = r"(?:(?:final|our|overall|my|recommended|updated|revised|new|current)\s+)*"
_RATING_LINE_RE = re.compile(
    r"\s*(?P<item>(?:[-+*\u2022]|\d+[.)])\s+)?[\s*_#]*" + _OWN_QUALIFIER
    + r"rating[^\w:\-\u2010-\u2015]*[:\-\u2010-\u2015][\s*]*(?P<value>\w+)",
    re.IGNORECASE,
)

# 呈现刻度本身而非决策的行（"Rating Scale: Buy, ..."）。
_RATING_SCALE_RE = re.compile(r"rating\s*(scale|options|legend)", re.IGNORECASE)

def extract_rating(text: str) -> str | None:
    """从标签中提取 5 档评级；没有则返回 ``None``。

    在 NFKC 归一化后的文本中读取显式的 "Rating: X" 标签（容忍 markdown
    加粗），所以全角标点如 ``Rating：Overweight`` 与 ASCII 一样能匹配：
    先看决策开头的评级行，否则看它自己的评级行，再不行则看所有标签，
    前提是它们一致。
    """
    if not text:
        return None
    norm = unicodedata.normalize("NFKC", text)

    # 决策被要求以评级开头，所以开头（跳过标题后）符合该形状的第一行就是
    # 结论。该位置的列表项也可能是一句引语，引出一串别家的评级，所以它
    # 与决策的其他评级行一起计数（那些行不包括列表项）；再不行则所有标签
    # 计数。无论哪种，它们必须一致：彼此不同的评级、又没有标示哪个才是结论，
    # 就不算结论（#1170）。呈现刻度本身的行是模型复读的图例，不是结论。
    lines = [line for line in norm.splitlines() if line.strip() and not _RATING_SCALE_RE.search(line)]
    first = next((line for line in lines if not line.lstrip().startswith("#")
                  or _RATING_LINE_RE.match(line)), "")
    m = _RATING_LINE_RE.match(first)
    opening = m if m and m.group("value").lower() in _RATING_SET else None
    if opening and not opening.group("item"):
        return opening.group("value").capitalize()

    own = [opening.group("value").capitalize()] if opening else []
    labels = []
    for line in lines:
        m = _RATING_LINE_RE.match(line)
        if m and not m.group("item") and m.group("value").lower() in _RATING_SET:
            own.append(m.group("value").capitalize())
        labels += [v.capitalize() for v in _RATING_LABEL_RE.findall(line) if v.lower() in _RATING_SET]
    # 没有标签就没有可读的结论：正文里的一个评级词可能是文章正要反驳的
    # （“not a Sell”），读它等于报告一个没人做出的方向。
    found = own or labels
    return found[0] if found and len(set(found)) == 1 else None


def parse_rating(text: str, default: str = RATING_REVIEW) -> str:
    """提取 5 档评级；决策没有评级时返回 ``REVIEW``。

    适用于每个决策都需要字符串的调用方，如记忆日志的条目标签。
    默认值是 review 哨兵，绝不是可交易评级。
    """
    rating = extract_rating(text)
    return rating if rating is not None else default


def run_rating(final_state: dict) -> str:
    """一次已完成运行的评级：优先组合经理自己给出的，否则从其决策中读取。

    兜底服务于没有 ``final_rating`` 的 state，例如旧版本完成、
    检查点原样交回的运行。
    """
    return final_state.get("final_rating") or parse_rating(final_state.get("final_trade_decision", ""))


def is_review(signal: str) -> bool:
    """判断信号是否为不可交易的 REVIEW 哨兵（#1170）。"""
    return signal == RATING_REVIEW
