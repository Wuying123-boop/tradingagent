"""各 agent 共用的 prompt 上下文：标的身份、输出语言和组合。"""

import functools
import logging
from collections.abc import Mapping
from typing import Any

from tradingagents.dataflows.date_window import is_historical
from tradingagents.dataflows.vendors.yahoo.fundamentals import get_company_profile

logger = logging.getLogger(__name__)


def get_language_instruction() -> str:
    """返回按配置的输出语言生成的 prompt 指令。

    英语（默认）时返回空字符串，不消耗额外 token。适用于所有输出会进入
    保存报告的 agent——分析师、研究员、辩手、研究经理、交易员和组合经理——
    非英语运行会产生完整本地化的报告，而不是中英混杂。
    """
    from tradingagents.dataflows.config import get_config
    lang = get_config().get("output_language", "English")
    if lang.strip().lower() == "english":
        return ""
    # 带标签的行由程序读取，所以保留英文标签和取值：被翻译的评级行只会给
    # 读者留下需要自己搜寻的文字，而一句否定的评级（“not a Sell”）
    # 会被读成实际结论（#1435）。
    return (
        f" 请用{lang}撰写你的完整回复，但格式要求的带标签行"
        f"（\"**Rating**:\" 行、\"FINAL TRANSACTION PROPOSAL:\" 行）除外："
        f"这些行的标签和取值必须保持英文，严格按照规定书写。"
    )


def opponent_argument_or_opening(text: str, opponent: str) -> str:
    """对手的最新论点；为空时返回一个明确的“开场”标记。

    每轮辩论的第一位发言者会收到空的对手回应；把它插进“反驳对手”的 prompt
    会让模型编造对方的立场。改为返回清晰的“尚未发言”标记，
    让它用自己的论点开场（#1176）。
    """
    text = (text or "").strip()
    if text:
        return text
    return f"（{opponent}尚未发言——请你先陈述自己的论点，开启本场辩论。）"


def _clean_identity_value(value: Any) -> str | None:
    """返回去除首尾空白的字符串；空值或占位符类值返回 None。"""
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    if not cleaned or cleaned.lower() in {"none", "n/a", "nan", "null"}:
        return None
    return cleaned


def resolve_instrument_identity(ticker: str) -> dict:
    """解析某个 ticker 的确定性身份元数据（公司名、板块……）。

    它的存在是为了阻止流水线在图表形态暗示了错误行业时幻觉出*另一家*公司
    （#814）：没有基准真相的名字，市场分析师会把价格走势套进某个叙事，
    编造一个身份，再级联污染每一个下游 agent。

    设计上尽最大努力：yfinance 不可用、被限流或不认识该 ticker 时返回 ``{}``，
    调用方回退到仅含代码的上下文，而不是在分析开始前就失败。
    成功的答案会缓存到进程；失败的查找下次还会再问。

    身份与价格路径拉取的是同一个标的（``XAUUSD`` -> ``GC=F``，#983）。
    """
    try:
        return _identity(ticker)
    except Exception as exc:  # noqa: BLE001 — 失败也放行，绝不阻塞运行
        logger.debug("Could not resolve instrument identity for %s: %s", ticker, exc)
        return {}


@functools.lru_cache(maxsize=256)
def _identity(ticker: str) -> dict:
    """供应商为 ``ticker`` 提供的身份字段；查找失败时抛异常。"""
    info = get_company_profile(ticker)
    identity: dict[str, str] = {}
    company_name = _clean_identity_value(info.get("longName")) or _clean_identity_value(
        info.get("shortName")
    )
    if company_name:
        identity["company_name"] = company_name
    for source_key, target_key in (
        ("sector", "sector"),
        ("industry", "industry"),
        ("exchange", "exchange"),
        ("quoteType", "quote_type"),
    ):
        value = _clean_identity_value(info.get(source_key))
        if value:
            identity[target_key] = value
    return identity


def build_instrument_context(
    ticker: str,
    asset_type: str = "stock",
    identity: Mapping[str, str] | None = None,
    trade_date: str | None = None,
) -> str:
    """描述确切的标的，让 agent 保持身份与代码不变。

    提供 ``identity`` 时（通过 :func:`resolve_instrument_identity` 确定性解析），
    公司名和业务分类会被注入，让 agent 锚定真实公司，而不是把价格图表
    套到另一家公司上（#814）。

    该资料没有历史版本：它描述的是今天的公司。更早日期的运行只会得到当前
    名称，作为区分公司与别家的手段，而非它当时的名字；它今天所属的板块、
    行业或交易所不会给出，因为分析日当时可能并不如此。
    """
    is_crypto = asset_type == "crypto"
    instrument_label = "资产" if is_crypto else "标的"
    context = (
        f"本次要分析的{instrument_label}是 `{ticker}`。"
        "所有工具都服务于这一标的；在每一份报告和推荐中都必须使用这个精确代码，"
        "并保留交易所后缀（例如 `.TO`、`.L`、`.HK`、`.T`、`-USD`）。"
    )

    identity = identity or {}
    name = identity.get("company_name") or identity.get("name")
    label = "名称" if is_crypto else "公司"
    details = []
    if is_historical(trade_date):
        if name:
            details.append(
                f"{label}：{name}（这是它当前的名字，仅用于识别该标的；"
                f"在 {trade_date} 它可能用过别的名称）"
            )
    else:
        if name:
            details.append(f"{label}：{name}")
        sector, industry = identity.get("sector"), identity.get("industry")
        if sector and industry:
            details.append(f"业务分类：{sector} / {industry}")
        elif sector:
            details.append(f"所属板块：{sector}")
        elif industry:
            details.append(f"所属行业：{industry}")
        if identity.get("exchange"):
            details.append(f"交易所：{identity['exchange']}")

    if details:
        context += (
            f"已确认的标的身份：{'；'.join(details)}。"
            "除非某个工具的结果明确推翻这一身份，否则不要替换成其他公司或代码。"
        )

    if is_crypto:
        context += (
            "请把它当作加密资产而非公司来分析，不要假定公司基本面数据可用。"
        )
    return context


def get_instrument_context_from_state(state: Mapping[str, Any]) -> str:
    """返回当前运行的标的上下文。

    优先使用运行开始时计算一次并存入 state 的身份解析结果
    （见 ``TradingAgentsGraph.resolve_instrument_context``）。
    state 没有携带时回退到仅含代码的上下文——不做网络查询——
    因此调用方永远不会被迫在图执行中间发起 yfinance 调用。
    """
    context = state.get("instrument_context")
    if isinstance(context, str) and context.strip():
        return context
    return build_instrument_context(
        str(state["company_of_interest"]),
        state.get("asset_type", "stock"),
    )


def report_or_absent(text: str, source: str) -> str:
    """分析师报告，或一个说明它从未生成的标记。

    分析师未被选中、拒绝回答或什么都没返回时，报告为空。把它插进带标签的
    章节，会把“缺失”呈现为“空白结论”，读取方 agent 会凭空填充，
    就像空的对手论点曾经诱发编造的反驳一样（#1176）。
    """
    text = (text or "").strip()
    if text:
        return text
    return f"（本次运行没有{source}报告：它属于不可用，而不是内容为空的结论。）"


def get_portfolio_context_from_state(state: Mapping[str, Any]) -> str:
    """返回调用方的组合块，或一个说明未提供的提示。

    没有组合上下文的运行不得读作空仓：否则 agent 会按调用方一无所有来
    定仓位，那是对一个我们从未被告知的账户作出的断言。
    """
    context = state.get("portfolio_context")
    if isinstance(context, str) and context.strip():
        return context
    return (
        "组合上下文：未提供。你不知道调用方当前的持仓与现金，"
        "因此不要假定其账户是空仓；请给出方向和仓位建议，"
        "并让调用方能够套用到自己的实际持仓上。"
    )
