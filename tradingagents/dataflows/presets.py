"""具名数据源预设，让“哪个网络能连通哪些源”变成一次选择。

默认链已经以国内供应商打头：在中国大陆网络上，Yahoo、Reddit 和 Polymarket
会被限流或不可达，而东财、腾讯、新浪和 AKShare 能快速应答。``cn`` 把这个
顺序显式命名出来，因此它也能作用于由旧配置或清空了类别的表单构造出的
stock dict：价格与技术面走腾讯/东财，报表与中国宏观走 AKShare，新闻走
新浪再走 AKShare（其东财搜索也覆盖美股代码），全球新闻走东财快讯源，
境外来源作为有序兜底（用于其他市场、报表版本，或某次运行带有 key 时）。

预设只填补仍处于默认（``default``/空）的类别，因此显式的逐类选择总是优先。
想让预设替换掉 stock 默认值的调用方会先清空这些类别（``build_default_config``
和 desktop 表单都会这么做）；应用预设从不改动进程级的 ``DEFAULT_CONFIG``。
"""

from __future__ import annotations

from tradingagents.default_config import DEFAULT_GLOBAL_NEWS_QUERIES

# 当配置仍带着内置英文列表时，cn 预设使用的中国宏观查询词。
CN_GLOBAL_NEWS_QUERIES = (
    "中国 央行 利率 通胀 货币政策",
    "A股 财报 业绩 GDP 经济数据",
    "地缘政治 关税 贸易 制裁",
    "美联储 欧洲央行 日本央行 利率",
    "原油 大宗商品 供应链 能源",
)

# "global" 是内置行为，不改变任何东西。
DATA_PRESETS: dict[str, dict] = {
    "global": {
        "data_vendors": {},
        "tool_vendors": {},
        "global_news_queries": None,
    },
    "cn": {
        "data_vendors": {
            "core_stock_apis": "tencent,eastmoney,sina,yfinance",
            "technical_indicators": "tencent,eastmoney,sina,yfinance",
            "fundamental_data": "akshare,sec_edgar,yfinance",
            "news_data": "sina,akshare,sec_edgar,yfinance",
            "news_archive": "gdelt,newsapi",
            "macro_data": "akshare,fred",
            "prediction_markets": "polymarket",
            "fund_flows": "akshare",
            "earnings_calendar": "eastmoney,baidu",
        },
        "tool_vendors": {
            # 全球新闻走国内快讯源；新浪和 AKShare 只服务个股新闻，
            # 对这个工具会被跳过。
            "get_global_news": "eastmoney,yfinance",
            "get_global_news_archive": "gdelt,newsapi",
        },
        "global_news_queries": CN_GLOBAL_NEWS_QUERIES,
    },
}

DATA_PRESET_LABELS: dict[str, str] = {
    "global": "全球（默认）",
    "cn": "中国大陆（东财 / 新浪 / AKShare）",
}

# 一个窗口的选择器提供什么：空值保留配置或环境已有的设置。
DATA_PRESET_CHOICES: tuple[tuple[str, str], ...] = (
    ("", "跟随默认"),
    ("global", "全球"),
    ("cn", "中国大陆（东财 / 新浪 / AKShare）"),
)


def apply_data_preset(config: dict) -> dict:
    """按 ``config['data_preset']`` 填补默认值；显式选择优先。

    未知预设名会抛 ``ValueError``，而不是静默地什么都不做：
    环境变量里写错一个名字应当大声报错，而不是让一次运行悄悄用回默认源。
    """
    name = str(config.get("data_preset") or "").strip().lower()
    if not name or name == "global":
        return config

    preset = DATA_PRESETS.get(name)
    if preset is None:
        raise ValueError(
            f"Unknown data_preset {name!r}; choose from {sorted(DATA_PRESETS)}"
        )

    vendors = dict(config.get("data_vendors") or {})
    for category, chain in preset["data_vendors"].items():
        if vendors.get(category) in (None, "", "default"):
            vendors[category] = chain
    config["data_vendors"] = vendors

    tool_vendors = dict(config.get("tool_vendors") or {})
    for method, chain in preset["tool_vendors"].items():
        if not tool_vendors.get(method):
            tool_vendors[method] = chain
    config["tool_vendors"] = tool_vendors

    queries = preset["global_news_queries"]
    if queries is not None and list(config.get("global_news_queries") or []) == list(
        DEFAULT_GLOBAL_NEWS_QUERIES
    ):
        config["global_news_queries"] = list(queries)

    return config
