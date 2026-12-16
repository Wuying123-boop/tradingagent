"""分析师调用的数据工具。

每个带日期的工具都从图状态（``InjectedState``）取本次运行的 ``trade_date``，
无论模型请求什么日期，都不会提供晚于该日期的数据。
"""

from typing import Annotated, Literal

from langchain_core.tools import tool
from langgraph.prebuilt import InjectedState

from tradingagents.dataflows.date_window import as_of, as_of_window, is_historical
from tradingagents.dataflows.errors import NoMarketDataError, VendorUnavailableError
from tradingagents.dataflows.router import no_data_available, route_to_vendor, vendor_unavailable
from tradingagents.dataflows.vendors.yahoo.snapshot import build_verified_market_snapshot


@tool
def get_stock_data(
    symbol: Annotated[str, InjectedState("company_of_interest")],
    start_date: Annotated[str, "Start date in yyyy-mm-dd format"],
    end_date: Annotated[str, "End date in yyyy-mm-dd format"],
    trade_date: Annotated[str, InjectedState("trade_date")] = "",
) -> str:
    """
    检索标的的股价数据（OHLCV）。
    使用配置的 core_stock_apis 供应商。
    参数：
        start_date (str): 起始日期，yyyy-mm-dd 格式
        end_date (str): 结束日期，yyyy-mm-dd 格式
    返回：
        str: 包含该标的在日期区间内价格数据的格式化 dataframe。
    """
    try:
        start_date, end_date = as_of_window(start_date, end_date, trade_date)
    except ValueError as e:
        return str(e)
    return route_to_vendor("get_stock_data", symbol, start_date, end_date)


@tool
def get_indicators(
    symbol: Annotated[str, InjectedState("company_of_interest")],
    indicator: Annotated[str, "technical indicator to get the analysis and report of"],
    curr_date: Annotated[str, "The current trading date you are trading on, YYYY-mm-dd"],
    look_back_days: Annotated[int, "how many days to look back"] = 30,
    trade_date: Annotated[str, InjectedState("trade_date")] = "",
) -> str:
    """
    检索标的的单个技术指标。
    使用配置的 technical_indicators 供应商。
    参数：
        indicator (str): 单个技术指标名称，例如 'rsi'、'macd'。每个指标调用本工具一次。
        curr_date (str): 当前交易日期，YYYY-mm-dd
        look_back_days (int): 回溯天数，默认 30
    返回：
        str: 包含该标的与指标对应技术指标的格式化 dataframe。
    """
    # LLM 有时会把多个指标写成逗号分隔的字符串；
    # 拆分后逐个处理。
    curr_date = as_of(curr_date, trade_date)
    indicators = [i.strip().lower() for i in indicator.split(",") if i.strip()]
    results = []
    for ind in indicators:
        try:
            results.append(route_to_vendor("get_indicators", symbol, ind, curr_date, look_back_days))
        except ValueError as e:
            results.append(str(e))
    return "\n\n".join(results)


@tool
def get_verified_market_snapshot(
    symbol: Annotated[str, InjectedState("company_of_interest")],
    curr_date: Annotated[str, "the current trading date, YYYY-mm-dd"],
    look_back_days: Annotated[
        int, "number of recent trading rows to include for sanity-checking"
    ] = 30,
    trade_date: Annotated[str, InjectedState("trade_date")] = "",
) -> str:
    """用于核对精确行情主张的确定性验证快照。

    返回 curr_date 当日或之前的最新 OHLCV 行、常用技术指标以及近期收盘价。
    在对价位、布林带、RSI、MACD、移动平均线、支撑/阻力或历史对比作出
    精确主张之前先调用本工具，并以其为准。
    """
    # 工具里抛出的异常会终止整次运行。
    try:
        return build_verified_market_snapshot(symbol, as_of(curr_date, trade_date), look_back_days)
    except VendorUnavailableError as exc:
        return vendor_unavailable("get_verified_market_snapshot", exc)
    except NoMarketDataError as exc:
        return no_data_available(exc)


@tool
def get_fundamentals(
    ticker: Annotated[str, InjectedState("company_of_interest")],
    curr_date: Annotated[str, "current date you are trading at, yyyy-mm-dd"],
    trade_date: Annotated[str, InjectedState("trade_date")] = "",
) -> str:
    """
    检索标的的全面基本面数据。
    使用配置的 fundamental_data 供应商。
    参数：
        curr_date (str): 当前交易日，yyyy-mm-dd
    返回：
        str: 包含全面基本面数据的格式化报告
    """
    return route_to_vendor("get_fundamentals", ticker, as_of(curr_date, trade_date))


@tool
def get_balance_sheet(
    ticker: Annotated[str, InjectedState("company_of_interest")],
    freq: Annotated[Literal["annual", "quarterly"], "reporting frequency"] = "quarterly",
    curr_date: Annotated[str, "current date you are trading at, yyyy-mm-dd"] = None,
    trade_date: Annotated[str, InjectedState("trade_date")] = "",
) -> str:
    """
    检索标的的资产负债表数据。
    使用配置的 fundamental_data 供应商。
    参数：
        freq (str): 报告频率：annual/quarterly（默认 quarterly）
        curr_date (str): 当前交易日，yyyy-mm-dd
    返回：
        str: 包含资产负债表数据的格式化报告
    """
    return route_to_vendor("get_balance_sheet", ticker, freq, as_of(curr_date, trade_date))


@tool
def get_cashflow(
    ticker: Annotated[str, InjectedState("company_of_interest")],
    freq: Annotated[Literal["annual", "quarterly"], "reporting frequency"] = "quarterly",
    curr_date: Annotated[str, "current date you are trading at, yyyy-mm-dd"] = None,
    trade_date: Annotated[str, InjectedState("trade_date")] = "",
) -> str:
    """
    检索标的的现金流量表数据。
    使用配置的 fundamental_data 供应商。
    参数：
        freq (str): 报告频率：annual/quarterly（默认 quarterly）
        curr_date (str): 当前交易日，yyyy-mm-dd
    返回：
        str: 包含现金流量表数据的格式化报告
    """
    return route_to_vendor("get_cashflow", ticker, freq, as_of(curr_date, trade_date))


@tool
def get_income_statement(
    ticker: Annotated[str, InjectedState("company_of_interest")],
    freq: Annotated[Literal["annual", "quarterly"], "reporting frequency"] = "quarterly",
    curr_date: Annotated[str, "current date you are trading at, yyyy-mm-dd"] = None,
    trade_date: Annotated[str, InjectedState("trade_date")] = "",
) -> str:
    """
    检索标的的利润表数据。
    使用配置的 fundamental_data 供应商。
    参数：
        freq (str): 报告频率：annual/quarterly（默认 quarterly）
        curr_date (str): 当前交易日，yyyy-mm-dd
    返回：
        str: 包含利润表数据的格式化报告
    """
    return route_to_vendor("get_income_statement", ticker, freq, as_of(curr_date, trade_date))


@tool
def get_news(
    ticker: Annotated[str, InjectedState("company_of_interest")],
    start_date: Annotated[str, "Start date in yyyy-mm-dd format"],
    end_date: Annotated[str, "End date in yyyy-mm-dd format"],
    trade_date: Annotated[str, InjectedState("trade_date")] = "",
) -> str:
    """
    检索标的的新闻数据。
    使用配置的 news_data 供应商。
    参数：
        start_date (str): 起始日期，yyyy-mm-dd 格式
        end_date (str): 结束日期，yyyy-mm-dd 格式
    返回：
        str: 包含新闻数据的格式化字符串
    """
    try:
        start_date, end_date = as_of_window(start_date, end_date, trade_date)
    except ValueError as e:
        return str(e)
    return route_to_vendor("get_news", ticker, start_date, end_date)


@tool
def get_global_news(
    curr_date: Annotated[str, "Current date in yyyy-mm-dd format"],
    look_back_days: Annotated[int | None, "Days to look back; omit to use the configured default"] = None,
    limit: Annotated[int | None, "Max articles to return; omit to use the configured default"] = None,
    trade_date: Annotated[str, InjectedState("trade_date")] = "",
) -> str:
    """
    检索全球新闻数据。
    实时分析日使用配置的 news_data 供应商（东财快讯 / Yahoo）；历史分析日
    自动切换到归档源（GDELT / NewsAPI），因为实时快讯源无法回溯历史窗口。
    look_back_days 与 limit 的默认值来自 DEFAULT_CONFIG
    （global_news_lookback_days、global_news_article_limit）；
    传入显式值可覆盖。

    参数：
        curr_date (str): 当前日期，yyyy-mm-dd 格式
        look_back_days (int): 回溯天数；省略则继承配置
        limit (int): 返回文章数上限；省略则继承配置

    返回：
        str: 包含全球新闻数据的格式化字符串
    """
    as_of_date = as_of(curr_date, trade_date)
    method = "get_global_news_archive" if is_historical(as_of_date) else "get_global_news"
    return route_to_vendor(method, as_of_date, look_back_days, limit)


@tool
def get_insider_transactions(
    ticker: Annotated[str, InjectedState("company_of_interest")],
    trade_date: Annotated[str, InjectedState("trade_date")] = "",
) -> str:
    """
    检索公司的内部人交易信息。
    使用配置的 news_data 供应商。
    返回：
        str: 内部人交易数据报告
    """
    return route_to_vendor("get_insider_transactions", ticker, trade_date or None)


@tool
def get_macro_indicators(
    indicator: Annotated[
        str,
        "Macro indicator: a friendly alias such as 'cpi', 'core_pce', "
        "'unemployment', 'fed_funds_rate', '10y_treasury', 'yield_curve', "
        "'real_gdp', 'vix', euro-area aliases such as 'ecb_deposit_rate', "
        "'euro_hicp', 'euro_core_hicp', 'euro_real_gdp', 'germany_10y', "
        "'france_10y', 'eur_usd', China aliases such as 'cn_cpi', 'cn_ppi', "
        "'cn_pmi', 'cn_lpr', 'cn_m2', 'cn_gdp', 'cn_social_financing', "
        "'cn_unemployment', or a raw FRED series ID such as 'CPIAUCSL'.",
    ],
    curr_date: Annotated[str, "Current date in yyyy-mm-dd format; the end of the window"],
    look_back_days: Annotated[
        int | None, "Trailing window length in days; omit for a 1-year window"
    ] = None,
    trade_date: Annotated[str, InjectedState("trade_date")] = "",
) -> str:
    """
    从 FRED（Federal Reserve Economic Data，美联储经济数据）检索美国宏观
    经济指标时间序列，并通过 FRED 的镜像序列覆盖欧元区；中国序列
    （CPI、PPI、PMI、LPR、货币供应、GDP、社融、调查失业率）来自 AKShare。
    返回最新值、窗口内变化以及近期观测表。使用配置的 macro_data 供应商。

    参数：
        indicator (str): 友好别名或原始 FRED 序列 ID
        curr_date (str): 当前日期，yyyy-mm-dd 格式
        look_back_days (int): 尾部窗口长度；省略则为 1 年窗口

    返回：
        str: 宏观序列的格式化 markdown 报告
    """
    return route_to_vendor("get_macro_indicators", indicator, as_of(curr_date, trade_date), look_back_days)


@tool
def get_prediction_markets(
    topic: Annotated[
        str,
        "Event topic/keyword, e.g. 'Fed rate cut', 'recession 2026', "
        "'US election', or a sector/company event.",
    ],
    limit: Annotated[int | None, "Max markets to return; omit for a default of 6"] = None,
    trade_date: Annotated[str, InjectedState("trade_date")] = "",
) -> str:
    """
    从预测市场（Polymarket）检索前瞻性事件的市场隐含概率：
    美联储决议、衰退、选举、地缘政治、加密货币。分析日为今天时返回
    实时赔率；历史分析日返回该日仍在交易市场的点时间赔率。每个市场
    包含隐含概率、观测时间、成交量、结算日期与近期变动。使用配置的
    prediction_markets 供应商。

    参数：
        topic (str): 用于搜索的事件关键词
        limit (int): 返回市场数上限；省略则默认为 6

    返回：
        str: 匹配的预测市场的格式化 markdown 报告
    """
    return route_to_vendor("get_prediction_markets", topic, limit, trade_date or None)


@tool
def get_fund_flows(
    direction: Annotated[
        str, "Fund-flow direction: 'southbound' (港股通) or 'northbound' (沪深股通)"
    ],
    curr_date: Annotated[str, "Current date in yyyy-mm-dd format"],
    look_back_days: Annotated[int, "Trailing window in trading days"] = 30,
    trade_date: Annotated[str, InjectedState("trade_date")] = "",
) -> str:
    """
    检索南向（港股通）或北向（沪深股通）的资金流历史：
    每日成交净买额、买入/卖出额、历史累计净买额与持股市值。
    港股分析尤其需要南向资金；使用配置的 fund_flows 供应商。

    参数：
        direction (str): 'southbound' 或 'northbound'
        curr_date (str): 当前日期，yyyy-mm-dd
        look_back_days (int): 回溯交易日数，默认 30

    返回：
        str: 资金流的格式化 markdown 报告
    """
    return route_to_vendor(
        "get_fund_flows", direction, as_of(curr_date, trade_date), look_back_days
    )


@tool
def get_earnings_calendar(
    symbol: Annotated[str, InjectedState("company_of_interest")],
    curr_date: Annotated[str, "Current date in yyyy-mm-dd format"],
    look_back_days: Annotated[int, "Days before curr_date to include"] = 30,
    look_ahead_days: Annotated[int, "Days after curr_date to include"] = 60,
    trade_date: Annotated[str, InjectedState("trade_date")] = "",
) -> str:
    """
    检索标的的财报日历：近期已公布与即将公布的财报日期（A 股/港股/美股）。
    使用配置的 earnings_calendar 供应商。

    参数：
        curr_date (str): 当前日期，yyyy-mm-dd
        look_back_days (int): 回溯天数，默认 30
        look_ahead_days (int): 前瞻天数，默认 60

    返回：
        str: 财报日期的格式化 markdown 报告
    """
    return route_to_vendor(
        "get_earnings_calendar",
        symbol,
        as_of(curr_date, trade_date),
        look_back_days,
        look_ahead_days,
    )


@tool
def get_quant_factor_report(
    ticker: Annotated[str, InjectedState("company_of_interest")],
    trade_date: Annotated[str, InjectedState("trade_date")] = "",
) -> str:
    """
    计算标的内置自适应轮动（Adaptive Rotation）量化因子的确定性证据块。

    返回该标的在策略中的目标权重、资产分组排名、组内动量 Z-score、
    市场状态与风险约束，以及策略近期曲线的简化回放统计。报告中的
    任何精确数字都必须原样引用本工具的输出。

    参数：
        ticker (str): 标的代码（自动取本次运行的标的）
        trade_date (str): 分析日期（自动取本次运行的交易日）

    返回：
        str: 量化因子证据块的 markdown；计算失败时返回缺失说明
    """
    # 函数内导入：只有真正使用量化因子时才加载引擎与 pandas 依赖。
    from tradingagents.dataflows.config import get_config
    from tradingagents.quant_factor import (
        QuantFactorError,
        compute_quant_factor,
        get_strategy_curve_stats,
        render_factor_report,
    )

    cfg = get_config().get("quant_factor", {})
    try:
        result = compute_quant_factor(ticker, trade_date, cfg)
        curve_stats = get_strategy_curve_stats(trade_date, cfg)
        return render_factor_report(result, curve_stats, ticker, trade_date)
    except QuantFactorError as exc:
        # 工具绝不终止整次运行：把缺失说明交给模型如实写进报告。
        return f"（本次运行没有量化因子报告：{exc}）"
    except Exception as exc:  # 数据层或渲染的意外错误同样降级为缺失标记
        return f"（本次运行没有量化因子报告：{type(exc).__name__}: {exc}）"
