"""某个代码属于哪个中国交易所，以及各国内站点使用的代码形式。

Yahoo 把上海写作 ``.SS``、深圳写作 ``.SZ``；用户也可能输入 ``.SH``、
裸的六位 A 股代码，或带 ``.HK`` 的港股代码。两家国内供应商（东财和新浪）
都需要交易所加代码，只是 URL 形式不同，所以这套归类逻辑只在这里存一份。
"""

from __future__ import annotations

import re

_SHANGHAI_PREFIXES = ("6", "9")       # A 股 600/601/603/605/688，B 股 900
_SHENZHEN_PREFIXES = ("0", "2", "3")  # 000/001/002/003，B 股 200，创业板 300
_HK_CODE = re.compile(r"^(\d{1,5})\.HK$")
_A_CODE = re.compile(r"^(\d{6})\.(SS|SH|SZ)$")
_BARE_A = re.compile(r"^(\d{6})$")


def cn_listing(ticker: str) -> tuple[str, str] | None:
    """中国上市标的返回 ``("sh"|"sz"|"hk", code)``，否则 None。

    港股代码补齐到五位，这是两家站点共用的形式；A 股代码保持六位。
    裸的六位值按前缀判为 A 股，这也是中国用户通常的输入方式。
    """
    text = (ticker or "").strip().upper()
    if not text:
        return None

    hk = _HK_CODE.match(text)
    if hk:
        return "hk", f"{int(hk.group(1)):05d}"

    a_share = _A_CODE.match(text)
    if a_share:
        code, exchange = a_share.groups()
        return ("sh" if exchange in ("SS", "SH") else "sz"), code

    bare = _BARE_A.match(text)
    if bare:
        code = bare.group(1)
        if code.startswith(_SHANGHAI_PREFIXES):
            return "sh", code
        if code.startswith(_SHENZHEN_PREFIXES):
            return "sz", code
    return None


def eastmoney_secid(ticker: str) -> str | None:
    """中国上市标的返回东财的 ``<market>.<code>``，否则 None。"""
    listing = cn_listing(ticker)
    if listing is None:
        return None
    exchange, code = listing
    market = {"sh": "1", "sz": "0", "hk": "116"}[exchange]
    return f"{market}.{code}"


def sina_symbol(ticker: str) -> str | None:
    """新浪的页面代码（``sh600519``、``sz000001``、``hk00700``），否则 None。"""
    listing = cn_listing(ticker)
    if listing is None:
        return None
    exchange, code = listing
    return f"{exchange}{code}"
