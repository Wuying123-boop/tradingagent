"""量化因子分析师：为辩论提供自适应轮动策略（Adaptive Rotation）的信号。

与情绪分析师类似，本节点不调用任何工具：它先确定性地计算输入——
FinRL 自适应轮动引擎对该代码给出的目标权重、分组排名与市场状态，
外加策略近期曲线的简化回放——然后让模型把这些证据转写成
供研究员辩论使用的报告。报告中的每个数字都来自计算块；
模型负责解读，不负责计算。

当计算失败时（FinRL 检出缺失、供应商数据缺口、引擎错误），
节点仍然成功返回，报告字段携带缺失数据标记，
因此量化因子故障绝不会中断整次运行。
"""

from langchain_core.messages import AIMessage
from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder

from tradingagents.agents.context import get_instrument_context_from_state, get_language_instruction
from tradingagents.agents.structured import NO_EXTERNAL_TOOLS
from tradingagents.dataflows.config import get_config
from tradingagents.quant_factor import (
    QuantFactorError,
    compute_quant_factor,
    get_strategy_curve_stats,
    render_factor_report,
)

# 本分析师没有工具循环：其输入在调用模型之前已确定性计算完成。
TOOLS: tuple = ()


def create_quant_factor_analyst(llm):
    """为交易图创建量化因子分析师节点。

    计算自适应轮动因子与曲线统计，渲染成确定性的 markdown 证据块，
    然后要求模型仅依据该证据块撰写分析师报告，不引入其他内容。
    """

    def quant_factor_analyst_node(state):
        ticker = state["company_of_interest"]
        trade_date = state["trade_date"]
        instrument_context = get_instrument_context_from_state(state)
        cfg = get_config().get("quant_factor", {})

        # 【确定性计算】先算因子与策略曲线统计；任何失败都降级为缺失标记，
        # 不让一个量化因子的故障中断整次分析。
        try:
            result = compute_quant_factor(ticker, trade_date, cfg)
            curve_stats = get_strategy_curve_stats(trade_date, cfg)
            evidence = render_factor_report(result, curve_stats, ticker, trade_date)
        except QuantFactorError as exc:
            missing = (
                f"（本次运行没有量化因子报告：{exc}）"
            )
            return {
                "messages": [AIMessage(content=missing)],
                "quant_factor_report": missing,
            }

        # 【角色 Prompt】模型只负责转写与解读给定的证据块；所有数字必须原样
        # 来自证据，禁止自行计算或补充任何来源之外的数字。
        system_message = f"""你是一支交易研究团队中的量化因子分析师。下面是关于 {ticker} 在一套自适应资产轮动策略（多资产动量 + 基于市场状态的风险约束）中所处位置的一次确定性计算快照，以及该策略近期简化回放曲线的汇总统计。

<start_of_quant_factor_evidence>
{evidence}
<end_of_quant_factor_evidence>

## 规则

1. **只使用上面的数字。** 报告中的每一个数字都必须原样出现在证据块中。不要计算新的统计量，不要用不同的方式四舍五入，不要添加任何其他来源的价格、日期或百分比，也不要猜测策略在证据块所述范围之外“本来会”怎么做。
2. **做解读，不要重算。** 解释该因子对 {ticker} 投资逻辑（多空研究员即将辩论的对象）意味着什么：轮动策略是否持有该代码、持有权重是多少、其资产组是否受青睐、组内动量排名如何，以及当前市场状态与风险约束允许什么。同时把策略曲线统计读作该因子家族近期是否有效的证据。
3. **说明局限。** 证据块的数据来源部分列出了简化之处（按周回放、每周重新初始化引擎状态、不含交易成本、yfinance 日线收盘价）。请把这些限制带入报告，不要把该因子呈现为价格预测。
4. **守住边界。** 这只是若干分析师报告中的一项量化输入；交易决策由其他 agent 做出。请把结论表述为信号强度与背景，而不是买入/卖出建议。

写一份聚焦的报告（几个与证据块结构相呼应的简短小节），让研究员能在辩论中直接引用。{get_language_instruction()}"""

        prompt = ChatPromptTemplate.from_messages(
            [
                (
                    "system",
                    "你是一名乐于助人的 AI 助手，与其他助手协作完成任务。"
                    " 只报告数据支持的内容；交易决策由其他 agent 做出。"
                    " 今天是 {current_date}；所有分析都以它为“现在”。{instrument_context}"
                    " " + NO_EXTERNAL_TOOLS +
                    "\n{system_message}",
                ),
                MessagesPlaceholder(variable_name="messages"),
            ]
        )
        prompt = prompt.partial(system_message=system_message)
        prompt = prompt.partial(current_date=trade_date)
        prompt = prompt.partial(instrument_context=instrument_context)

        formatted_messages = prompt.format_messages(messages=state["messages"])
        report_text = llm.invoke(formatted_messages).content

        return {
            "messages": [AIMessage(content=report_text)],
            "quant_factor_report": report_text,
        }

    return quant_factor_analyst_node
