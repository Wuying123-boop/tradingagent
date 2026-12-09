"""供应商无关的 OHLCV 整形：清洗数据帧、缓存它、拒绝陈旧或未来的行。

抓取本身仍然因供应商而异（Yahoo、东财），但每家供应商交给 graph 的数据帧
必须一致：``Date`` 归一化为无时区的本地日期、OHLCV 列为数值、
分析日之后的行全部剔除、为指标计算补齐价格缺口，以及在陈旧响应变成
“报价”之前将其拒绝。这些规则只存在这一处，两家供应商就不会跑偏。

函数名保持了它们原来位于 ``vendors/yahoo/ohlcv.py`` 时的名字，
以便现有调用方和测试仍从那个模块解析到它们。
"""

import logging
import os

import pandas as pd

from tradingagents.dataflows.config import get_config
from tradingagents.dataflows.errors import NoMarketDataError
from tradingagents.dataflows.files import replace_file

logger = logging.getLogger(__name__)

# 供应商最新 OHLCV 行早于请求日期这么多自然日，就当作陈旧。
# 宽到足以跨过长假周末，紧到能抓住 yfinance 偶尔返回的整年前数据帧（#1021）。
MAX_OHLCV_STALE_DAYS = 10

# 一份尚未覆盖到请求日期的当日缓存，可以继续复用多久才重新抓取（#1150）。
# 足够短，让盘中运行在今日收盘价发布后很快拿到它；也足够长，
# 让一个完全没有 K 线的日子（周末、假期）不会每次调用都触发下载。
OHLCV_CACHE_TTL_SECONDS = 900


def _ensure_date_column(data: pd.DataFrame) -> pd.DataFrame:
    """把日期列归一到 ``Date``。

    某些 yfinance 版本会让索引无名（于是 ``reset_index()`` 产出
    ``index``），或者对盘中数据用 ``Datetime``。重命名第一个类似日期的列，
    避免它在不叫 ``Date`` 时被指标静默丢掉。
    """
    if "Date" in data.columns:
        return data
    for candidate in ("index", "Datetime", "date"):
        if candidate in data.columns:
            return data.rename(columns={candidate: "Date"})
    return data


def _local_midnight(value) -> pd.Timestamp:
    """把单个时间戳化为无时区、归一化到零点的本地日期（或 NaT）。"""
    if pd.isna(value):
        return pd.NaT
    try:
        ts = pd.Timestamp(value)
    except (ValueError, TypeError):
        return pd.NaT
    if ts.tzinfo is not None:
        ts = ts.tz_localize(None)  # 去掉时区，保留本地壁钟日期
    return ts.normalize()


def _normalize_dates(dates) -> pd.Series:
    """解析为无时区、归一化到零点的日期，让带时区或盘中时间戳能正确地
    与无时区的 ``as_of_date`` 截止日比较（#1201）。

    逐个元素归一化：yfinance 五年的 K 线会跨过夏令时切换（而缓存 CSV
    会把偏移量当字符串来回读写），所以序列里可能带着混合的 UTC 偏移，
    而 ``pd.to_datetime`` 不加 ``utc=True`` 就无法统一——加了又会把
    非美国（正偏移）市场移到前一天。保留每根 K 线自己的本地日期，
    两个问题都能避免。
    """
    return pd.to_datetime(pd.Series(dates).map(_local_midnight))


def _clean_dataframe(data: pd.DataFrame) -> pd.DataFrame:
    """为 stockstats 归一化股票数据帧：解析/归一化日期，并把价格转为数值
    （无效的置为 NaN）。丢弃不完整的行和补齐缺口留给 ``_fill_price_gaps``，
    以便调用方先检查区间内最新的 K 线（#1201）。"""
    data = _ensure_date_column(data)
    data["Date"] = _normalize_dates(data["Date"])
    data = data.dropna(subset=["Date"]).copy()

    price_cols = [c for c in ["Open", "High", "Low", "Close", "Volume"] if c in data.columns]
    data[price_cols] = data[price_cols].apply(pd.to_numeric, errors="coerce")
    return data


def _fill_price_gaps(data: pd.DataFrame) -> pd.DataFrame:
    """丢弃没有收盘价的行，并向前/向后补齐其余价格缺口，
    让指标在连续序列上计算。"""
    price_cols = [c for c in ["Open", "High", "Low", "Close", "Volume"] if c in data.columns]
    # copy() 以便安全地写入一个已过滤（切片）的输入，而不是通过视图写。
    data = data.dropna(subset=["Close"]).copy()
    data[price_cols] = data[price_cols].ffill().bfill()
    return data


def _coerce_ohlcv_dates(data: pd.DataFrame) -> pd.Series:
    """从 OHLCV 数据帧中返回解析后的日期，无论 Date 是列还是索引。"""
    if "Date" in data.columns:
        return pd.to_datetime(data["Date"], errors="coerce").dropna()
    # yfinance 把日期放在索引里（一个 DatetimeIndex，有时无名）。
    if isinstance(data.index, pd.DatetimeIndex):
        return pd.Series(pd.to_datetime(data.index, errors="coerce")).dropna()
    # 兜底：把索引暴露出来，再找任何类似日期的列。
    df = data.reset_index()
    for col in ("Date", "Datetime", "date", "index"):
        if col in df.columns:
            parsed = pd.to_datetime(df[col], errors="coerce").dropna()
            if not parsed.empty:
                return parsed
    return pd.Series(dtype="datetime64[ns]")


def _assert_ohlcv_not_stale(
    data: pd.DataFrame,
    as_of_date: str,
    symbol: str,
    canonical: str | None = None,
    *,
    max_stale_days: int = MAX_OHLCV_STALE_DAYS,
) -> None:
    """拒绝最新一行远早于 as_of_date 的 OHLCV。

    抛 NoMarketDataError（带陈旧专属的 detail），让路由把它当作普通的
    “这家供应商没有可用数据”——试下一家，然后发出一个明确的不可用信号。
    空数据帧交给调用方现有的无数据处理；这里只防住那种真正危险的情形：
    行存在但已陈旧（供应商返回一年前的数据帧，否则会把错价格喂给 agent，#1021）。
    """
    if data is None or data.empty:
        return
    requested = pd.to_datetime(as_of_date, errors="coerce")
    if pd.isna(requested):
        return
    requested = requested.normalize()
    dates = _coerce_ohlcv_dates(data)
    if dates.empty:
        return
    latest = dates.max().normalize()
    stale_days = (requested - latest).days
    if stale_days > max_stale_days:
        raise NoMarketDataError(
            symbol,
            canonical,
            f"latest row is {latest.date()}, {stale_days} days before the "
            f"requested {requested.date()} (stale) — refusing to use it",
        )


def _cache_is_fresh(data_file, as_of_dt, now) -> bool:
    """该代码的缓存下载能不能服务本次请求。

    文件保存的是写入当天那次下载，所以它只能服务那一天。当日请求还会在文件
    超过 TTL 后重新抓取：Yahoo 在盘中会发布一根未完成的日 K，其 ``Close``
    不是收盘价，而仅看行数据无法把它与最终收盘区分开（#1150）。
    """
    written = pd.Timestamp.fromtimestamp(os.path.getmtime(data_file))
    if written.date() != now.date():
        return False
    return as_of_dt.date() < now.date() or (now - written).total_seconds() <= OHLCV_CACHE_TTL_SECONDS


def read_cached_frame(data_file: str, as_of_dt, now) -> pd.DataFrame | None:
    """还能服务本次请求的缓存数据帧，否则 None。"""
    if not os.path.exists(data_file):
        return None
    cached = pd.read_csv(data_file, on_bad_lines="skip", encoding="utf-8")
    if cached.empty or "Close" not in cached.columns:
        return None
    if not _cache_is_fresh(data_file, as_of_dt, now):
        return None
    return cached


def write_cached_frame(data_file: str, frame: pd.DataFrame) -> None:
    """原子地缓存一个已抓取的数据帧；绝不持久化空数据帧。"""
    replace_file(data_file, lambda temp: frame.to_csv(temp, index=False, encoding="utf-8"))


def cache_path(suffix: str, symbol: str) -> str:
    """``<data_cache_dir>/<safe symbol>-<suffix>.csv``，并创建目录。

    ``symbol`` 必须已经可以安全用作路径组成部分；
    调用方会先把规范代码通过 ``safe_ticker_component`` 处理。
    """
    from tradingagents.dataflows.symbols import safe_ticker_component

    config = get_config()
    os.makedirs(config["data_cache_dir"], exist_ok=True)
    return os.path.join(config["data_cache_dir"], f"{safe_ticker_component(symbol)}-{suffix}.csv")


def finalize_frame(
    data: pd.DataFrame,
    symbol: str,
    canonical: str,
    as_of_date: str,
    *,
    fill_gaps: bool = True,
) -> pd.DataFrame:
    """对已抓取的数据帧应用共用的点时间规则。

    清洗它、丢弃 ``as_of_date`` 之后的行、丢弃未完成的末根 K 线
    （没有收盘价的那根）、为指标补齐缺口，并拒绝陈旧结果。
    这是每家供应商的加载函数都会以它结尾的尾巴，因此 graph 看到的数据帧
    不取决于哪家供应商提供的。
    """
    as_of_dt = pd.to_datetime(as_of_date).normalize()
    data = _clean_dataframe(data)
    data = data[data["Date"] <= as_of_dt]

    # 一根没有收盘价的最新 K 线是尚未结束的交易时段，不是该代码没数据。
    # 下面的 _fill_price_gaps 会丢掉它（区间中部同理），所以数据帧止于
    # 最后一根已完成的 K 线；只有整个区间都无收盘价才算没数据
    # （#1201, #1289）。
    if not data.empty and pd.isna(data["Close"].iloc[-1]):
        settled = data["Close"].notna().to_numpy().nonzero()[0]
        if settled.size == 0:
            raise NoMarketDataError(
                symbol, canonical, "no bar in range has a closing price"
            )
        logger.warning(
            "%s: %d trailing bar(s) through %s have no closing price; using %s "
            "as the latest close.", canonical, len(data) - settled[-1] - 1,
            data["Date"].iloc[-1].date(), data["Date"].iloc[settled[-1]].date(),
        )

    # 指标需要连续序列，所以缺口向前补齐。而直接报告数字本身的调用方
    # 要求数据帧保持报告时的原样：补过的格子是上一交易时段的价格
    # 挂在了本交易时段的日期下。
    data = _fill_price_gaps(data) if fill_gaps else data.dropna(subset=["Close"]).copy()

    _assert_ohlcv_not_stale(data, as_of_date, symbol, canonical)
    return data
