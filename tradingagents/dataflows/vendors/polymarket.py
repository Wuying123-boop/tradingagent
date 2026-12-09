"""Polymarket 预测市场供应商。

向新闻分析师提供前瞻性事件（美联储决议、衰退、选举、地缘政治、加密）
的实时市场隐含概率，作为新闻（发生了什么）和 FRED 宏观数据（现状如何）
的补充：即群体真正定价接下来会发生什么。

使用 Polymarket 公开的 Gamma API（https://gamma-api.polymarket.com）——
无需 key、无需认证。每个市场的 ``outcomePrices`` 就是其结果的隐含概率
（"Yes" 为 0.76 表示市场定价 76% 的概率）。
"""
import json
import logging
import math
from datetime import UTC, datetime

import requests

from tradingagents.dataflows.date_window import is_historical

logger = logging.getLogger(__name__)

GAMMA_BASE = "https://gamma-api.polymarket.com"

# 网络超时（秒），与其他供应商保持一致。
REQUEST_TIMEOUT = 30

# 默认返回的市场数量，按成交额排序。
DEFAULT_LIMIT = 6


def _request(path: str, params: dict) -> dict:
    response = requests.get(
        f"{GAMMA_BASE}/{path}", params=params, timeout=REQUEST_TIMEOUT
    )
    response.raise_for_status()
    return response.json()


def _parse_json_list(value) -> list:
    """Gamma 把 ``outcomes``/``outcomePrices`` 编码为 JSON 字符串数组。"""
    if isinstance(value, list):
        return value
    try:
        return json.loads(value)
    except (json.JSONDecodeError, TypeError):
        return []


def _is_forward_looking(market: dict, now: datetime) -> bool:
    """只保留在未来结算的开放市场。

    ``closed`` 才是可靠的了结标记（``active`` 对已结算市场仍保持 True），
    而过期的 ``endDate`` 意味着事件已了结——无论哪种都不是前瞻性信号。
    """
    if market.get("closed"):
        return False
    end_date = market.get("endDate")
    if end_date:
        try:
            if datetime.fromisoformat(end_date.replace("Z", "+00:00")) < now:
                return False
        except ValueError:
            pass
    return bool(_parse_json_list(market.get("outcomePrices"))) and bool(
        _parse_json_list(market.get("outcomes"))
    )


def _odds(prob: float) -> str:
    """把概率表示为百分比；距 0 或 100 不到 1% 时保留该距离的两位有效数字，
    这样 0.05% 不会变成 0%，99.95% 不会变成 100%。"""
    def decimals(distance: float) -> int:
        return 1 - math.floor(math.log10(distance))

    if 0 < prob < 0.01:
        percent = prob * 100
        return f"{percent:.{decimals(percent)}f}".rstrip("0").rstrip(".") + "%"
    if 0.99 < prob < 1:
        distance = (1 - prob) * 100
        return f"{100 - distance:.{decimals(distance)}f}".rstrip("0").rstrip(".") + "%"
    return f"{prob:.0%}"


def get_prediction_markets(topic: str, limit: int | None = None, as_of_date: str | None = None) -> str:
    """返回某事件主题的实时预测市场概率。

    Args:
        topic: 事件关键词，如 "Fed rate cut"、"recession 2026"、
            "US election"，或板块/公司事件。
        limit: 最多返回的市场数（按成交额排序）；``None`` 使用
            DEFAULT_LIMIT。
        as_of_date: 分析日期。Polymarket 只提供实时赔率，所以早于今天的
            日期会扣留这些数据。

    Returns:
        匹配合题目的、成交最活跃的开放市场的 markdown 报告，
        每个市场带隐含概率、成交额、结算日期和近期（1 周）变动。
    """
    if is_historical(as_of_date):
        return (
            f"Prediction-market odds are withheld for {as_of_date}. Polymarket serves "
            f"only live odds on open markets, with no historical vintage, so serving "
            f"them would put post-decision information into a {as_of_date} analysis."
        )
    if limit is None:
        limit = DEFAULT_LIMIT

    try:
        data = _request("public-search", {"q": topic, "limit_per_type": 20})
    except requests.RequestException as e:
        logger.warning("Polymarket search failed for %r: %s", topic, e)
        return (
            f"Polymarket data is currently unavailable (network error: {e}). "
            f"Proceed without prediction-market signal for '{topic}'."
        )

    now = datetime.now(UTC)
    candidates = [
        m
        for event in data.get("events", [])
        for m in event.get("markets", [])
        if _is_forward_looking(m, now)
    ]
    candidates.sort(key=lambda m: m.get("volumeNum") or 0, reverse=True)

    header = (
        f'## Polymarket prediction markets: "{topic}"\n'
        f"Live, market-implied probabilities (higher traded volume = deeper, "
        f"more reliable). A probability is the crowd's priced odds of the event, "
        f"not a forecast you should take as certain.\n\n"
    )

    if not candidates:
        return header + (
            f"No open prediction markets matched '{topic}'. Polymarket coverage "
            f"is concentrated in macro, political, geopolitical, and crypto "
            f"events; a specific equity may have none."
        )

    lines = []
    for m in candidates[:limit]:
        prices = _parse_json_list(m.get("outcomePrices"))
        outcomes = _parse_json_list(m.get("outcomes"))
        try:
            prob = float(prices[0])
        except (ValueError, IndexError):
            continue
        label = outcomes[0] if outcomes else "Yes"
        volume = m.get("volumeNum") or 0
        end_date = (m.get("endDate") or "")[:10]
        wk = m.get("oneWeekPriceChange")
        wk_str = (
            f", 1-week {wk * 100:+.1f}pp"
            if isinstance(wk, (int, float)) and wk
            else ""
        )
        lines.append(
            f"- **{m.get('question')}** — {label} {_odds(prob)} "
            f"(${volume:,.0f} volume, resolves {end_date}{wk_str})"
        )

    return header + "\n".join(lines) + "\n"
