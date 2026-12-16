"""量化因子分析师：像其他分析师一样通过工具获取自适应轮动证据并撰写报告。

本节点不再在调用模型前把证据写死进提示，而是把确定性的因子计算包装成
``get_quant_factor_report`` 工具：模型先调用工具取得证据块，再依据它写报告。
这与技术面/新闻/基本面分析师的工具循环一致——同样的 ``take_turn``、
同样的工具轮次上限与收尾逻辑。

工具内部完成全部计算；模型只负责解读与转写，不得自行计算或补充数字。
计算失败时工具返回缺失说明而不是抛错，报告字段仍会写入，整次分析不会
因量化因子故障而中断。
"""

from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder

from tradingagents.agents.analysts.turn import take_turn
from tradingagents.agents.context import get_instrument_context_from_state, get_language_instruction
from tradingagents.agents.tools import get_quant_factor_report

# 【可用工具】量化因子只有这一个证据工具：它一次返回因子快照与策略曲线统计。
# 工具节点也用同一元组构建。
TOOLS = (get_quant_factor_report,)


def create_quant_factor_analyst(llm):
    """为交易图创建量化因子分析师节点（带工具循环）。"""

    def quant_factor_analyst_node(state):
        current_date = state["trade_date"]
        instrument_context = get_instrument_context_from_state(state)

        # 【角色 Prompt】要求模型先取证据、再解读；所有数字必须来自工具输出。
        system_message = (
            """你是一支交易研究团队中的量化因子分析师。你的任务是为本次分析的标的获取自适应资产轮动策略（多资产动量 + 基于市场状态的风险约束）给出的量化信号，并据此撰写一份供多空研究员辩论引用的报告。

## 工作方式

1. **先取证据。** 在写任何内容之前，必须调用 `get_quant_factor_report` 工具。它返回该标的在策略中的目标权重、资产分组排名、组内动量 Z-score、市场状态与风险约束，以及策略近期曲线的简化回放统计。
2. **只使用工具返回的数字。** 报告中的每一个数字都必须原样出现在工具输出中。不要计算新的统计量，不要用不同的方式四舍五入，不要添加任何其他来源的价格、日期或百分比，也不要猜测策略在所述范围之外“本来会”怎么做。
3. **做解读，不要重算。** 解释该因子对标的投资逻辑（多空研究员即将辩论的对象）意味着什么：轮动策略是否持有该代码、权重是多少、其资产组是否受青睐、组内动量排名如何，以及当前市场状态与风险约束允许什么。把策略曲线统计读作该因子家族近期是否有效的证据。
4. **如实说明缺失。** 如果工具返回“本次运行没有量化因子报告”，请在报告中明确写出这一缺失及其原因，不要编造任何替代数字；报告仍应给出“该缺口对本次分析意味着什么”的简短说明。
5. **说明局限。** 工具输出末尾列出了简化之处（按周回放、每周重新初始化引擎状态、不含交易成本、行情来自数据层日线收盘价）。请把这些限制带入报告，不要把该因子呈现为价格预测。
6. **守住边界。** 这只是若干分析师报告中的一项量化输入；交易决策由其他 agent 做出。请把结论表述为信号强度与背景，而不是买入/卖出建议。

写一份聚焦的报告，结构与工具输出相呼应（因子快照 → 分组与排名 → 市场状态 → 策略曲线 → 数据局限），并在末尾附一张关键要点 Markdown 表格，便于研究员直接引用。"""
            + get_language_instruction()
        )

        # 【消息模板】system 提示 = 通用协作指令 + 具体角色提示；
        # MessagesPlaceholder 负责注入工具调用历史。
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

        prompt = prompt.partial(system_message=system_message)
        prompt = prompt.partial(tool_names=", ".join(tool.name for tool in TOOLS))
        prompt = prompt.partial(current_date=current_date)
        prompt = prompt.partial(instrument_context=instrument_context)

        # 【执行回合】允许模型调用工具；take_turn 返回本轮消息与最终报告文本。
        result, report = take_turn(prompt, llm, TOOLS, state["messages"])

        return {
            "messages": [result],
            "quant_factor_report": report,
        }

    return quant_factor_analyst_node
