"""Polymarket 预测市场供应商。

向新闻分析师提供前瞻性事件（美联储决议、衰退、选举、地缘政治、加密）
的市场隐含概率，作为新闻（发生了什么）与 FRED 宏观数据（现状如何）的
补充：即群体真正定价接下来会发生什么。

两个公开、免认证的接口：

- **Gamma API**（``https://gamma-api.polymarket.com``）：市场搜索与元数据，
  ``outcomePrices`` 是当前隐含概率；
- **Data API v2**（``https://data-api.polymarket.com/v2/prices-history``）：
  按 ``token_id`` + ``as_of`` 读取**点时间**历史赔率，因此历史分析日也能
  看到“当时市场定价的概率”，而不是直接扣留整类数据。
"""
import json
import logging
import math
from datetime import UTC, date, datetime, time, timedelta

import requests

from tradingagents.dataflows.date_window import is_historical

logger = logging.getLogger(__name__)

GAMMA_BASE = "https://gamma-api.polymarket.com"
PRICES_HISTORY_URL = "https://data-api.polymarket.com/v2/prices-history"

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
    """Gamma 把 ``outcomes``/``outcomePrices``/``clobTokenIds`` 编码为 JSON 字符串数组。"""
    if isinstance(value, list):
        return value
    try:
        return json.loads(value)
    except (json.JSONDecodeError, TypeError):
        return []


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _tokens(market: dict) -> list[str]:
    """市场 YES/NO 的 CLOB token id（与 ``outcomes`` 顺序一致）。"""
    return [str(item) for item in _parse_json_list(market.get("clobTokenIds"))]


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


def _open_at(market: dict, instant: datetime) -> bool:
    """该市场在 ``instant`` 时是否正在交易且可读价。"""
    start = _parse_dt(market.get("startDate") or market.get("createdAt"))
    end = _parse_dt(market.get("endDate"))
    if start is not None and start > instant:
        return False
    if end is not None and end <= instant:
        return False
    closed_at = _parse_dt(market.get("closedTime"))
    if market.get("closed") and closed_at is not None and closed_at <= instant:
        return False
    return bool(_tokens(market))


def _price_point(token: str, instant: datetime) -> tuple[float, datetime] | None:
    """该 token 在 ``instant`` 或之前最近一条观测的 (价格, 观测时间)。"""
    response = requests.get(
        PRICES_HISTORY_URL,
        params={"token_id": token, "as_of": int(instant.timestamp())},
        headers={"User-Agent": "TradingAgents/1.0"},
        timeout=REQUEST_TIMEOUT,
    )
    response.raise_for_status()
    rows = response.json().get("data") or []
    if not rows:
        return None
    row = rows[-1]
    return (
        float(row["price"]),
        datetime.fromtimestamp(int(row["timestamp"]), UTC),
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


def _search_markets(topic: str) -> list[dict]:
    data = _request("public-search", {"q": topic, "limit_per_type": 20})
    return [m for event in data.get("events", []) for m in event.get("markets", [])]


def _historical_report(topic: str, as_of_date: str, limit: int) -> str:
    """点时间报告：分析日当天仍在交易的市场，取当时的 YES 概率。"""
    as_of_day = date.fromisoformat(as_of_date)
    instant = datetime.combine(as_of_day, time(23, 59, 59), tzinfo=UTC)
    header = (
        f'## Polymarket prediction markets: "{topic}" (as of {as_of_date})\n'
        f"Point-in-time, market-implied probabilities for markets that were open "
        f"on {as_of_date}; the observation timestamp is shown per market. These "
        f"are the crowd's priced odds at that moment, not a forecast.\n\n"
    )
    try:
        markets = _search_markets(topic)
    except requests.RequestException as exc:
        logger.warning("Polymarket search failed for %r: %s", topic, exc)
        return (
            f"Polymarket data is currently unavailable (network error: {exc}). "
            f"Proceed without prediction-market signal for '{topic}'."
        )

    candidates = [market for market in markets if _open_at(market, instant)]
    candidates.sort(key=lambda market: market.get("volumeNum") or 0, reverse=True)
    if not candidates:
        return header + (
            f"No prediction markets were open on {as_of_date} for '{topic}'. "
            "Polymarket coverage is concentrated in macro, political, geopolitical, "
            "and crypto events; a specific equity may have none."
        )

    lines: list[str] = []
    for market in candidates:
        if len(lines) >= limit:
            break
        tokens = _tokens(market)
        if not tokens:
            continue
        try:
            point = _price_point(tokens[0], instant)
        except requests.RequestException as exc:
            logger.warning("Polymarket price history failed for %r: %s",
                           market.get("question"), exc)
            continue
        if point is None:
            continue
        try:
            previous = _price_point(tokens[0], instant - timedelta(days=7))
        except requests.RequestException:
            previous = None
        prob, observed = point
        outcomes = _parse_json_list(market.get("outcomes"))
        label = outcomes[0] if outcomes else "Yes"
        volume = market.get("volumeNum") or 0
        end_date = (market.get("endDate") or "")[:10]
        change = ""
        if previous is not None:
            change = f", 1-week {(prob - previous[0]) * 100:+.1f}pp"
        lines.append(
            f"- **{market.get('question')}** — {label} {_odds(prob)} "
            f"(observed {observed:%Y-%m-%d %H:%M}, ${volume:,.0f} volume, "
            f"resolves {end_date}{change})"
        )

    if not lines:
        return header + (
            f"Markets matched '{topic}' but none had a price observation at or "
            f"before {as_of_date}."
        )
    return header + "\n".join(lines) + "\n"


def _live_report(topic: str, limit: int) -> str:
    try:
        markets = _search_markets(topic)
    except requests.RequestException as e:
        logger.warning("Polymarket search failed for %r: %s", topic, e)
        return (
            f"Polymarket data is currently unavailable (network error: {e}). "
            f"Proceed without prediction-market signal for '{topic}'."
        )

    now = datetime.now(UTC)
    candidates = [m for m in markets if _is_forward_looking(m, now)]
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


def get_prediction_markets(topic: str, limit: int | None = None, as_of_date: str | None = None) -> str:
    """返回某事件主题的市场隐含概率。

    Args:
        topic: 事件关键词，如 "Fed rate cut"、"recession 2026"、
            "US election"，或板块/公司事件。
        limit: 最多返回的市场数（按成交额排序）；``None`` 使用
            DEFAULT_LIMIT。
        as_of_date: 分析日期。早于今天的日期会使用 Data API v2 的
            点时间历史赔率（分析日当天仍在交易的市场），而不是扣留数据。

    Returns:
        匹配题目的、成交最活跃的市场的 markdown 报告，
        每个市场带隐含概率、成交额、结算日期与近期（1 周）变动。
    """
    if limit is None:
        limit = DEFAULT_LIMIT
    if is_historical(as_of_date):
        return _historical_report(topic, str(as_of_date), limit)
    return _live_report(topic, limit)
