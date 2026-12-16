import logging

from tradingagents.dataflows.config import get_config
from tradingagents.dataflows.errors import (
    NoMarketDataError,
    VendorNotConfiguredError,
    VendorUnavailableError,
)
from tradingagents.dataflows.vendors.akshare import (
    get_balance_sheet as get_akshare_balance_sheet,
    get_cashflow as get_akshare_cashflow,
    get_fund_flows as get_akshare_fund_flows,
    get_fundamentals as get_akshare_fundamentals,
    get_income_statement as get_akshare_income_statement,
    get_macro_indicators as get_akshare_macro_indicators,
    get_news as get_akshare_news,
)
from tradingagents.dataflows.vendors.alpha_vantage import (
    get_balance_sheet as get_alpha_vantage_balance_sheet,
    get_cashflow as get_alpha_vantage_cashflow,
    get_fundamentals as get_alpha_vantage_fundamentals,
    get_global_news as get_alpha_vantage_global_news,
    get_income_statement as get_alpha_vantage_income_statement,
    get_indicator as get_alpha_vantage_indicator,
    get_insider_transactions as get_alpha_vantage_insider_transactions,
    get_news as get_alpha_vantage_news,
    get_stock as get_alpha_vantage_stock,
)
from tradingagents.dataflows.vendors.baidu import (
    get_earnings_calendar as get_baidu_earnings_calendar,
)
from tradingagents.dataflows.vendors.eastmoney import (
    get_earnings_calendar as get_eastmoney_earnings_calendar,
    get_global_news as get_eastmoney_global_news,
    get_indicators as get_eastmoney_indicator,
    get_stock_data as get_eastmoney_stock,
)
from tradingagents.dataflows.vendors.fred import get_macro_data as get_fred_macro_data
from tradingagents.dataflows.vendors.gdelt import (
    get_global_news_archive as get_gdelt_global_news_archive,
)
from tradingagents.dataflows.vendors.newsapi import (
    get_global_news_archive as get_newsapi_global_news_archive,
)
from tradingagents.dataflows.vendors.polymarket import (
    get_prediction_markets as get_polymarket_prediction_markets,
)
from tradingagents.dataflows.vendors.sec_edgar import (
    get_balance_sheet as get_sec_edgar_balance_sheet,
    get_cashflow as get_sec_edgar_cashflow,
    get_income_statement as get_sec_edgar_income_statement,
    get_insider_transactions as get_sec_edgar_insider_transactions,
)
from tradingagents.dataflows.vendors.sina import (
    get_indicators as get_sina_indicator,
    get_news as get_sina_news,
    get_stock_data as get_sina_stock,
)
from tradingagents.dataflows.vendors.tencent import (
    get_indicators as get_tencent_indicator,
    get_stock_data as get_tencent_stock,
)
from tradingagents.dataflows.vendors.yahoo.fundamentals import (
    get_balance_sheet as get_yfinance_balance_sheet,
    get_cashflow as get_yfinance_cashflow,
    get_fundamentals as get_yfinance_fundamentals,
    get_income_statement as get_yfinance_income_statement,
    get_insider_transactions as get_yfinance_insider_transactions,
)
from tradingagents.dataflows.vendors.yahoo.market import (
    get_stock_stats_indicators_window,
    get_YFin_data_online,
)
from tradingagents.dataflows.vendors.yahoo.news import get_global_news_yfinance, get_news_yfinance

logger = logging.getLogger(__name__)

# 工具按类别组织
TOOLS_CATEGORIES = {
    "core_stock_apis": {
        "description": "OHLCV 股价数据",
        "tools": [
            "get_stock_data"
        ]
    },
    "technical_indicators": {
        "description": "技术分析指标",
        "tools": [
            "get_indicators"
        ]
    },
    "fundamental_data": {
        "description": "公司基本面",
        "tools": [
            "get_fundamentals",
            "get_balance_sheet",
            "get_cashflow",
            "get_income_statement"
        ]
    },
    "news_data": {
        "description": "新闻与内部人数据",
        "tools": [
            "get_news",
            "get_global_news",
            "get_insider_transactions",
        ]
    },
    "news_archive": {
        "description": "历史全球新闻归档（GDELT / NewsAPI）",
        "tools": [
            "get_global_news_archive",
        ]
    },
    "macro_data": {
        "description": "宏观经济指标（利率、通胀、就业、增长）",
        "tools": [
            "get_macro_indicators",
        ]
    },
    "prediction_markets": {
        "description": "前瞻性事件的市场隐含概率",
        "tools": [
            "get_prediction_markets",
        ]
    },
    "fund_flows": {
        "description": "南向/北向资金流",
        "tools": [
            "get_fund_flows",
        ]
    },
    "earnings_calendar": {
        "description": "财报日历（预约披露与已披露日期）",
        "tools": [
            "get_earnings_calendar",
        ]
    }
}

# 可选增强类别。它们为新闻分析师补充宏观/事件背景，但不是决策核心，
# 所以这里的供应商失败会降级成一个哨兵值，而不是中断整次运行
# （LLM 给错的指标、缺失的 key、网络抖动，都不该因为这类装饰性数据而
# 让一次分析崩掉）。核心类别（行情、基本面、新闻）仍然抛出，
# 让坏掉的主源足够大声。
OPTIONAL_CATEGORIES = {
    "macro_data", "prediction_markets", "fund_flows", "earnings_calendar", "news_archive",
}

# 方法到各供应商具体实现的映射
VENDOR_METHODS = {
    # core_stock_apis：行情核心
    "get_stock_data": {
        "alpha_vantage": get_alpha_vantage_stock,
        "yfinance": get_YFin_data_online,
        "eastmoney": get_eastmoney_stock,
        "tencent": get_tencent_stock,
        "sina": get_sina_stock,
    },
    # technical_indicators：技术指标
    "get_indicators": {
        "alpha_vantage": get_alpha_vantage_indicator,
        "yfinance": get_stock_stats_indicators_window,
        "eastmoney": get_eastmoney_indicator,
        "tencent": get_tencent_indicator,
        "sina": get_sina_indicator,
    },
    # fundamental_data：基本面
    "get_fundamentals": {
        "akshare": get_akshare_fundamentals,
        "alpha_vantage": get_alpha_vantage_fundamentals,
        "yfinance": get_yfinance_fundamentals,
    },
    "get_balance_sheet": {
        "akshare": get_akshare_balance_sheet,
        "alpha_vantage": get_alpha_vantage_balance_sheet,
        "sec_edgar": get_sec_edgar_balance_sheet,
        "yfinance": get_yfinance_balance_sheet,
    },
    "get_cashflow": {
        "akshare": get_akshare_cashflow,
        "alpha_vantage": get_alpha_vantage_cashflow,
        "sec_edgar": get_sec_edgar_cashflow,
        "yfinance": get_yfinance_cashflow,
    },
    "get_income_statement": {
        "akshare": get_akshare_income_statement,
        "alpha_vantage": get_alpha_vantage_income_statement,
        "sec_edgar": get_sec_edgar_income_statement,
        "yfinance": get_yfinance_income_statement,
    },
    # news_data：新闻
    "get_news": {
        "akshare": get_akshare_news,
        "alpha_vantage": get_alpha_vantage_news,
        "yfinance": get_news_yfinance,
        "sina": get_sina_news,
    },
    "get_global_news": {
        "yfinance": get_global_news_yfinance,
        "alpha_vantage": get_alpha_vantage_global_news,
        "eastmoney": get_eastmoney_global_news,
    },
    "get_global_news_archive": {
        "gdelt": get_gdelt_global_news_archive,
        "newsapi": get_newsapi_global_news_archive,
    },
    "get_insider_transactions": {
        "alpha_vantage": get_alpha_vantage_insider_transactions,
        "sec_edgar": get_sec_edgar_insider_transactions,
        "yfinance": get_yfinance_insider_transactions,
    },
    # macro_data：宏观
    "get_macro_indicators": {
        "akshare": get_akshare_macro_indicators,
        "fred": get_fred_macro_data,
    },
    # prediction_markets：预测市场
    "get_prediction_markets": {
        "polymarket": get_polymarket_prediction_markets,
    },
    # fund_flows：南向/北向资金
    "get_fund_flows": {
        "akshare": get_akshare_fund_flows,
    },
    # earnings_calendar：财报日历（A 股走东财预约披露，港股/美股走百度）
    "get_earnings_calendar": {
        "eastmoney": get_eastmoney_earnings_calendar,
        "baidu": get_baidu_earnings_calendar,
    },
}


def get_category_for_method(method: str) -> str:
    """返回包含指定方法的类别。"""
    for category, info in TOOLS_CATEGORIES.items():
        if method in info["tools"]:
            return category
    raise ValueError(f"Method '{method}' not found in any category")


def get_vendor(category: str, method: str = None) -> str:
    """返回某个数据类别或某个具体工具方法配置的供应商。

    工具级配置优先于类别级配置。
    """
    config = get_config()

    # 先检查工具级配置（如果提供了 method）
    if method:
        tool_vendors = config.get("tool_vendors", {})
        if method in tool_vendors:
            return tool_vendors[method]

    # 回退到类别级配置
    return config.get("data_vendors", {}).get(category, "default")


def vendor_unavailable(method: str, error: Exception) -> str:
    """所有供应商都被限流或不可达时，一次调用返回的内容。"""
    return (
        f"DATA_UNAVAILABLE: no configured vendor could serve {method} right now "
        f"({error}). This says nothing about the instrument; report the "
        f"data as unavailable and do not estimate or fabricate values."
    )


def no_data_available(error: NoMarketDataError) -> str:
    """所有应答的供应商都没有可用数据时，一次调用返回的内容。"""
    resolved = "" if error.canonical == error.symbol else f" (resolved to '{error.canonical}')"
    # 把带类型的错误的具体说明（例如 "latest row is 2025-06-11 ...
    # stale"）暴露出来，让 agent 看到具体原因——代码无效、没有覆盖，
    # 还是数据陈旧——而不只是一个笼统的“不可用”。
    reason = f" ({error.detail})" if error.detail else ""
    return (
        f"NO_DATA_AVAILABLE: No usable market data for '{error.symbol}'{resolved} from "
        f"any configured vendor{reason}. The symbol may be invalid, delisted, "
        f"not covered, or the vendor returned stale data. Do not estimate or "
        f"fabricate values — report that data is unavailable for this symbol."
    )


def route_to_vendor(method: str, *args, **kwargs):
    """把方法调用路由到对应的供应商实现，并支持降级。"""
    category = get_category_for_method(method)
    vendor_config = get_vendor(category, method)
    primary_vendors = [v.strip() for v in vendor_config.split(',')]

    if method not in VENDOR_METHODS:
        raise ValueError(f"Method '{method}' not supported")

    all_available_vendors = list(VENDOR_METHODS[method].keys())

    # 配置里的供应商列表就是整条链：我们不会静默回退到用户没有选择的供应商
    # （#988/#289）——那会用意料之外的来源返回数据，造成跨供应商不一致。
    # 需要多供应商降级时，按顺序列出，例如
    # data_vendors="yfinance,alpha_vantage"。
    # "default" 哨兵值（没有显式配置）表示使用全部可用供应商。
    explicit = [v for v in primary_vendors if v and v != "default"]
    if explicit:
        vendor_chain = [v for v in explicit if v in VENDOR_METHODS[method]]
        if not vendor_chain:
            raise ValueError(
                f"Configured vendor(s) {explicit} not available for '{method}'. "
                f"Available: {all_available_vendors}."
            )
    else:
        vendor_chain = all_available_vendors

    last_no_data: NoMarketDataError | None = None
    last_unavailable: VendorUnavailableError | None = None
    failed: Exception | None = None     # 抛了未分类异常的供应商
    first_error: Exception | None = None
    for vendor in vendor_chain:
        vendor_impl = VENDOR_METHODS[method][vendor]
        impl_func = vendor_impl[0] if isinstance(vendor_impl, list) else vendor_impl

        try:
            return impl_func(*args, **kwargs)
        except VendorUnavailableError as e:
            logger.warning("Vendor %r unavailable for %s: %s; trying next vendor.", vendor, method, e)
            # 保留下来，以便整条链全不可用时能说清问题出在供应商，
            # 而不是对标的什么都不说。
            last_unavailable = e
            continue
        except VendorNotConfiguredError as e:
            logger.warning("Vendor %r not configured for %s; trying next vendor.", vendor, method)
            if first_error is None:
                first_error = e  # 若没有其他供应商能服务这次调用，就把它暴露出去。
            continue
        except NoMarketDataError as e:
            last_no_data = e  # 这里没数据；另一家已配置的供应商可能有
            continue
        except Exception as e:
            # 不要因为一家供应商失败就让整次调用崩掉——只要别人还能服务；
            # 但也绝不静默吞掉：坏掉的主源必须在日志里看得见（#989），
            # 而不是藏在兜底供应商的结论后面。
            logger.warning("Vendor %r failed for %s: %s", vendor, method, e)
            if first_error is None:
                first_error = e
            failed = e
            continue

    # 被限流或请求失败的供应商从未说过它有没有该代码，因此别家的“没数据”
    # 不能代表整条链：应把问题归于供应商，而不是标的。这也不能让运行结束。
    if last_unavailable is not None:
        return vendor_unavailable(method, last_unavailable)
    if failed is not None and last_no_data is not None:
        return vendor_unavailable(method, failed)

    # 所有应答的供应商都报告“没数据”：该代码确实不可用。
    # 返回一个明确、带指引的哨兵值，而不是某个供应商特有的空字符串，
    # 让 agent 报告“不可用”而不是编造一个值。这优先于过程中附带产生的
    # 兜底错误。
    if last_no_data is not None:
        if first_error is not None:
            # 也有一家供应商碰上了真错误；把它暴露在日志里，
            # 避免“无数据”的结论掩盖一个坏掉的主源（网络/鉴权等）。
            logger.warning(
                "Returning NO_DATA for %s, but a vendor errored earlier: %s",
                method, first_error,
            )
        return no_data_available(last_no_data)

    # 没有任何供应商返回数据，也没有谁干净地报告“没数据”——
    # 把第一个真错误暴露出来（例如主供应商的网络失败）。
    # 可选增强类别则降级成哨兵值，好让装饰性数据无法中断运行。
    if first_error is not None:
        if category in OPTIONAL_CATEGORIES:
            logger.warning("Optional %s unavailable for %s: %s", category, method, first_error)
            return (
                f"DATA_UNAVAILABLE: optional {category} could not be retrieved "
                f"({first_error}). Proceed without it; do not fabricate values."
            )
        raise first_error

    raise RuntimeError(f"No available vendor for '{method}'")
