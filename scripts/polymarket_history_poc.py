"""Polymarket 历史赔率只读 POC。

验证官方 Data API v2 的点时间接口：

    GET https://data-api.polymarket.com/v2/prices-history
        ?token_id=<YES token>&as_of=<epoch>

对给定主题，先用 Gamma ``public-search`` 找到当时仍在交易的市场，
再取该市场 YES token 在分析日的隐含概率。不做任何写操作。

用法：
    python scripts/polymarket_history_poc.py --as-of 2026-06-01
    python scripts/polymarket_history_poc.py --as-of 2026-12-07 \
        --topics "Fed rate cut,recession,US election,Bitcoin"
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime, time, timedelta

import requests

GAMMA = "https://gamma-api.polymarket.com"
PRICES_HISTORY = "https://data-api.polymarket.com/v2/prices-history"
HEADERS = {"User-Agent": "TradingAgents-Polymarket-POC/1.0"}
TIMEOUT = 30


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _tokens(market: dict) -> list[str]:
    raw = market.get("clobTokenIds")
    if isinstance(raw, list):
        return [str(item) for item in raw]
    try:
        parsed = json.loads(raw or "[]")
    except (TypeError, ValueError):
        return []
    return [str(item) for item in parsed] if isinstance(parsed, list) else []


def _price_as_of(token: str, instant: datetime) -> dict | None:
    response = requests.get(
        PRICES_HISTORY,
        params={"token_id": token, "as_of": int(instant.timestamp())},
        headers=HEADERS,
        timeout=TIMEOUT,
    )
    response.raise_for_status()
    rows = response.json().get("data") or []
    return rows[-1] if rows else None


def _open_at(market: dict, as_of: datetime) -> bool:
    start = _parse_dt(market.get("startDate") or market.get("createdAt"))
    end = _parse_dt(market.get("endDate"))
    if start is not None and start > as_of:
        return False
    if end is not None and end <= as_of:
        return False
    closed_at = _parse_dt(market.get("closedTime"))
    if market.get("closed") and closed_at is not None and closed_at <= as_of:
        return False
    return bool(_tokens(market))


def _search(topic: str) -> list[dict]:
    response = requests.get(
        f"{GAMMA}/public-search",
        params={"q": topic, "limit_per_type": 20},
        headers=HEADERS,
        timeout=TIMEOUT,
    )
    response.raise_for_status()
    payload = response.json()
    return [market for event in payload.get("events", []) for market in event.get("markets", [])]


def run(topic: str, as_of: datetime, limit: int) -> None:
    print("=" * 90)
    print(f"主题：{topic}｜分析日：{as_of.date()}")
    try:
        markets = _search(topic)
    except requests.RequestException as exc:
        print(f"  搜索失败：{type(exc).__name__}: {exc}")
        return
    candidates = [market for market in markets if _open_at(market, as_of)]
    candidates.sort(key=lambda market: market.get("volumeNum") or 0, reverse=True)
    print(f"  搜索到 {len(markets)} 个市场，其中 {len(candidates)} 个在分析日仍在交易")
    if not candidates:
        return
    print(f"  {'市场':<58}{'Yes':>8}{'观测时间':>22}{'成交量':>14}")
    shown = 0
    for market in candidates:
        if shown >= limit:
            break
        token = _tokens(market)[0]
        try:
            row = _price_as_of(token, as_of)
        except requests.RequestException as exc:
            print(f"  {market.get('question', '')[:56]:<58} 取价失败：{exc}")
            continue
        if row is None:
            continue
        when = datetime.fromtimestamp(row["timestamp"], UTC).strftime("%Y-%m-%d %H:%M")
        question = (market.get("question") or "")[:56]
        print(
            f"  {question:<58}{float(row['price']) * 100:>7.2f}%{when:>22}"
            f"{float(market.get('volumeNum') or 0):>14,.0f}"
        )
        shown += 1
    if shown == 0:
        print("  没有可用的历史价格点（市场可能尚未产生交易）。")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", default="2026-06-01")
    parser.add_argument(
        "--topics",
        default="Fed rate cut,recession,US election,Bitcoin",
        help="逗号分隔的主题",
    )
    parser.add_argument("--limit", type=int, default=6)
    args = parser.parse_args()

    day = datetime.strptime(args.as_of, "%Y-%m-%d").date()
    as_of = datetime.combine(day, time(23, 59, 59), tzinfo=UTC)
    week_ago = as_of - timedelta(days=7)
    print(f"点时间截止：{as_of.isoformat()}（一周前：{week_ago.date()}）")
    for topic in [item.strip() for item in args.topics.split(",") if item.strip()]:
        run(topic, as_of, args.limit)


if __name__ == "__main__":
    main()
