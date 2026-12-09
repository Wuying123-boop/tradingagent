"""FRED（美联储经济数据）宏观供应商。

从圣路易斯联储的免费 API 获取宏观经济时间序列——政策利率、国债收益率、通胀、
就业、增长——供新闻分析师用真实数字而非仅凭标题来支撑宏观评论。

免费 API key（https://fred.stlouisfed.org/docs/api/api_key.html）从
``FRED_API_KEY`` 读取；未设置时该供应商抛 ``FredNotConfiguredError``，
让路由层把它当作“不可用”，而不是直接崩溃。
"""
import logging
import os
from datetime import datetime, timedelta

import pytz

from tradingagents.dataflows.errors import VendorNotConfiguredError
from tradingagents.dataflows.net import get_scrubbed

logger = logging.getLogger(__name__)

FRED_API_BASE = "https://api.stlouisfed.org/fred"

# FRED 的实时时钟运行在美国中部时间（圣路易斯联储）。对它自己“今天”之后的
# realtime 日期它会返回 400，所以版本钉被钳制到这个日期，而不是调用方的
# 本地日期（#1275）。pytz（已是依赖）自带 tz 数据库，
# 因此系统缺少 tzdata 时也能工作。
FRED_TZ = pytz.timezone("America/Chicago")

# 网络超时（秒），避免卡住的请求拖住 agent，与 Alpha Vantage 客户端一致。
REQUEST_TIMEOUT = 30

# 调用方未指定时的默认回溯窗口。一年能覆盖多数月度/季度序列的趋势
# 和同比基数。
DEFAULT_LOOKBACK_DAYS = 365

# 渲染表格的行数上限：对决策而言近期值最重要，否则长窗口内的日频序列
# （收益率、VIX）会淹没上下文。
MAX_ROWS = 40

# 精选的易读别名 -> FRED 序列 ID。未列出的输入按原始 FRED 序列 ID 原样使用，
# 所以高级用户永远不会被这份清单限制。
MACRO_SERIES = {
    # 政策利率与国债收益率
    "fed_funds_rate": "FEDFUNDS",
    "federal_funds_rate": "FEDFUNDS",
    "fed_funds": "FEDFUNDS",
    "2y_treasury": "DGS2",
    "10y_treasury": "DGS10",
    "30y_treasury": "DGS30",
    "10y_2y_spread": "T10Y2Y",
    "yield_curve": "T10Y2Y",
    # 通胀
    "cpi": "CPIAUCSL",
    "core_cpi": "CPILFESL",
    "pce": "PCEPI",
    "core_pce": "PCEPILFE",
    "inflation_expectations": "T10YIE",
    # 增长与产出
    "real_gdp": "GDPC1",
    "gdp": "GDP",
    "industrial_production": "INDPRO",
    # 就业
    "unemployment_rate": "UNRATE",
    "unemployment": "UNRATE",
    "nonfarm_payrolls": "PAYEMS",
    "payrolls": "PAYEMS",
    "initial_claims": "ICSA",
    # 货币与市场
    "m2": "M2SL",
    "money_supply": "M2SL",
    "vix": "VIXCLS",
    "dollar_index": "DTWEXBGS",
    # 情绪与房地产
    "consumer_sentiment": "UMCSENT",
    "housing_starts": "HOUST",
    "retail_sales": "RSAFS",
    # 欧元区（服务 Euronext .PA 等非美股代码）：FRED 镜像了 ECB 政策利率、
    # Eurostat HICP 与 GDP、OECD 长期政府收益率，所以同样的版本钉
    # 让欧元区数据也保持点时间性。
    "ecb_deposit_rate": "ECBDFR",
    "ecb_main_refi_rate": "ECBMRRFR",
    "euro_hicp": "CP0000EZ19M086NEST",
    "euro_core_hicp": "00XEFDEZ19M086NEST",
    "euro_real_gdp": "CLVMNACSCAB1GQEA19",
    "germany_10y": "IRLTLT01DEM156N",
    "france_10y": "IRLTLT01FRM156N",
    "eur_usd": "DEXUSEU",
}


class FredNotConfiguredError(VendorNotConfiguredError):
    """选中了 FRED 但未配置 API key 时抛出。

    它是 VendorNotConfiguredError（因此仍是 ValueError），所以路由层的
    “供应商不可用”处理和现有的 ValueError 调用方都能照常工作。
    """


def get_api_key() -> str:
    """从环境变量读取 FRED API key。"""
    api_key = os.getenv("FRED_API_KEY")
    if not api_key:
        raise FredNotConfiguredError(
            "FRED_API_KEY environment variable is not set. Get a free key at "
            "https://fred.stlouisfed.org/docs/api/api_key.html."
        )
    return api_key


def _resolve_series_id(indicator: str) -> str:
    """把易读别名映射为 FRED 序列 ID，或原样透传原始 ID。

    输入既不是已知别名也不像合法序列 ID 时抛 ``ValueError``——典型情况是
    LLM 传了一句描述性短语（如 "bank of japan rate"）。FRED ID 短且为字母
    数字，所以这里提前拒绝并给出指引，而不是让它去撞 API 的 400。
    """
    key = indicator.strip().lower().replace(" ", "_").replace("-", "_")
    if key in MACRO_SERIES:
        return MACRO_SERIES[key]
    candidate = indicator.strip().upper()
    # FRED 序列 ID 从不包含空白且很短；其他输入（LLM 传的描述性短语）
    # 直接拒绝，而不是去撞 API 的 400。
    if not candidate or len(candidate) > 30 or any(c.isspace() for c in candidate):
        raise ValueError(
            f"'{indicator}' is not a known macro alias or a valid FRED series ID. "
            f"Use an alias (e.g. 'cpi', 'unemployment', '10y_treasury') or a raw "
            f"FRED series ID (e.g. 'CPIAUCSL')."
        )
    return candidate


def _fred_today() -> str:
    """FRED 当前的日历日期（美国中部时间），格式 ``yyyy-mm-dd``。

    版本钉被钳制到这个日期：FRED 对晚于它自己今天的 ``realtime_start``
    返回 400，而实时运行的 ``as_of_date`` 来自调用方本地时钟，
    在芝加哥可能已经是明天。
    """
    return datetime.now(FRED_TZ).strftime("%Y-%m-%d")


def _request(path: str, params: dict) -> dict:
    """GET 一个 FRED 端点；坏请求时把 FRED 的 JSON 错误正文带出来。"""
    api_key = get_api_key()
    response = get_scrubbed(
        f"{FRED_API_BASE}/{path}",
        params={**params, "api_key": api_key, "file_type": "json"},
        timeout=REQUEST_TIMEOUT,
        secret=api_key,
        passthrough=(400,),
    )
    # 未知序列 ID 或格式错误的参数时，FRED 返回 400 和 JSON
    # {"error_message": ...}；把它转成清晰、可行动的错误。
    if response.status_code == 400:
        try:
            message = response.json().get("error_message", response.text)
        except ValueError:
            message = response.text
        raise ValueError(f"FRED request failed: {message}")
    return response.json()


def get_macro_data(
    indicator: str,
    as_of_date: str,
    look_back_days: int | None = None,
) -> str:
    """获取 FRED 宏观序列并渲染为格式化 markdown 报告。

    Args:
        indicator: 易读别名（如 "cpi"、"unemployment"、"10y_treasury"）
            或原始 FRED 序列 ID（如 "CPIAUCSL"、"DGS10"）。
        as_of_date: as-of 日期（yyyy-mm-dd）。它既限定观测窗口，也钉住数据
            版本：查询 FRED 时把 realtime 边界设为 ``as_of_date``
            （钳制到 FRED 自己的今天），让历史运行看到该日期实际已发布的
            值，而不是后来的修订。没有这一步，易修订的序列（CPI、GDP……）
            会把未来信息泄漏进回测（#1275）。
        look_back_days: 回溯窗口长度；``None`` 使用 DEFAULT_LOOKBACK_DAYS。

    Returns:
        包含序列标题、单位、频率、最新值、窗口内变化和近期观测表的
        markdown 报告。
    """
    if look_back_days is None:
        look_back_days = DEFAULT_LOOKBACK_DAYS

    end_dt = datetime.strptime(as_of_date, "%Y-%m-%d")
    start_date = (end_dt - timedelta(days=look_back_days)).strftime("%Y-%m-%d")

    # 钉住数据版本。FRED 默认把两个 realtime 边界都设为今天，返回每个观测的
    # 最新修订；改为单日 realtime 区间，则元数据与观测两个请求都只返回
    # 截至该钉住日期已知的值（#1275）。钳制到 FRED 的今天：实时运行时
    # as_of_date 是调用方本地日期，可能比芝加哥早一天，而 FRED 未来日期的
    # realtime 会 400 -> 路由层随后会静默丢弃宏观数据。过去的 as_of_date
    # 不受影响，所以历史点时间行为得以保留。
    pit = min(as_of_date, _fred_today())
    realtime = {"realtime_start": pit, "realtime_end": pit}

    # LLM 给了非法指标：返回指引而不是抛异常，让坏参数不至于中止整个运行
    # （路由层也会降级宏观数据，但一条具体提示对分析师更有用）。
    try:
        series_id = _resolve_series_id(indicator)
    except ValueError as e:
        return f"FRED: {e}"

    meta = _request("series", {"series_id": series_id, **realtime}).get("seriess") or []
    if not meta:
        return (
            f"FRED series '{series_id}' not found. Pass a known alias "
            f"(e.g. 'cpi', 'unemployment') or a valid FRED series ID."
        )
    info = meta[0]
    title = info.get("title", series_id)
    units = info.get("units_short") or info.get("units", "")
    frequency = info.get("frequency", "")
    seasonal = info.get("seasonal_adjustment_short", "")

    observations = _request(
        "series/observations",
        {
            "series_id": series_id,
            "observation_start": start_date,
            "observation_end": as_of_date,
            "sort_order": "asc",
            **realtime,
        },
    ).get("observations", [])

    # FRED 把缺失观测编码为 "."。
    points = [
        (o["date"], o["value"])
        for o in observations
        if o.get("value") not in (".", None, "")
    ]

    header = (
        f"## FRED: {title} ({series_id})\n"
        f"- Units: {units}\n"
        f"- Frequency: {frequency}"
        f"{f' ({seasonal})' if seasonal else ''}\n"
        f"- Window: {start_date} to {as_of_date}\n"
    )

    if not points:
        return header + (
            f"\nNo observations for {series_id} in this window at the {pit} "
            f"vintage. The series may report less frequently than the window "
            f"(try a longer look_back_days), or have no vintage published by "
            f"then (unpublished as of {pit}, or before ALFRED coverage begins)."
        )

    first_date, first_val = points[0]
    last_date, last_val = points[-1]
    try:
        delta = float(last_val) - float(first_val)
        base = float(first_val)
        pct = f" ({delta / base * 100:+.2f}%)" if base != 0 else ""
        summary = (
            f"\n**Latest:** {last_val} ({last_date}) | "
            f"**Change from {first_date} to {last_date}:** {delta:+.2f}{pct}, "
            f"from {first_val}\n"
        )
    except ValueError:
        summary = f"\n**Latest:** {last_val} ({last_date})\n"

    shown = points
    note = ""
    if len(points) > MAX_ROWS:
        shown = points[-MAX_ROWS:]
        note = f"\n_(showing the most recent {MAX_ROWS} of {len(points)} observations)_\n"

    table = (
        "\n| Date | Value |\n| --- | --- |\n"
        + "\n".join(f"| {d} | {v} |" for d, v in shown)
        + "\n"
    )

    return header + summary + note + table
