"""Reading a chat message: which ticker and which date the user means.

The page is conversational, so the ticker is not a form field: it is picked
out of free text ("分析 NVDA"、"看看 0700.HK 2026-11-28"). The heuristics
here only ever *suggest* a symbol; the data layer's own ``parse_ticker``
decides whether it is usable.
"""

from __future__ import annotations

import re

from web.symbols import parse_ticker

# Latin symbols (NVDA, BRK.B, BTC-USD, GC=F) and numeric ones (600519,
# 000001.SZ, 0700.HK). Lookarounds keep the match off the middle of a word.
_TICKER_RE = re.compile(
    r"(?<![A-Za-z0-9])"
    r"(?:[A-Za-z]{1,6}(?:[.\-=][A-Za-z]{1,6})?|\d{4,6}(?:\.[A-Za-z]{2})?)"
    r"(?![A-Za-z0-9])"
)

_DATE_RE = re.compile(r"(?<!\d)(\d{4}-\d{2}-\d{2})(?!\d)")

# Words that look like symbols but are ordinary chat or market vocabulary.
_STOPWORDS = frozenset({
    "a", "an", "the", "and", "or", "but", "if", "then", "so", "to", "in", "on",
    "at", "of", "for", "from", "with", "without", "by", "as", "is", "are",
    "was", "were", "be", "been", "am", "it", "its", "this", "these", "those",
    "that", "my", "me", "we", "us", "you", "your", "please", "help", "hello",
    "hi", "hey", "ok", "okay", "yes", "no", "not", "can", "could", "would",
    "should", "will", "want", "need", "like", "just", "now", "today", "tomorrow",
    "recent", "recently", "latest", "new", "current", "stock", "stocks", "share",
    "shares", "market", "markets", "price", "prices", "trend", "trends", "chart",
    "charts", "report", "reports", "analysis", "analyze", "analyse", "check",
    "look", "view", "buy", "sell", "hold", "long", "short", "risk", "trade",
    "trading", "invest", "investment", "data", "fund", "funds", "fundamental",
    "fundamentals", "quant", "technical", "sentiment", "about", "what", "which",
    "when", "where", "who", "how", "why", "give", "show", "tell", "run", "start",
    "begin", "go", "let", "lets", "use", "using", "do", "does", "did", "make",
    "up", "down", "ai", "ml", "llm", "api", "web", "app", "fed", "gdp", "cpi",
    "sec", "ipo", "etf", "ceo", "usd", "cny", "rsi", "macd", "pe", "eps", "vs",
    "there", "here", "very", "much", "some", "any", "all", "one", "two",
    "three", "four", "five", "good", "bad", "great", "best", "top", "quick",
    "brief", "deep", "shallow", "level", "round", "rounds", "factor", "factors",
    "agent", "agents", "model", "models", "token", "tokens", "time", "day",
    "week", "month", "year", "world",
})


def find_ticker(message: str) -> str | None:
    """The ticker this message most likely refers to, canonicalised, or None.

    Candidates rank by how much they look like a symbol: an exchange suffix
    or dash wins over a bare number, which wins over a bare word; an
    all-caps spelling breaks ties. The data layer's validator has the last
    word, so a candidate it refuses is skipped.
    """
    best: tuple[float, str] | None = None
    for match in _TICKER_RE.finditer(message or ""):
        raw = match.group(0)
        if raw.lower() in _STOPWORDS:
            continue
        has_sep = any(sep in raw for sep in ".-=")
        numeric = raw[0].isdigit()
        # A bare 4-digit number is more likely a year than an HK code; without
        # a suffix only 6-digit A-share codes are taken as tickers.
        if numeric and not has_sep and len(raw) < 6:
            continue
        try:
            canonical = parse_ticker(raw)
        except ValueError:
            continue
        score = 3.0 if has_sep else (2.0 if numeric else 1.0)
        if len(raw) >= 2 and raw.isupper():
            score += 0.5
        if best is None or score > best[0]:
            best = (score, canonical)
    return best[1] if best else None


def find_date(message: str) -> str | None:
    """The first YYYY-MM-DD date written in the message, if any."""
    match = _DATE_RE.search(message or "")
    return match.group(1) if match else None
