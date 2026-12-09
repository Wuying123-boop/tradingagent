"""AKShare 供应商的共用基础设施。

AKShare 是可选依赖，也是对东财等国内站点的抓取封装，所以采用懒加载（项目其余部分
在不安装它时仍能安装并运行），且每次调用都包了一层：它抓取的某个站点
出问题必须降级到路由的供应商回退路径，绝不让运行崩溃。
"""

from __future__ import annotations

import calendar
import re
from datetime import date, datetime

import pandas as pd

from tradingagents.dataflows.cn_market import cn_listing
from tradingagents.dataflows.errors import VendorNotConfiguredError, VendorUnavailableError
from tradingagents.dataflows.symbols import normalize_symbol

_CN_MONTH = re.compile(r"(\d{4})\s*年\s*(\d{1,2})\s*月")
_CN_QUARTER_RANGE = re.compile(r"(\d{4})\s*年\s*第\s*(\d)\s*[-—~至]\s*(\d)\s*季度")
_CN_QUARTER = re.compile(r"(\d{4})\s*年\s*第\s*(\d)\s*季度")
_LATIN_QUARTER = re.compile(r"(\d{4})\s*[Qq]\s*(\d)")
_YYYYMM = re.compile(r"^(\d{4})(\d{2})$")


def import_akshare():
    """返回 ``akshare`` 模块；未安装时抛 VendorNotConfiguredError。"""
    try:
        import akshare as ak
    except ImportError as exc:
        raise VendorNotConfiguredError(
            "AKShare is not installed. Install it with "
            '`pip install "tradingagents[cn]"` (or `pip install akshare`).'
        ) from exc
    return ak


def call(description: str, func, *args, **kwargs):
    """执行一次 AKShare 调用，任何失败都映射为 VendorUnavailableError。"""
    try:
        return func(*args, **kwargs)
    except VendorNotConfiguredError:
        raise
    except Exception as exc:
        raise VendorUnavailableError(
            f"AKShare {description} failed: {type(exc).__name__}: {exc}"
        ) from exc


def a_share_listing(ticker: str, what: str = "filings") -> tuple[str, str, str]:
    """A 股 ticker 返回 ``(canonical, exchange, code)``。

    AKShare 封装的东财报表端点接受 ``SH600519`` 形式的代码且只覆盖 A 股，
    所以港股或美股 ticker 在此报告自己未配置，由路由降级到 Yahoo / SEC EDGAR。
    """
    canonical = normalize_symbol(ticker)
    listing = cn_listing(canonical)
    if listing is None or listing[0] not in ("sh", "sz"):
        raise VendorNotConfiguredError(
            f"AKShare {what} cover A-share listings only, not {canonical!r}"
        )
    exchange, code = listing
    return canonical, exchange, code


def em_symbol(exchange: str, code: str) -> str:
    """东财的报表代码：``SH600519`` / ``SZ000001``。"""
    return f"{exchange.upper()}{code}"


def to_date(value) -> date | None:
    """从供应商单元格（date/Timestamp 或 ISO 文本）解析日期，否则 None。"""
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if not text or text.lower() in ("nan", "nat", "none"):
        return None
    for fmt, head in (("%Y-%m-%d", text[:10]), ("%Y/%m/%d", text[:10]), ("%Y%m%d", text[:8])):
        try:
            return datetime.strptime(head, fmt).date()
        except ValueError:
            continue
    return None


def _month_end(year: int, month: int) -> date | None:
    if not 1 <= month <= 12:
        return None
    return date(year, month, calendar.monthrange(year, month)[1])


def period_end(value) -> date | None:
    """标签所指报告期的期末日期。

    处理中文信息源的几种写法：``2026年10月份``（月份）、
    ``2026年第1-3季度``（累计季度区间 → Q3）、``2026年第3季度``、
    ``2026Q3``、``202401`` 以及普通日期。
    """
    if isinstance(value, (date, datetime)):
        return to_date(value)
    text = str(value or "").strip()
    if not text:
        return None

    match = (
        _CN_QUARTER_RANGE.search(text)
        or _CN_QUARTER.search(text)
        or _LATIN_QUARTER.search(text)
    )
    if match:
        year = int(match.group(1))
        quarter = int(match.group(match.lastindex))
        return _month_end(year, quarter * 3)

    match = _CN_MONTH.search(text)
    if match:
        return _month_end(int(match.group(1)), int(match.group(2)))

    match = _YYYYMM.match(text)
    if match:
        return _month_end(int(match.group(1)), int(match.group(2)))

    return to_date(text)


def cell(value) -> str:
    """单个表格单元格：缺失值留空，数字加千分位。"""
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):
        pass
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, int):
        return f"{value:,}"
    if isinstance(value, float):
        return f"{value:,.2f}".rstrip("0").rstrip(".") if abs(value) >= 1 else f"{value:.4g}"
    return str(value).strip().replace("|", "\\|")


def markdown_table(headers: list[str], rows: list[list[str]]) -> str:
    """用已字符串化的单元格拼出 GitHub 风格的 markdown 表格。"""
    head = "| " + " | ".join(headers) + " |"
    rule = "| " + " | ".join("---" for _ in headers) + " |"
    body = ["| " + " | ".join(row) + " |" for row in rows]
    return "\n".join([head, rule, *body])
