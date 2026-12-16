"""来自 SEC EDGAR 的公司报表，按它们当年申报的原样。

其他基本面供应商提供的都是一个报告期的当前值，并在财年期末就截断报表。
这里有两个运行不应该做出的主张：已结束的报告期在公司数周后申报之前并未公开，
而后来被重述的数字也不是当时投资者看到的。

EDGAR 为每个事实标注了申报日期，所以日期为 ``as_of_date`` 的运行只会提供
截至当时已备案的内容，重述则按当时有效的版本计入：苹果 2008 年的总资产
在 2010 年修正案重述为 36.2B 之前读数是 39.6B。

Form 4 内部人交易同样来自申报历史：每份申报的 ``filingDate`` 就是交易公开的
日期，所以历史运行也只读取当时已经备案的 Form 4，而不会看到之后才披露的交易。

访问无需 key 或账号，只需要一个标识调用方的 User-Agent，这是 SEC 的要求，
缺少则拒绝请求。仅限美国申报人：EDGAR 代码表中不存在的代码会落到
下一家配置的供应商。
"""

from __future__ import annotations

import json
import logging
import math
import os
import time
import xml.etree.ElementTree as ET
from datetime import date, datetime
from pathlib import Path

import requests

from tradingagents import __version__
from tradingagents.dataflows.config import get_config
from tradingagents.dataflows.errors import NoMarketDataError, VendorUnavailableError
from tradingagents.dataflows.files import replace_file

logger = logging.getLogger(__name__)

_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
_FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"
_SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik}.json"
_ARCHIVE_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/{document}"

# 申报历史只在有新申报时变化，所以每家公司每天拉取一次，
# 就能服务一次运行询问的所有日期。
_CACHE_TTL_SECONDS = 24 * 60 * 60

# 一份 Form 4 可能包含多笔交易；最近的这些申报足以覆盖近期的内部人行为，
# 也把一次工具调用限制在可控的请求数内（SEC 允许每秒 10 次请求）。
_MAX_FORM4_FILINGS = 15
_MAX_FORM4_ROWS = 40

# Form 4 的交易代码；完整表见 https://www.sec.gov/files/forms/form-4.xml。
_TRANSACTION_CODES = {
    "P": "open-market purchase",
    "S": "open-market sale",
    "A": "grant or award",
    "M": "option exercise",
    "F": "tax withholding",
    "G": "gift",
    "C": "conversion",
    "D": "disposition to the issuer",
    "J": "other",
    "U": "tender offer",
    "X": "option exercise (in-the-money)",
    "Z": "voting trust",
}

# 报表行条目，每个列出申报人用过的标签，最好的在前。首个匹配生效，
# 且数值绝不跨标签相加：否则一家公司用两个标签报告营收就会被计两次。
_STATEMENTS: dict[str, list[tuple[str, tuple[str, ...]]]] = {
    "balance_sheet": [
        ("Total Assets", ("Assets",)),
        ("Current Assets", ("AssetsCurrent",)),
        ("Cash and Equivalents", ("CashAndCashEquivalentsAtCarryingValue",)),
        ("Total Liabilities", ("Liabilities",)),
        ("Current Liabilities", ("LiabilitiesCurrent",)),
        ("Stockholders Equity", ("StockholdersEquity",
                                 "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest")),
    ],
    "income_statement": [
        ("Revenue", ("RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues",
                     "SalesRevenueNet")),
        ("Cost of Revenue", ("CostOfRevenue", "CostOfGoodsAndServicesSold")),
        ("Gross Profit", ("GrossProfit",)),
        ("Operating Income", ("OperatingIncomeLoss",)),
        ("Net Income", ("NetIncomeLoss",)),
        ("Diluted EPS", ("EarningsPerShareDiluted",)),
    ],
    "cashflow": [
        ("Operating Cash Flow", ("NetCashProvidedByUsedInOperatingActivities",
                                 "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations")),
        ("Investing Cash Flow", ("NetCashProvidedByUsedInInvestingActivities",)),
        ("Financing Cash Flow", ("NetCashProvidedByUsedInFinancingActivities",)),
        ("Capital Expenditure", ("PaymentsToAcquirePropertyPlantAndEquipment",
                                 "PaymentsToAcquireProductiveAssets")),
    ],
}

# 一份报表的数字覆盖一个时间跨度：一个季度约 90 天，一年约 365 天。
# 同一份申报在同一个结束日下同时报告季度和年初至今，所以只按结束日匹配
# 可能把半年报成一个季度。
_SPANS = {"quarterly": (60, 115), "annual": (300, 400)}

# 10-Q 的现金流量常常只申报年初至今。季度表优先取申报的季度，
# 否则取至今的跨度并在列名中注明；绝不从一份申报中减去另一份，
# 那会得出任何申报都没有陈述过的数字。
_YEAR_TO_DATE = ((150, 200, 6), (240, 290, 9))

# 财年是年报覆盖的报告期。10-Q 的资产负债表没有可拒绝的跨度，
# 而部分申报人的 10-Q 会报告通过跨度检查的十二个月合计，两者都会被读成财年。
# 取值仍取任何形式的最新申报：拆股或分拆后的重述从其申报日开始生效。
_ANNUAL_FORMS = ("10-K", "20-F", "40-F")


def _user_agent() -> str:
    """SEC 看到的身份。没有账号或 key；调用方自行标识。

    提供代码表的 www.sec.gov 会拒绝不带联系地址的 User-Agent：只写客户端名
    或附项目 URL 的会得到 403，带地址的则 200。所以默认值带一个占位地址和
    包版本。把 SEC_EDGAR_USER_AGENT 设为你自己的名字和地址，
    让 SEC 能就你的流量联系你，而不是联系项目。
    """
    configured = os.getenv("SEC_EDGAR_USER_AGENT", "").strip()
    return configured or f"TradingAgents/{__version__} (contact@example.com)"




def _fetch_json(url: str) -> dict:
    """读取一份公开的 EDGAR 文档，遵守 SEC 的身份标识规则。"""
    try:
        response = requests.get(url, headers={"User-Agent": _user_agent()}, timeout=30)
        response.raise_for_status()
        return response.json()
    except requests.RequestException as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        # 这里所有失败都是“该供应商现在提供不了”，让路由继续前进，
        # 而不是面对一条它没有规则可循的传输层异常。
        raise VendorUnavailableError(f"SEC EDGAR request failed ({status or type(exc).__name__})") from exc
    except ValueError as exc:
        raise VendorUnavailableError("SEC EDGAR returned an unreadable response") from exc


def _cached_json(url: str, name: str) -> dict:
    path = Path(get_config()["data_cache_dir"]) / "sec_edgar" / name
    if path.exists() and time.time() - path.stat().st_mtime < _CACHE_TTL_SECONDS:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            pass  # 截断的文件算未命中，不算失败
    data = _fetch_json(url)
    path.parent.mkdir(parents=True, exist_ok=True)
    replace_file(path, lambda temp: Path(temp).write_text(json.dumps(data), encoding="utf-8"))
    return data


def _fetch_text(url: str) -> str:
    """读取一份 EDGAR 原始文档（Form 4 是 XML，不是 JSON）。"""
    try:
        response = requests.get(url, headers={"User-Agent": _user_agent()}, timeout=30)
        response.raise_for_status()
        return response.text
    except requests.RequestException as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        raise VendorUnavailableError(f"SEC EDGAR request failed ({status or type(exc).__name__})") from exc


def _cached_text(url: str, name: str) -> str:
    path = Path(get_config()["data_cache_dir"]) / "sec_edgar" / name
    if path.exists() and time.time() - path.stat().st_mtime < _CACHE_TTL_SECONDS:
        return path.read_text(encoding="utf-8")
    text = _fetch_text(url)
    path.parent.mkdir(parents=True, exist_ok=True)
    replace_file(path, lambda temp: Path(temp).write_text(text, encoding="utf-8"))
    return text



def cik_for(ticker: str) -> str | None:
    """申报人的 CIK；代码不是美国申报人时返回 None。"""
    table = _cached_json(_TICKERS_URL, "company_tickers.json")
    wanted = ticker.strip().upper()
    for entry in table.values():
        if entry.get("ticker", "").upper() == wanted:
            return f"{int(entry['cik_str']):010d}"
    return None


def _span_index(fact: dict, spans: tuple[tuple[int, int], ...]) -> int | None:
    """duration 型事实落在 ``spans`` 的哪一档（瞬时事实返回 0），或 None。"""
    if "start" not in fact:
        return 0
    days = (date.fromisoformat(fact["end"]) - date.fromisoformat(fact["start"])).days
    return next((i for i, (low, high) in enumerate(spans) if low <= days <= high), None)


def _as_of(facts: dict, tags: tuple[str, ...], as_of_date: str, spans: tuple[tuple[int, int], ...],
           forms: tuple[str, ...] = ()) -> tuple[dict, str]:
    """申报人报告的标签返回 ({(期末, 跨度序号): 值}, 单位)，按当时已知。

    同一报告期被报告多次时取该日期当天或之前的最新申报，所以修正案从它
    申报之日起计入，之前不算。单位来自申报本身：多数行是 USD，每股收益是
    USD/shares，把两者同样缩放会把真实数字打成 0。duration 型事实（营收、
    现金流）必须覆盖 ``spans`` 之一；瞬时事实（资产负债表）没有跨度，
    任何跨度都接受。
    """
    values: dict[tuple[str, int], float] = {}
    chosen_unit = "USD"
    # 标签按顺序尝试，一个报告期保留第一个报告它的标签：
    # 申报人多年来改过行名，所以单个标签只覆盖部分历史。
    # 数值绝不跨标签相加，那会重复计数。
    for tag in tags:
        for unit, unit_values in ((facts.get(tag) or {}).get("units", {})).items():
            latest: dict[tuple[str, int], dict] = {}
            covered: set[tuple[str, int]] = set()   # ``forms`` 中某次申报覆盖的报告期
            for fact in unit_values:
                index = _span_index(fact, spans)
                key = (fact["end"], index)
                if fact["filed"] > as_of_date or index is None or key in values:
                    continue
                if not forms or fact.get("form", "").startswith(forms):
                    covered.add(key)
                seen = latest.get(key)
                if seen is None or fact["filed"] >= seen["filed"]:
                    latest[key] = fact
            latest = {key: fact for key, fact in latest.items() if key in covered}
            if latest:
                chosen_unit = unit
                values.update({key: fact["val"] for key, fact in latest.items()})
    return dict(sorted(values.items())), chosen_unit


def _statement(kind: str, ticker: str, freq: str, as_of_date: str, title: str) -> str:
    as_of_date = as_of_date or datetime.now().strftime("%Y-%m-%d")
    cik = cik_for(ticker)
    if cik is None:
        raise NoMarketDataError(ticker, ticker, "not a US SEC filer")

    facts = _cached_json(_FACTS_URL.format(cik=cik), f"CIK{cik}.json")
    us_gaap = (facts.get("facts") or {}).get("us-gaap")
    if not us_gaap:
        raise NoMarketDataError(ticker, ticker, "US filer with no us-gaap facts")

    quarterly = freq.lower() == "quarterly"
    if quarterly:
        spans = (_SPANS["quarterly"], *((low, high) for low, high, _ in _YEAR_TO_DATE))
        names = ["", *(f" ({months} months)" for _, _, months in _YEAR_TO_DATE)]
    else:
        spans, names = (_SPANS["annual"],), [""]
    forms = () if quarterly else _ANNUAL_FORMS
    lines = {label: _as_of(us_gaap, tags, as_of_date, spans, forms) for label, tags in _STATEMENTS[kind]}
    # 每行取它自己对某报告期报告的最短跨度，一列容纳一个报告期的一个跨度，
    # 这样只申报了年初至今的行，其数字也能与按季度申报的行并列。
    chosen = {label: {} for label in lines}
    for label, (values, _) in lines.items():
        for end, index in values:
            chosen[label][end] = min(index, chosen[label].get(end, index))
    periods = sorted({(end, index) for spans_of in chosen.values() for end, index in spans_of.items()})
    if not periods:
        raise NoMarketDataError(ticker, ticker, f"no {freq} {title.lower()} filed by {as_of_date}")
    tagged = {label: line for label, line in lines.items() if line[0]}
    untagged = [label for label in lines if label not in tagged]
    header = (
        f"# {title} for {ticker.upper()} ({freq}), USD in millions unless the column says otherwise\n"
        f"# SEC EDGAR facts filed on or before {as_of_date}, at the values filed then\n"
        + (f"# Not tagged by this filer: {', '.join(untagged)}\n" if untagged else "")
        + "\n"
    )
    # 每个报告期一行，让每个数字都与自己的日期并列：若按行条目出行，
    # 在申报人的全部历史下会展开到几十列，读起来会错位一列（#1517）。
    rows = [",".join(["Period"] + [label if unit == "USD" else f"{label} ({unit})"
                                   for label, (_, unit) in tagged.items()])]
    for end, index in periods:
        cells = []
        for label, (values, unit) in tagged.items():
            value = values.get((end, index)) if chosen[label].get(end) == index else None
            cells.append("" if value is None else _millions(value) if unit == "USD" else f"{value:.2f}")
        rows.append(",".join([end + names[index]] + cells))
    return header + "\n".join(rows) + "\n"


def _millions(value: float) -> str:
    """以百万美元为单位；不足一百万时保留三位有效数字，以免打印成 0。

    纯数字：千分位分隔符会切断 CSV 字段。
    """
    millions = value / 1e6
    if millions == 0 or abs(millions) >= 1:
        return f"{millions:.0f}"
    return f"{millions:.{2 - math.floor(math.log10(abs(millions)))}f}"


def get_balance_sheet(ticker: str, freq: str = "quarterly", as_of_date: str | None = None) -> str:
    """截至 ``as_of_date`` 已申报的资产负债表。"""
    return _statement("balance_sheet", ticker, freq, as_of_date, "Balance Sheet")


def get_income_statement(ticker: str, freq: str = "quarterly", as_of_date: str | None = None) -> str:
    """截至 ``as_of_date`` 已申报的利润表。

    绝不推算第四季度：申报人只在年度数字里报告它，而用三个单独申报的季度
    相减会造出一个没有申报日期支撑的数字。
    """
    return _statement("income_statement", ticker, freq, as_of_date, "Income Statement")


def get_cashflow(ticker: str, freq: str = "quarterly", as_of_date: str | None = None) -> str:
    """截至 ``as_of_date`` 已申报的现金流量表。"""
    return _statement("cashflow", ticker, freq, as_of_date, "Cash Flow Statement")


def _number(text: str | None) -> float | None:
    try:
        return float((text or "").replace(",", "").strip())
    except ValueError:
        return None


def _truthy(text: str | None) -> bool:
    return (text or "").strip().lower() in ("true", "1", "yes")


def _cell(text: str) -> str:
    return (text or "").strip().replace("|", "\\|")


def _formatted(value: float | None, decimals: int = 0) -> str:
    if value is None:
        return ""
    return f"{value:,.{decimals}f}"


def _insider_identity(root: ET.Element) -> tuple[str, str]:
    """Form 4 的申报人姓名与职务/身份。"""
    names: list[str] = []
    roles: list[str] = []
    for owner in root.findall("./reportingOwner"):
        name = (owner.findtext("./reportingOwnerId/rptOwnerName") or "").strip()
        if name:
            names.append(name)
        relationship = owner.find("./reportingOwnerRelationship")
        if relationship is None:
            continue
        parts: list[str] = []
        if _truthy(relationship.findtext("isDirector")):
            parts.append("Director")
        if _truthy(relationship.findtext("isOfficer")):
            parts.append((relationship.findtext("officerTitle") or "").strip() or "Officer")
        if _truthy(relationship.findtext("isTenPercentOwner")):
            parts.append("10% owner")
        if _truthy(relationship.findtext("isOther")):
            parts.append((relationship.findtext("otherText") or "").strip() or "Other")
        if parts:
            roles.append(", ".join(parts))
    return "; ".join(names), "; ".join(dict.fromkeys(roles))


def _form4_transactions(root: ET.Element) -> list[dict]:
    """一份 Form 4 里的非衍生与衍生交易，按 XML 中的顺序。"""
    rows: list[dict] = []
    for transaction in root.findall("./nonDerivativeTable/nonDerivativeTransaction"):
        rows.append(_form4_transaction(transaction, derivative=False))
    for transaction in root.findall("./derivativeTable/derivativeTransaction"):
        rows.append(_form4_transaction(transaction, derivative=True))
    return rows


def _form4_transaction(transaction: ET.Element, *, derivative: bool) -> dict:
    title = (transaction.findtext("./securityTitle/value") or "").strip()
    if derivative:
        underlying = (
            transaction.findtext("./underlyingSecurity/underlyingSecurityTitle/value") or ""
        ).strip()
        title = f"{underlying or title or 'Derivative'} (derivative)"
    return {
        "trade_date": (transaction.findtext("./transactionDate/value") or "").strip(),
        "security": title,
        "code": (transaction.findtext("./transactionCoding/transactionCode") or "").strip(),
        "shares": _number(transaction.findtext("./transactionAmounts/transactionShares/value")),
        "price": _number(transaction.findtext("./transactionAmounts/transactionPricePerShare/value")),
        "acquired_disposed": (
            transaction.findtext("./transactionAmounts/transactionAcquiredDisposedCode/value") or ""
        ).strip(),
        "after": _number(
            transaction.findtext("./postTransactionAmounts/sharesOwnedFollowingTransaction/value")
        ),
        "ownership": (
            transaction.findtext("./ownershipNature/directOrIndirectOwnership/value") or ""
        ).strip(),
    }


def _form4_markdown(ticker: str, as_of: str, rows: list[dict], filed: int, unread: int) -> str:
    lines = [
        f"# Insider Transactions for {ticker.upper()} (SEC Form 4)",
        f"# Filings filed on or before {as_of}; newest first; source SEC EDGAR",
        "",
        "| Filed | Form | Trade date | Insider | Role | Code | Shares | Price | Value | Owned after | D/I | Security |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in rows:
        value = (row["shares"] * row["price"]
                 if row["shares"] is not None and row["price"] is not None else None)
        lines.append("| " + " | ".join([
            row["filed"],
            row["form"],
            row["trade_date"],
            _cell(row["insider"]),
            _cell(row["role"]),
            row["code"],
            _formatted(row["shares"]),
            _formatted(row["price"], 2),
            _formatted(value, 2),
            _formatted(row["after"]),
            row["ownership"],
            _cell(row["security"]),
        ]) + " |")
    lines.append("")
    lines.append(
        f"# {len(rows)} transaction(s) from {filed - unread} readable Form 4 filing(s)"
        + (f"; {unread} filing(s) could not be read" if unread else "")
        + ("; output truncated" if len(rows) >= _MAX_FORM4_ROWS else "")
    )
    lines.append(
        "> Codes: P open-market purchase, S open-market sale, A grant or award, "
        "M option exercise, F tax withholding, G gift, C conversion, D disposition; "
        "D/I = direct or indirect ownership."
    )
    return "\n".join(lines) + "\n"


def get_insider_transactions(ticker: str, as_of_date: str | None = None) -> str:
    """截至 ``as_of_date`` 已申报的 Form 4 内部人交易，按申报日截断。

    与其他供应商不同，Form 4 自带 ``filingDate``：一笔交易在申报当天才公开，
    所以历史运行只读取当时已经备案的申报，而不会看到之后才披露的交易。
    """
    as_of = as_of_date or datetime.now().strftime("%Y-%m-%d")
    cik = cik_for(ticker)
    if cik is None:
        raise NoMarketDataError(ticker, ticker, "not a US SEC filer")

    submissions = _cached_json(_SUBMISSIONS_URL.format(cik=cik), f"submissions_CIK{cik}.json")
    recent = (submissions.get("filings") or {}).get("recent") or {}
    filings: list[tuple[str, str, str, str]] = []
    for form, filed, accession, document in zip(
        recent.get("form") or [],
        recent.get("filingDate") or [],
        recent.get("accessionNumber") or [],
        recent.get("primaryDocument") or [],
        strict=False,
    ):
        if form not in ("4", "4/A") or filed > as_of:
            continue
        filings.append((form, filed, accession, document))
        if len(filings) >= _MAX_FORM4_FILINGS:
            break

    if not filings:
        return (
            f"# Insider Transactions for {ticker.upper()} (SEC Form 4)\n"
            f"# Filings filed on or before {as_of}\n\n"
            f"No Form 4 insider filings were filed on or before {as_of}.\n"
        )

    rows: list[dict] = []
    unread = 0
    for form, filed, accession, document in filings:
        # submissions 里的 primaryDocument 是 EDGAR 的 XSL 渲染版（如
        # "xslF345X06/form4.xml"），该 URL 返回 HTML；原始 ownership XML
        # 是同一 accession 目录下的同名文件，去掉前缀目录即可。
        url = _ARCHIVE_URL.format(
            cik=int(cik),
            accession=accession.replace("-", ""),
            document=(document or "").rsplit("/", 1)[-1],
        )
        try:
            root = ET.fromstring(_cached_text(url, f"form4_{accession.replace('-', '')}.xml"))
        except (VendorUnavailableError, ET.ParseError) as exc:
            logger.warning("Could not read Form 4 %s for %s: %s", accession, ticker, exc)
            unread += 1
            continue
        insider, role = _insider_identity(root)
        for transaction in _form4_transactions(root):
            rows.append({"filed": filed, "form": form, "insider": insider, "role": role,
                         **transaction})
            if len(rows) >= _MAX_FORM4_ROWS:
                break
        if len(rows) >= _MAX_FORM4_ROWS:
            break

    if not rows and unread == len(filings):
        raise VendorUnavailableError("SEC EDGAR Form 4 documents could not be read")
    if not rows:
        return (
            f"# Insider Transactions for {ticker.upper()} (SEC Form 4)\n"
            f"# Filings filed on or before {as_of}\n\n"
            f"Form 4 filings were found, but none reported a transaction on or before "
            f"{as_of}.\n"
        )
    return _form4_markdown(ticker, as_of, rows, len(filings), unread)

