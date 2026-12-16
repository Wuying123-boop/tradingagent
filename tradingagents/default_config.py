import os

_TRADINGAGENTS_HOME = os.path.join(os.path.expanduser("~"), ".tradingagents")

# 环境变量 → 配置键覆盖关系的唯一事实来源。要给新的配置键开放
# 环境变量覆盖，只需在这里加一行——无需改动任何入口脚本。
# 类型转换由现有默认值的类型驱动，因此用户可以在 .env 文件里
# 继续写普通字符串。
_ENV_OVERRIDES = {
    "TRADINGAGENTS_LLM_PROVIDER":         "llm_provider",
    "TRADINGAGENTS_DEEP_THINK_LLM":       "deep_think_llm",
    "TRADINGAGENTS_QUICK_THINK_LLM":      "quick_think_llm",
    "TRADINGAGENTS_DEEP_THINK_PROVIDER":       "deep_think_provider",
    "TRADINGAGENTS_QUICK_THINK_PROVIDER":      "quick_think_provider",
    "TRADINGAGENTS_DEEP_THINK_BACKEND_URL":    "deep_think_backend_url",
    "TRADINGAGENTS_QUICK_THINK_BACKEND_URL":   "quick_think_backend_url",
    "TRADINGAGENTS_LLM_BACKEND_URL":      "backend_url",
    "TRADINGAGENTS_OUTPUT_LANGUAGE":      "output_language",
    "TRADINGAGENTS_MAX_DEBATE_ROUNDS":    "max_debate_rounds",
    "TRADINGAGENTS_MAX_RISK_ROUNDS":      "max_risk_discuss_rounds",
    "TRADINGAGENTS_MAX_TOOL_ROUNDS":      "max_tool_rounds",
    "TRADINGAGENTS_CHECKPOINT_ENABLED":   "checkpoint_enabled",
    "TRADINGAGENTS_BENCHMARK_TICKER":     "benchmark_ticker",
    "TRADINGAGENTS_TEMPERATURE":          "temperature",
    # 命名数据源预设（见 tradingagents/dataflows/presets.py）。
    # "cn" 把价格、技术指标与新闻指向国内供应商。
    "TRADINGAGENTS_DATA_PRESET":          "data_preset",
    "TRADINGAGENTS_LLM_MAX_RETRIES":      "llm_max_retries",
    "TRADINGAGENTS_MAX_TOKENS":           "max_tokens",
    # 供应商专属的 reasoning/thinking 旋钮（None = 各家自己的
    # 默认值）。非交互运行可在此设置；CLI 也会提供
    # 交互选择，若对应变量已设置则跳过。
    "TRADINGAGENTS_GOOGLE_THINKING_LEVEL":   "google_thinking_level",
    "TRADINGAGENTS_OPENAI_REASONING_EFFORT": "openai_reasoning_effort",
    "TRADINGAGENTS_ANTHROPIC_EFFORT":        "anthropic_effort",
    # 量化因子分析师（Adaptive Rotation 集成）。带点的键
    # 定位嵌套的 "quant_factor" 配置节；引擎与默认策略 YAML 随包发布。
    "TRADINGAGENTS_QUANT_FACTOR_ROTATION_CONFIG":     "quant_factor.finrl_rotation_config",
    "TRADINGAGENTS_QUANT_FACTOR_HISTORY_YEARS":       "quant_factor.history_years",
    "TRADINGAGENTS_QUANT_FACTOR_CACHE_DIR":           "quant_factor.cache_dir",
    "TRADINGAGENTS_QUANT_FACTOR_CURVE_LOOKBACK_YEARS": "quant_factor.curve_lookback_years",
    "TRADINGAGENTS_QUANT_FACTOR_TIMEOUT_SECONDS":     "quant_factor.compute_timeout_seconds",
    # 曲线回测引擎与成本参数（auto = 有 AKQuant 就用，失败回退内部回放）。
    "TRADINGAGENTS_QUANT_FACTOR_BACKTEST_ENGINE":     "quant_factor.backtest_engine",
    "TRADINGAGENTS_QUANT_FACTOR_COMMISSION_RATE":     "quant_factor.backtest_commission_rate",
    "TRADINGAGENTS_QUANT_FACTOR_SLIPPAGE":            "quant_factor.backtest_slippage",
}


_BOOL_TRUE = ("true", "1", "yes", "on")
_BOOL_FALSE = ("false", "0", "no", "off")


# 量化因子分析师的 Adaptive Rotation 集成默认值。
# 唯一事实来源：build_default_config 把它复制进配置 dict，
# tradingagents.quant_factor 则用它补齐缺失的键。
QUANT_FACTOR_DEFAULTS = {
    # 轮换策略 YAML：空 = 使用随包的 rotation_config.yaml；
    # 也可填自定义文件的绝对路径（或相对当前工作目录的路径）。
    "finrl_rotation_config": "",
    # 喂给引擎的日线历史年数（重采样为周线）。
    "history_years": 3,
    # 改写后配置、引擎输出与曲线缓存的存放位置。
    # None → <data_cache_dir>/quant_factor。
    "cache_dir": None,
    # 简化每周回放曲线统计的窗口。
    "curve_lookback_years": 3,
    # 单次引擎运行的硬上限；0 表示禁用超时。
    "compute_timeout_seconds": 120,
    # 曲线回测引擎：auto（有 AKQuant 就用，失败回退）/ akquant / internal。
    "backtest_engine": "auto",
    "backtest_initial_cash": 1_000_000.0,
    "backtest_commission_rate": 0.0,
    # 百分比滑点：0.0001 = 1bp。
    "backtest_slippage": 0.0,
    "backtest_rebalance_tolerance": 0.0,
    "backtest_timezone": "America/New_York",
    "backtest_days_per_year": 52.0,
}


# 内置的宏观新闻查询，以及命名预设只能在内容仍恰为此列表时
# 才可替换它的列表（用户自己的查询永远不会被覆盖）。
DEFAULT_GLOBAL_NEWS_QUERIES = (
    "Federal Reserve interest rates inflation",
    "S&P 500 earnings GDP economic outlook",
    "geopolitical risk trade war sanctions",
    "ECB Bank of England BOJ central bank policy",
    "oil commodities supply chain energy",
)

# 股票供应商链，与 DEFAULT_CONFIG 分开存放，使通过环境变量（或表单）
# 应用的预设可以回到 "无预设"，而不是回到环境恰好选中的状态。
#
# 国内供应商优先，境外源按顺序作为后备：中国大陆网络会限流或封堵 Yahoo、
# Polymarket 与 Reddit，而腾讯、东财、新浪和 AKShare 响应很快。腾讯一次
# 免密钥调用即提供 A 股与港股 K 线；东财补充美股 K 线，其 kline 镜像主机
# 会重试，并通过同一条 kline 路径取到美股市场编号（其 quote 与 list 节点
# 在部分大陆网络会被重置）；AKShare 补充 A 股报表（东财 F10）、中国宏观
# 以及三大市场的个股新闻。Yahoo 与 SEC EDGAR 保留给国内供应商
# 覆盖不到的市场与报表版本。
STOCK_DATA_VENDORS = {
    "core_stock_apis": "tencent,eastmoney,yfinance",     # 可选：tencent、eastmoney、yfinance、alpha_vantage
    "technical_indicators": "tencent,eastmoney,yfinance",  # 可选：tencent、eastmoney、yfinance、alpha_vantage
    "fundamental_data": "akshare,sec_edgar,yfinance",    # 可选：akshare、sec_edgar、yfinance、alpha_vantage
    "news_data": "sina,akshare,sec_edgar,yfinance",      # 可选：sina、akshare、eastmoney、yfinance、alpha_vantage、sec_edgar（美股内部人）
    "news_archive": "gdelt,newsapi",                     # 历史全球新闻归档：GDELT（免密钥）、NewsAPI（NEWSAPI_API_KEY）
    "macro_data": "akshare,fred",                        # 可选：akshare（中国）、fred（美国，需要 FRED_API_KEY）
    "prediction_markets": "polymarket",                  # 可选：polymarket（免密钥）
    "fund_flows": "akshare",                             # 可选：南向/北向资金（akshare）
    "earnings_calendar": "eastmoney,baidu",             # 可选：财报日历（A 股走东财，港股/美股走百度）
}


def apply_env_data_preset(config: dict) -> dict:
    """在刚构建的配置中展开 ``TRADINGAGENTS_DATA_PRESET``。

    能在这里做选择的只有环境变量，因此各分类仍为股票默认值，
    预设会填充全部分类。之后（desktop 表单、Python 调用方）
    做出的各分类显式选择不会被它触动。
    """
    preset = str(config.get("data_preset") or "").strip().lower()
    if not preset or preset == "global":
        return config
    from tradingagents.dataflows.presets import apply_data_preset

    for category in config["data_vendors"]:
        config["data_vendors"][category] = "default"
    return apply_data_preset(config)


def _coerce(value: str, reference):
    """把环境变量字符串转换为现有默认值的类型。

    非法值会抛出 ``ValueError`` 而不是静默回退到默认值——拼错的布尔值
    （如 ``treu``）或非数字的整数应在启动时大声失败，
    而不是悄悄配错一次无人值守的运行。
    """
    if isinstance(reference, bool):
        normalized = value.strip().lower()
        if normalized in _BOOL_TRUE:
            return True
        if normalized in _BOOL_FALSE:
            return False
        raise ValueError(
            f"expected a boolean ({'/'.join(_BOOL_TRUE + _BOOL_FALSE)}), got {value!r}"
        )
    if isinstance(reference, int) and not isinstance(reference, bool):
        return int(value)
    if isinstance(reference, float):
        return float(value)
    return value


def _apply_env_overrides(config: dict) -> dict:
    """把 TRADINGAGENTS_* 环境变量就地应用到配置 dict。

    键可以带点（``section.key``）以定位一层嵌套；
    类型转换的参照值从嵌套的默认值中读取。
    """
    for env_var, key in _ENV_OVERRIDES.items():
        raw = os.environ.get(env_var)
        if raw is None or raw == "":
            continue
        section, _, leaf = key.partition(".")
        target = config.get(section, {}) if leaf else config
        name = leaf or section
        try:
            target[name] = _coerce(raw, target.get(name))
        except ValueError as exc:
            raise ValueError(f"Invalid value for {env_var}: {exc}") from exc
    return config


def build_default_config() -> dict:
    """内置默认值，并已融入 TRADINGAGENTS_* 环境变量。

    包导入时读取一次，作为 DEFAULT_CONFIG；再次调用可看到
    当前的环境变量。
    """
    config = _apply_env_overrides({
        "results_dir": os.getenv("TRADINGAGENTS_RESULTS_DIR") or os.path.join(_TRADINGAGENTS_HOME, "logs"),
        "data_cache_dir": os.getenv("TRADINGAGENTS_CACHE_DIR") or os.path.join(_TRADINGAGENTS_HOME, "cache"),
        "memory_log_path": os.getenv("TRADINGAGENTS_MEMORY_LOG_PATH") or os.path.join(_TRADINGAGENTS_HOME, "memory", "trading_memory.md"),
        # 已结算记忆日志条目的可选上限。设置后，一旦超出该数量
        # 就修剪最旧的已结算条目。待结算条目永远不会被修剪。
        # None 完全禁用轮换。
        "memory_log_max_entries": None,
        # LLM settings
        "llm_provider": "openai",
        "deep_think_llm": "gpt-6-sol",
        "quick_think_llm": "gpt-6-luna",
        # 为 None 时，各供应商客户端回退到自己的默认端点
        # （OpenAI 为 api.openai.com，Gemini 为 generativelanguage.googleapis.com 等）。
        # 用户在 CLI 选择供应商时，CLI 会按供应商覆写它。在这里保留
        # 供应商专属 URL 会泄漏（例如 OpenAI 的 /v1 以前就被
        # 转发给 Gemini，产生畸形的请求 URL）。
        "backend_url": None,
        # 每个档位可指定自己的供应商与端点（#1440）：quick 档服务
        # 分析师、研究员、辩手与交易员，deep 档服务各经理。
        # None 表示该档位使用 llm_provider 与 backend_url。
        "quick_think_provider": None,
        "deep_think_provider": None,
        "quick_think_backend_url": None,
        "deep_think_backend_url": None,
        # 供应商专属的思考配置
        "google_thinking_level": None,      # "high", "minimal", etc.
        "openai_reasoning_effort": None,    # "medium", "high", "low"
        "anthropic_effort": None,           # "high", "medium", "low"
        # 采样温度，设置后转发给所有供应商。None 让各供应商保留
        # 自己的默认值。较低的值能减少遵循该参数的模型的运行间波动；
        # 推理模型基本无视它，且没有任何设置能让 LLM 输出
        # 在多次运行间逐位一致（见 README）。
        "temperature": None,
        # 转发给每个供应商 chat 客户端的 SDK 重试预算。None 让各供应商/SDK
        # 保留自己的默认值（通常为 2）。在限流的部署上调高它，以挺过
        # 突发的 429 限流，而不是中止运行（#1091）。
        "llm_max_retries": None,
        # 转发给每个供应商 chat 客户端的输出 token 上限。None 让各供应商
        # 保留自己的默认值。设置它以约束会无限制推理/输出的模型，
        # 避免其挂起或触发网关空闲超时
        # （例如某些 deepseek-v4-flash 部署，#1204）。
        "max_tokens": None,
        # 检查点/恢复：为 True 时 LangGraph 在每个节点后保存状态，
        # 崩溃的运行可从最后成功的步骤恢复。
        "checkpoint_enabled": False,
        # 分析师报告与最终决策的输出语言
        # 内部 agent 辩论保持英文，以保证推理质量
        "output_language": "English",
        # 辩论与讨论设置
        "max_debate_rounds": 1,
        "max_risk_discuss_rounds": 1,
        "max_recur_limit": 100,
        # 分析师在收到催促报告之前可进行的工具调用轮数。
        "max_tool_rounds": 20,
        # 新闻 / 数据获取参数
        # 加长回看周期的策略或扩大宏观覆盖时调大；
        # 想减少 agent prompt 的 token 用量时调小。
        "news_article_limit": 20,             # 每个 ticker 的最大文章数（ticker 新闻）
        "global_news_article_limit": 10,      # 全球/宏观新闻的最大文章数
        "global_news_lookback_days": 7,       # 宏观新闻回看窗口
        # get_global_news 用于宏观头条的搜索查询。扩展或
        # 替换它可扩大地域 / 行业覆盖。
        "global_news_queries": list(DEFAULT_GLOBAL_NEWS_QUERIES),
        # 数据供应商配置
        # 分类级配置（该分类下所有工具的默认值）。
        # 配置值就是精确的供应商链——请求不会被静默路由到
        # 用户没有选择的供应商。要按序回退，请列出多个，
        # 例如 "yfinance,alpha_vantage"。"default" 使用全部可用供应商。
        # 命名预设（下方的 data_preset）只填充仍为默认值的分类；
        # 这里显式设置的值始终优先。
        "data_preset": None,
        "data_vendors": dict(STOCK_DATA_VENDORS),
        # 工具级配置（优先于分类级配置）
        "tool_vendors": {
            # 全球新闻是整市场源，不在按 ticker 的链上：
            # news_data 链里的供应商只服务 ticker 新闻，因此本工具
            # 否则只能碰到被限流的 Yahoo 源。
            "get_global_news": "eastmoney,yfinance",
            # 历史日期改走归档源；GDELT 免密钥，NewsAPI 需要 NEWSAPI_API_KEY。
            "get_global_news_archive": "gdelt,newsapi",
        },
        # 反思层 alpha 计算的基准。
        # ``benchmark_ticker``（设置后）对所有 ticker 覆盖后缀映射；
        # 保持 None 则使用 ``benchmark_map`` 按 ticker 的交易所后缀
        # 自动检测。SPY 仍是美股默认值，使美股 ticker 的反思标签
        # 继续显示 "Alpha vs SPY"，而非美股 ticker 自动获得
        # 其地区指数。
        # 从分析日后第一个收盘价起、用于衡量决策结果的交易日数，
        # 供反思与回测数字使用。
        "holding_period_days": 5,
        "benchmark_ticker": None,
        "benchmark_map": {
            ".NS":  "^NSEI",       # 印度 NSE（Nifty 50）
            ".BO":  "^BSESN",      # 印度 BSE（Sensex）
            ".T":   "^N225",       # 东京（日经 225）
            ".TW":  "^TWII",       # 台湾（TAIEX）
            ".TWO": "^TWII",       # 台北 OTC（TPEx 无 Yahoo 指数；用 TAIEX）
            ".KS":  "^KS11",       # 韩国（KOSPI）
            ".KQ":  "^KQ11",       # 韩国（KOSDAQ）
            ".HK":  "^HSI",        # 香港（恒生）
            ".SI":  "^STI",        # 新加坡（海峡时报）
            ".L":   "^FTSE",       # 伦敦（FTSE 100）
            ".DE":  "^GDAXI",      # 德国（DAX）
            ".PA":  "^FCHI",       # 巴黎（CAC 40）
            ".AS":  "^AEX",        # 阿姆斯特丹（AEX）
            ".SW":  "^SSMI",       # 瑞士（SMI）
            ".MI":  "FTSEMIB.MI",  # 米兰（FTSE MIB）
            ".TO":  "^GSPTSE",     # 多伦多（TSX Composite）
            ".AX":  "^AXJO",       # 澳大利亚（ASX 200）
            ".SS":  "000001.SS",   # 上海（上证综指）
            ".SZ":  "399001.SZ",   # 深圳（深证成指）
            ".SA":  "^BVSP",       # 巴西 B3（Ibovespa）
            "":     "SPY",         # 无后缀美股的默认值
        },
        # 量化因子分析师：内置自适应轮动（Adaptive Rotation）策略信号。
        "quant_factor": dict(QUANT_FACTOR_DEFAULTS),

    })
    return apply_env_data_preset(config)


DEFAULT_CONFIG = build_default_config()
