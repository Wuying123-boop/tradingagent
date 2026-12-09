"""供应商调用前的代码归一化，以及可安全用作路径的 ticker 值。

Yahoo Finance（默认供应商）使用的代码约定，与用户常输入的经纪商 /
TradingView / MT5 风格代码不同：

    用户输入           Yahoo 需要        原因
    ---------------   ---------------   -----------------------------------
    XAUUSD, XAUUSD+   GC=F              Yahoo 上黄金没有外汇对；
                                        它按 COMEX 期货报价
    EURUSD            EURUSD=X          外汇现货对带 ``=X`` 后缀
    BTCUSD            BTC-USD           加密对用 ``-`` 分隔
    SPX500, US500     ^GSPC             指数 CFD 映射到 Yahoo 指数代码
    09992.HK, 700.HK  9992.HK, 0700.HK  港股代码补齐到 4 位
    600519.SH         600519.SS         Yahoo 把上海写作 ``.SS``

把经纪商原始代码直接传给 Yahoo 会得到空结果，而 agent 以前拿到的是自由文本，
可能围绕它凭空编造一个价格（见 issue #781）。把映射集中在这里，意味着每个
yfinance 入口都以同样方式解析代码，新增品种只需追加一行表格，
而不用改动各个调用点。
"""

from __future__ import annotations

import logging
import re

logger = logging.getLogger(__name__)


# ISO-4217 货币代码，常见到会出现在零售外汇对里。一个裸的六字母代码，
# 若前后两半都在这个集合里，就当外汇现货对处理，加上 Yahoo 的 ``=X`` 后缀。
_FOREX_CURRENCIES = frozenset(
    {
        "USD", "EUR", "GBP", "JPY", "CHF", "CAD", "AUD", "NZD",
        "CNY", "CNH", "HKD", "SGD", "SEK", "NOK", "DKK", "PLN",
        "MXN", "ZAR", "TRY", "INR", "KRW", "BRL", "RUB", "THB",
    }
)

# 经纪商按 USD 报价时不用分隔符的加密货币基础币。
_CRYPTO_BASES = frozenset(
    {"BTC", "ETH", "SOL", "XRP", "ADA", "DOGE", "LTC", "BCH", "DOT", "AVAX", "LINK"}
)

# 经纪商代码无法靠规则映射到 Yahoo 代码的品种，用显式别名表。
# 金属/能源解析到最近月期货；指数 CFD 名称解析到标的的 Yahoo 指数代码。
# 通过追加行来扩展——无需改动任何调用点。
_ALIASES = {
    # 贵金属（现货名称 -> COMEX/NYMEX 期货）
    "XAUUSD": "GC=F", "XAU": "GC=F", "GOLD": "GC=F",
    "XAGUSD": "SI=F", "XAG": "SI=F", "SILVER": "SI=F",
    "XPTUSD": "PL=F", "XPDUSD": "PA=F",
    # 能源
    "WTICOUSD": "CL=F", "USOIL": "CL=F", "WTI": "CL=F",
    "BCOUSD": "BZ=F", "UKOIL": "BZ=F", "BRENT": "BZ=F",
    "NATGAS": "NG=F", "XNGUSD": "NG=F",
    "COPPER": "HG=F", "XCUUSD": "HG=F",
    # 指数 CFD -> Yahoo 指数代码
    "SPX500": "^GSPC", "US500": "^GSPC", "SPX": "^GSPC",
    "NAS100": "^NDX", "US100": "^NDX", "USTEC": "^NDX",
    "US30": "^DJI", "DJI30": "^DJI", "WS30": "^DJI",
    "GER40": "^GDAXI", "GER30": "^GDAXI", "DE40": "^GDAXI",
    "UK100": "^FTSE", "JP225": "^N225", "JPN225": "^N225",
    "FRA40": "^FCHI", "EU50": "^STOXX50E", "HK50": "^HSI",
}

# Yahoo 书写港交所代码的方式：数字补齐到 4 位（#957）。
_HK_CODE = re.compile(r"^(\d{1,5})\.HK$")
_SHANGHAI_SH = re.compile(r"^(\d{6})\.SH$")


# 全部映射到 Yahoo USD 对的加密货币计价币种。Yahoo 只列出
# ``<BASE>-USD``（不含 USDT/USDC 稳定币对），所以用这些计价的经纪商代码
# 都会解析成 ``-USD``（#982）。最长的排在最前，让 ``USDT``/``USDC``
# 先于 ``USD`` 子串匹配。
_CRYPTO_QUOTES = ("USDT", "USDC", "USD")


def crypto_base(raw: str) -> str | None:
    """对已知的 USD/USDT/USDC 计价加密货币符号（无论流水线里是哪种写法
    —— ``BTC-USD``、``BTCUSD``、``BTC-USDT``）返回其基础币（如 ``BTC``），
    非加密符号返回 None。纯语法判断。
    """
    if not isinstance(raw, str):
        return None
    compact = raw.strip().upper().rstrip("+").replace("-", "")
    for quote in _CRYPTO_QUOTES:
        if compact.endswith(quote):
            base = compact[: -len(quote)]
            return base if base in _CRYPTO_BASES else None
    return None


def _normalize_crypto(s: str) -> str | None:
    """对已知的 USD/USDT/USDC 计价加密货币返回 ``<BASE>-USD``，否则 None。"""
    base = crypto_base(s)
    return f"{base}-USD" if base else None


def normalize_symbol(raw: str) -> str:
    """把用户/经纪商代码映射为 Yahoo Finance 的规范代码。

    解析顺序（先命中先返回）：
      1. 显式别名表（金属、能源、指数 CFD）。
      2. 加密规则：已知基础币以 USD/USDT/USDC 计价（带或不带分隔符）
         -> ``BASE-USD``。
      3. 外汇规则：六个字母且为两个 ISO 货币代码 -> ``PAIR=X``。
      4. 港股规则：数字型 ``.HK`` 代码 -> Yahoo 的 4 位补零
         （``09992.HK`` -> ``9992.HK``，``700.HK`` -> ``0700.HK``）。
      5. 上海规则：``600519.SH`` -> ``600519.SS``。
      6. 其余情况原样返回大写代码（普通股票、ETF、
         Yahoo 原生符号如 ``GC=F`` 或 ``^GSPC``）。

    匹配前会去掉尾部的 ``+``（经纪商 CFD 标记，如 ``XAUUSD+``）。
    该函数是纯语法的——不发起任何网络请求——因此可以对每个请求安全地调用。
    """
    if not isinstance(raw, str) or not raw.strip():
        return raw

    s = raw.strip().upper()
    # Yahoo 从不使用的经纪商 CFD／限定后缀。
    s = s.rstrip("+")

    crypto = _normalize_crypto(s)
    if s in _ALIASES:
        canonical = _ALIASES[s]
    elif crypto is not None:
        canonical = crypto
    elif len(s) == 6 and s[:3] in _FOREX_CURRENCIES and s[3:] in _FOREX_CURRENCIES:
        canonical = f"{s}=X"
    elif hk := _HK_CODE.match(s):
        canonical = f"{int(hk.group(1)):04d}.HK"
    elif sh := _SHANGHAI_SH.match(s):
        canonical = f"{sh.group(1)}.SS"
    else:
        canonical = s

    if canonical != raw.strip().upper():
        logger.info("Resolved symbol %r to Yahoo symbol %r", raw, canonical)
    return canonical


# Ticker 可以包含字母、数字、点、短横、下划线、脱字符
# （如 ^GSPC 这样的指数代码）、等号（如 GC=F 这样的期货）以及加号
# （如 XAUUSD+ 这样的外汇/CFD）。这些字符都不可能导致目录穿越，
# 因此该值插入路径时永远不会逃出所在目录。其他字符一律拒绝。
_TICKER_PATH_RE = re.compile(r"^[A-Za-z0-9._\-\^=+]+$")


def safe_ticker_component(value: str, *, max_len: int = 32) -> str:
    """校验 ``value`` 可以安全地插入文件系统路径。

    Ticker 来自用户 CLI 输入或 LLM 工具调用，两者都可能被攻击者控制的内容
    影响（例如嵌入在抓取到的新闻里的提示注入）。没有校验时，像
    ``"../../../etc/foo"`` 这样的值会流入 ``os.path.join`` / ``Path /``，
    逃出已配置的缓存、检查点或结果目录。

    匹配允许的模式时原样返回 ``value``，否则抛 ``ValueError``。
    """
    if not isinstance(value, str) or not value:
        raise ValueError(f"ticker must be a non-empty string, got {value!r}")
    if len(value) > max_len:
        raise ValueError(f"ticker exceeds {max_len} chars: {value!r}")
    if not _TICKER_PATH_RE.fullmatch(value):
        raise ValueError(
            f"ticker contains characters not allowed in a filesystem path: {value!r}"
        )
    # 上面的正则允许 '.'，所以像 '.'、'..'、'...' 这样的值能通过，
    # 而作为路径组成部分它们会穿越到父目录。拒绝任何只由点组成的值。
    if set(value) == {"."}:
        raise ValueError(f"ticker cannot consist solely of dots: {value!r}")
    return value
