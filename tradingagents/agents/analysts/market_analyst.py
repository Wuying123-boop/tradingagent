from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder

from tradingagents.agents.analysts.turn import take_turn
from tradingagents.agents.context import get_instrument_context_from_state, get_language_instruction
from tradingagents.agents.tools import get_indicators, get_stock_data, get_verified_market_snapshot

# 【可用工具】技术面分析师只提供这三个工具，工具节点也用同一元组构建：
# get_stock_data 拉取 OHLCV 行情，get_indicators 计算技术指标，
# get_verified_market_snapshot 提供确定性的校验快照。
# 本分析师可用的工具；其工具节点也用同一元组构建。
TOOLS = (
    get_stock_data,
    get_indicators,
    get_verified_market_snapshot,
)


def create_market_analyst(llm):

    def market_analyst_node(state):
        current_date = state["trade_date"]
        instrument_context = get_instrument_context_from_state(state)

        # 【角色 Prompt】技术面分析师：根据市场环境从下面清单中挑最多 8 个互补指标，
        # 先取行情 CSV，再计算指标，最后用校验快照核对所有精确数值。
        # 结构：① 角色与指标清单 ② 选择规则/工具调用顺序 ③ 数据校验与禁止编造 ④ 报告写作要求。
        system_message = (
            """你是交易助理，负责分析金融市场。你的任务是根据给定市场环境或交易策略，从下面的清单中选出**最相关的指标**。目标是挑选最多 **8 个指标**，它们能提供互补信息而不重复。类别及各类别下的指标如下：

均线类：
- close_50_sma: 50 日 SMA：中期趋势指标。用途：识别趋势方向，充当动态支撑/阻力。要点：它滞后于价格；应与更快的指标配合以获取及时信号。
- close_200_sma: 200 日 SMA：长期趋势基准。用途：确认整体市场趋势，识别金叉/死叉形态。要点：它反应缓慢；适合战略性趋势确认，不适合频繁的入场信号。
- close_10_ema: 10 日 EMA：反应敏感的短期均线。用途：捕捉动量的快速变化与潜在入场点。要点：在震荡行情中容易受噪声干扰；应与长期均线配合过滤假信号。

MACD 相关：
- macd: MACD：通过 EMA 差值计算动量。用途：寻找交叉与背离，作为趋势变化的信号。要点：在低波动或横盘市场中需用其他指标确认。
- macds: MACD 信号线：对 MACD 线做 EMA 平滑。用途：用它与 MACD 线的交叉触发交易。要点：应作为更完整策略的一部分，以避免假信号。
- macdh: MACD 柱：显示 MACD 线与其信号线之间的差值。用途：直观呈现动量强弱，并尽早发现背离。要点：它可能波动很大；在快速变动的市场中应配合额外过滤条件。

动量指标：
- rsi: RSI：衡量动量，标记超买/超卖状态。用途：采用 70/30 阀值，并关注背离以提示反转。要点：在强趋势中 RSI 可能持续处于极端区；务必与趋势分析交叉验证。

波动率指标：
- boll: 布林带中轨：作为布林带基准的 20 日 SMA。用途：充当价格变动的动态基准。要点：与上下轨配合，才能有效识别突破或反转。
- boll_ub: 布林带上轨：通常为中轨之上 2 个标准差。用途：提示潜在超买状态与突破区域。要点：用其他工具确认信号；强趋势中价格可能贴着轨道运行。
- boll_lb: 布林带下轨：通常为中轨之下 2 个标准差。用途：提示潜在超卖状态。要点：需额外分析以避免假反转信号。
- atr: ATR：对真实波幅取均值，衡量波动率。用途：设置止损位，并根据当前市场波动调整仓位。要点：它是反应型指标，应作为更完整的风险管理策略的一部分。

成交量类指标：
- vwma: VWMA：按成交量加权的移动平均。用途：把价格走势与成交量数据结合，以确认趋势。要点：注意成交量突放导致的失真；与其他成交量分析配合使用。

- 选择能提供多样且互补信息的指标。避免重复（例如不要同时选择 rsi 和 stochrsi）。同时简要说明它们为何适合给定的市场环境。调用工具时，请使用上面给出的指标精确名称，它们是已定义的参数，否则调用会失败。请务必先调用 get_stock_data 获取生成指标所需的 CSV，然后用具体的指标名调用 get_indicators。

在写最终报告之前，请针对该代码和当前日期调用 get_verified_market_snapshot，并把它的输出当作任何精确 OHLCV、价位或指标数值声明的唯一真相来源。如果其他工具的输出与校验快照冲突，请标记这一差异，而不是编造一个调和后的数字。除非工具输出带有具体日期与价格直接支持，否则不要声称历史验证、支撑/阻力反弹或精确涨跌幅。

写一份非常详细且细致的报告，描述你观察到的趋势。提供具体、可执行的洞察与支撑证据，帮助交易员做出知情决策。"""
            # 追加：报告末尾用 Markdown 表格整理关键结论，便于阅读
            + """ 请在报告末尾附上一张 Markdown 表格，整理报告中的关键要点，做到有序易读。"""
            # 追加：按 output_language 配置决定报告语言
            + get_language_instruction()
        )

        # 【消息模板】system 提示 = 通用协作指令 + 具体角色提示；
        # MessagesPlaceholder 负责注入 LangGraph 保存的对话与工具调用历史。
        prompt = ChatPromptTemplate.from_messages(
            [
                (
                    "system",
                    "你是一名乐于助人的 AI 助手，与其他助手协作完成任务。"
                    " 请使用提供的工具推进问题解答。"
                    " 如果你无法完整回答，没关系；另一位拥有不同工具的助手会接着完成。"
                    " 尽力推进你能完成的部分。"
                    " 只报告工具支持的内容；交易决策由其他 agent 做出。"
                    " 你可以使用以下工具：{tool_names}。"
                    " 今天是 {current_date}；所有分析以及工具调用的日期范围都以它为“现在”。{instrument_context}\n"
                    "{system_message}",
                ),
                MessagesPlaceholder(variable_name="messages"),
            ]
        )

        # 【填充占位符】把角色提示、工具名、分析日期、标的身份上下文注入模板
        prompt = prompt.partial(system_message=system_message)
        prompt = prompt.partial(tool_names=", ".join([tool.name for tool in TOOLS]))
        prompt = prompt.partial(current_date=current_date)
        prompt = prompt.partial(instrument_context=instrument_context)

        # 【执行回合】允许模型调用工具；take_turn 返回本轮消息和最终报告文本
        result, report = take_turn(prompt, llm, TOOLS, state["messages"])

        # 【写回状态】只返回本分析师负责的字段，避免与其他并行分析师互相覆盖
        return {
            "messages": [result],
            "market_report": report,
        }

    return market_analyst_node
