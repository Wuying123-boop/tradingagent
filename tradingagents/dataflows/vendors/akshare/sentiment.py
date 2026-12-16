"""东财关注度数据：A 股千股千评与港股人气榜。

这些是“注意力”指标，不是方向性情绪：A 股的用户关注指数与机构参与度带
交易日期，可用于历史窗口；港股人气榜只有实时快照，因此历史运行不注入。
"""

from __future__ import annotations

import logging

import pandas as pd

from tradingagents.dataflows.cn_market import cn_listing
from tradingagents.dataflows.date_window import is_historical

from .common import call, cell, import_akshare, markdown_table, to_date

logger = logging.getLogger(__name__)

_MAX_ROWS = 20


def _dated(frame: pd.DataFrame, date_column: str) -> pd.DataFrame | None:
    if frame is None or frame.empty or date_column not in frame.columns:
        return None
    work = frame.copy()
    work["_date"] = work[date_column].map(to_date)
    return work[work["_date"].notna()]


def _a_share_block(ak, code: str, as_of_date: str | None) -> str:
    focus = call(
        "user attention",
        ak.stock_comment_detail_scrd_focus_em,
        symbol=code,
    )
    institutional = call(
        "institutional participation",
        ak.stock_comment_detail_zlkp_jgcyd_em,
        symbol=code,
    )

    focus = _dated(focus, "交易日")
    institutional = _dated(institutional, "交易日")
    if focus is None and institutional is None:
        return ""

    frames = []
    if focus is not None:
        frames.append(focus[["_date", "用户关注指数"]])
    if institutional is not None:
        frames.append(institutional[["_date", "机构参与度"]])
    merged = frames[0]
    for frame in frames[1:]:
        merged = merged.merge(frame, on="_date", how="outer")
    merged = merged.sort_values("_date")

    as_of = to_date(as_of_date)
    if as_of is not None:
        merged = merged[merged["_date"] <= as_of]
    if merged.empty:
        return ""
    merged = merged.tail(_MAX_ROWS)

    headers = ["Date", *[column for column in merged.columns if column != "_date"]]
    rows = [
        [row["_date"].isoformat(), *(cell(row[column]) for column in headers[1:])]
        for _, row in merged.iterrows()
    ]
    latest = rows[-1]
    latest_text = " | ".join(
        f"{header}={value}" for header, value in zip(headers[1:], latest[1:], strict=False)
    )
    return (
        "## Eastmoney attention (A-share)\n"
        "- Source: Eastmoney 千股千评（用户关注指数 / 机构参与度）\n"
        f"- Latest ({latest[0]}): {latest_text}\n"
        "- Attention and institutional participation are positioning context, "
        "not directional sentiment.\n\n"
        + markdown_table(headers, rows)
    )


def _hk_block(ak, code: str) -> str:
    frame = call(
        "HK hot rank",
        ak.stock_hk_hot_rank_latest_em,
        symbol=code,
    )
    if frame is None or frame.empty or not {"item", "value"} <= set(frame.columns):
        return ""
    data = {str(key): value for key, value in zip(frame["item"], frame["value"], strict=False)}
    rank = data.get("rank")
    total = data.get("marketAllCount")
    change = data.get("rankChange")
    observed = data.get("calcTime")
    if rank is None:
        return ""
    lines = [
        "## Eastmoney HK popularity (live)",
        f"- Popularity rank: #{rank} of {total} (change {change})",
        f"- Observed: {observed}",
        "- A popularity rank measures retail attention, not direction.",
    ]
    return "\n".join(lines) + "\n"


def get_attention_block(ticker: str, as_of_date: str | None = None) -> str:
    """A 股/港股的东财关注度块；无可用的点时返回空字符串。"""
    listing = cn_listing(ticker)
    if listing is None:
        return ""
    exchange, code = listing
    try:
        ak = import_akshare()
        if exchange == "hk":
            if is_historical(as_of_date):
                # 人气榜只有实时快照，历史运行不能注入，避免未来信息。
                return ""
            return _hk_block(ak, code)
        return _a_share_block(ak, code, as_of_date)
    except Exception as exc:
        logger.warning("Eastmoney attention unavailable for %s: %s", ticker, exc)
        return ""
