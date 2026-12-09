"""反思：把已结算决策的结果变成一条简短教训，供后续运行使用。"""

from typing import Any


class Reflector:
    """负责对交易决策进行反思。"""

    def __init__(self, quick_thinking_llm: Any):
        """用 LLM 初始化反思器。"""
        self.quick_thinking_llm = quick_thinking_llm

    def _system_prompt(self, holding_days: int) -> str:
        """供 reflect_on_final_decision 使用的简洁 prompt（已结算的记忆日志条目）。

        输出 2-4 句纯文本，紧凑到可以重新注入未来的 agent prompt
        而不会膨胀上下文窗口。之所以点明窗口时长，是因为它界定了结果能说明什么：
        为几个月写的论点不会被一周的行情推翻，而忽略这一差异的教训
        会被后续运行当作板上钉钉的失败来读取。
        """
        return (
            "你是一名交易分析师，现在结果已知，请回顾自己过去的决策。\n"
            f"该结果覆盖分析日之后第一个收盘价起的 {holding_days} 个交易日，"
            "这可能短于该决策原本针对的时间跨度。\n"
            "请写正好 2-4 句纯文本（不要项目符号、不要标题、不要 markdown）。\n\n"
            "按顺序覆盖：\n"
            f"1. 这 {holding_days} 天的 alpha 说明了方向判断的什么（引用具体数字），"
            "如果窗口太短不足以判断该逻辑，请直接说明。\n"
            "2. 这一窗口支持或削弱了投资逻辑的哪一部分。\n"
            "3. 一条可应用到下一次类似分析的具体教训。\n\n"
            "请具体而简洁。你的输出会原样存入记忆日志，并被未来的分析师重新阅读，"
            "所以每个字都必须值得保留。"
        )

    def reflect_on_final_decision(
        self,
        final_decision: str,
        raw_return: float,
        alpha_return: float,
        benchmark_name: str = "SPY",
        holding_days: int = 5,
    ) -> str:
        """带着结果上下文，对最终交易决策做一次反思调用。

        在待结算决策被结算时使用。final_trade_decision 已综合了全部分析师
        洞见，因此无需额外的市场上下文。``benchmark_name`` 是 alpha 行使用的
        标签（例如美股 ticker 用 ``"SPY"``，``.T`` 上市用 ``"^N225"``）；
        默认 SPY，供尚未改为透传基准的调用方使用。
        """
        messages = [
            ("system", self._system_prompt(holding_days)),
            (
                "human",
                (
                    f"{holding_days} 个交易日的原始收益：{raw_return:+.1%}\n"
                    f"相对 {benchmark_name} 的 alpha：{alpha_return:+.1%}\n\n"
                    f"最终决策：\n{final_decision}"
                ),
            ),
        ]
        return self.quick_thinking_llm.invoke(messages).content
