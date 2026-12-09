"""记忆日志：每个决策按下达时记录下来，对照市场结算，并进行反思。

``log`` 保存条目，``settlement`` 在决策的持有窗口交易完毕后测量其收益，
``reflection`` 把该结果变成同一 ticker 下一次运行读到的教训。
"""

from tradingagents.memory.log import TradingMemoryLog

__all__ = ["TradingMemoryLog"]
