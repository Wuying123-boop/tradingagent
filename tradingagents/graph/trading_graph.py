import hashlib
import json
import logging
import os
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

import tradingagents
from tradingagents.agents.context import build_instrument_context, resolve_instrument_identity
from tradingagents.agents.rating import run_rating
from tradingagents.dataflows.config import run_config, run_config_context, set_config
from tradingagents.dataflows.date_window import get_current_date, is_historical
from tradingagents.dataflows.symbols import safe_ticker_component
from tradingagents.default_config import DEFAULT_CONFIG
from tradingagents.llm_clients import create_tier_client, tier_provider
from tradingagents.memory import TradingMemoryLog, settlement
from tradingagents.memory.reflection import Reflector
from tradingagents.reporting import write_report_tree

from .checkpointer import checkpoint_step, clear_checkpoint, get_checkpointer, thread_id
from .conditional_logic import ConditionalLogic
from .propagation import Propagator
from .setup import GraphSetup

logger = logging.getLogger(__name__)


def _validate_trade_date(trade_date) -> str:
    """把运行日期规范化为不晚于今天的 ``YYYY-MM-DD`` 字符串。"""
    value = str(trade_date)
    try:
        canonical = datetime.strptime(value, "%Y-%m-%d").strftime("%Y-%m-%d") == value
    except ValueError:
        canonical = False
    if not canonical:
        raise ValueError(f"trade_date must be a date in YYYY-MM-DD format, got {trade_date!r}")
    if value > get_current_date():
        raise ValueError(f"trade_date cannot be in the future: {value}")
    return value


# 不影响运行产出内容的配置键：文件存放位置、是否启用检查点，
# 以及向供应商重试的频率。
_NOT_IN_SIGNATURE = frozenset({
    "results_dir", "data_cache_dir", "memory_log_path", "checkpoint_enabled", "llm_max_retries",
})


class TradingAgentsGraph:
    """编排整个交易 agent 框架的主类。"""

    def __init__(
        self,
        selected_analysts=("market", "social", "news", "fundamentals"),
        debug=False,
        config: dict[str, Any] = None,
        callbacks: list | None = None,
    ):
        """初始化交易 agent 图及其组件。

        参数：
            selected_analysts: 要包含的分析师类型列表
            debug: 是否以调试模式运行
            config: 配置字典。为 None 时使用默认配置
            callbacks: 可选的回调处理器列表（例如用于追踪 LLM/工具统计）
        """
        self.debug = debug
        self.config = config or DEFAULT_CONFIG
        self.callbacks = callbacks or []

        set_config(self.config)

        os.makedirs(self.config["data_cache_dir"], exist_ok=True)
        os.makedirs(self.config["results_dir"], exist_ok=True)

        extra = {"callbacks": self.callbacks} if self.callbacks else {}
        self.deep_thinking_llm = create_tier_client(self.config, "deep", **extra).get_llm()
        self.quick_thinking_llm = create_tier_client(self.config, "quick", **extra).get_llm()

        self.memory_log = TradingMemoryLog(self.config)

        self.conditional_logic = ConditionalLogic(
            max_debate_rounds=self.config["max_debate_rounds"],
            max_risk_discuss_rounds=self.config["max_risk_discuss_rounds"],
        )
        # 分析师每轮工具调用占两个图步骤，再加上首个回合与收尾回合；
        # 若轮次上限超过递归上限，运行会先在递归上限处被终结。
        max_tool_rounds, max_recur_limit = self.config["max_tool_rounds"], self.config["max_recur_limit"]
        if 2 * max_tool_rounds + 2 >= max_recur_limit:
            raise ValueError(
                f"max_tool_rounds={max_tool_rounds} needs max_recur_limit above {2 * max_tool_rounds + 2}"
            )
        self.graph_setup = GraphSetup(
            self.quick_thinking_llm,
            self.deep_thinking_llm,
            self.conditional_logic,
            max_tool_rounds,
        )

        self.propagator = Propagator(
            max_recur_limit=max_recur_limit,
        )
        self.reflector = Reflector(self.quick_thinking_llm)

        # 影响图结构的运行选择，保存下来用于检查点签名。
        self.selected_analysts = tuple(selected_analysts)

        # 搭建图：保留 workflow 以便之后带检查点重新编译。
        self.workflow = self.graph_setup.setup_graph(selected_analysts, memory_node=self._memory_step)
        self.graph = self.workflow.compile()
        self._checkpointer_ctx = None
        self._resuming = False

    def resolve_instrument_context(self, ticker: str, asset_type: str = "stock",
                                   trade_date: str | None = None) -> str:
        """解析一次 ticker 身份并返回完整的标的上下文。

        确定性的 yfinance 查询（带缓存、失败放行）被注入上下文字符串，
        让每个 agent 都锚定真实公司，而不是从价格图上臆想一个（#814）。
        propagate() 路径与 CLI 都会调用它，使解析出的身份无论从哪个入口
        都能到达整个图。
        """
        identity = resolve_instrument_identity(ticker)
        return build_instrument_context(ticker, asset_type, identity, trade_date)

    def _memory_as_of(self, trade_date) -> str | None:
        """过往上下文教训的点时间截断（#1251）。

        历史/回测运行（交易日早于今天）会把教训过滤为交易日当时已结算的条目。
        当日运行返回 None，即不启用过滤，使实时行为与迁移前的条目
        （没有记录结算日期）不受影响。
        """
        return str(trade_date) if is_historical(trade_date) else None

    def _run_signature(self, asset_type: str, portfolio=None) -> str:
        """一旦改变就必须让检查点失效的运行输入。

        这些值被并入检查点的 thread ID，使分析师选择、辩论/风险深度或资产模式
        不同时的恢复会从头开始，而不是悄悄接着上一个图跑（#1089）。
        配置的其余部分同样计入（供应商、模型、端点、语言、数据源、上限）：
        恢复的运行绝不能带着其他设置产出的报告。只有文件存放位置与重试策略除外。
        """
        settings = {k: v for k, v in self.config.items() if k not in _NOT_IN_SIGNATURE}
        digest = hashlib.sha256(json.dumps(settings, sort_keys=True, default=str).encode()).hexdigest()[:12]
        return "|".join([
            "analysts=" + ",".join(self.selected_analysts),
            f"debate={self.config['max_debate_rounds']}",
            f"risk={self.config['max_risk_discuss_rounds']}",
            f"asset={asset_type}",
            # None、空持仓簿与变化后的持仓簿是三种不同的运行。
            f"portfolio={portfolio.fingerprint() if portfolio is not None else 'none'}",
            # 图布局本身也计入：分析师串行时代的检查点会带着本图已不存在的
            # 待执行节点，而在 Memory Log 步骤之前保存的检查点恢复时会缺少教训。
            "analysts=parallel",
            "memory=parallel",
            f"settings={digest}",
        ])

    def propagate(self, company_name, trade_date, asset_type: str = "stock", portfolio=None):
        """在指定日期为某公司运行交易 agent 图。

        ``asset_type`` 在股票流水线（默认）与 #567 引入的加密流水线
        （``"crypto"``）之间选择——CLI 会根据 ticker 自动识别；
        编程调用方则显式传入。当配置里设置了 ``checkpoint_enabled`` 时，
        图会用单 ticker 的 SqliteSaver 重新编译，使崩溃的运行能在随后
        相同 ticker+日期的调用中从最后一个成功节点恢复。

        返回 ``(final_state, signal)``，其中 ``signal`` 是 5 档评级之一
        （Buy / Overweight / Hold / Underweight / Sell），或在决策没有可解析
        评级时为 ``"REVIEW"``（#1170）；在映射到 PortfolioRating 枚举之前，
        先用 ``tradingagents.agents.rating.is_review`` 判断。
        """
        trade_date = _validate_trade_date(trade_date)

        with run_config(self.config), \
                self.checkpoint_scope(company_name, trade_date, asset_type, portfolio) as thread_id_value:
            return self._run_graph(
                company_name, trade_date, asset_type=asset_type,
                checkpoint_thread_id=thread_id_value, portfolio=portfolio,
            )

    def begin_checkpoint(self, company_name, trade_date, asset_type: str = "stock", portfolio=None) -> str | None:
        """用单 ticker 检查点器重新编译图，并返回要注入 stream/invoke
        ``config`` 的 ``thread_id``（禁用检查点时返回 ``None``）。

        每次调用都要在 ``finally`` 中与 :meth:`end_checkpoint` 配对。
        ``propagate``（经由 :meth:`checkpoint_scope`）与 CLI 的流式路径都使用
        它，使 ``--checkpoint`` 真正能恢复（#1249）；此前这套设置只存在于
        ``propagate`` 内部，而 CLI 流式运行的是不带检查点器的图，开关形同虚设。
        """
        self._resuming = False
        if not self.config.get("checkpoint_enabled"):
            return None
        signature = self._run_signature(asset_type, portfolio)
        self._checkpointer_ctx = get_checkpointer(self.config["data_cache_dir"], company_name)
        saver = self._checkpointer_ctx.__enter__()
        self.graph = self.workflow.compile(checkpointer=saver)

        step = checkpoint_step(
            self.config["data_cache_dir"], company_name, str(trade_date), signature
        )
        self._resuming = step is not None
        if step is not None:
            logger.info("Resuming from step %d for %s on %s", step, company_name, trade_date)
        else:
            logger.info("Starting fresh for %s on %s", company_name, trade_date)
        return thread_id(company_name, str(trade_date), signature)

    def checkpoint_input(self, init_state):
        """传给 stream/invoke 的值：``None`` 表示恢复既有检查点，
        否则为全新运行的初始状态。

        LangGraph 以 ``None`` 调用时会恢复中断的 thread；若改为重新传入初始状态，
        它会经消息 reducer 追加进去，使恢复后的状态里消息重复（#1249）。
        """
        return None if self._resuming else init_state

    def end_checkpoint(self):
        """在带检查点的运行结束后恢复不带检查点器的普通图。"""
        if self._checkpointer_ctx is not None:
            self._checkpointer_ctx.__exit__(None, None, None)
            self._checkpointer_ctx = None
            self.graph = self.workflow.compile()
        self._resuming = False

    @contextmanager
    def checkpoint_scope(self, company_name, trade_date, asset_type: str = "stock", portfolio=None):
        """供 propagate 路径使用的 begin/end_checkpoint 上下文管理器形式。"""
        try:
            yield self.begin_checkpoint(company_name, trade_date, asset_type, portfolio)
        finally:
            self.end_checkpoint()

    def clear_checkpoint_on_success(self, company_name, trade_date, asset_type: str = "stock", portfolio=None):
        """丢弃已完成运行的检查点，让之后的运行从头开始（#1249）。"""
        if self.config.get("checkpoint_enabled"):
            clear_checkpoint(
                self.config["data_cache_dir"], company_name, str(trade_date),
                self._run_signature(asset_type, portfolio),
            )

    def run_settings(self) -> dict:
        """决定此图运行方式的设置，用于保存的报告与状态日志。

        采用白名单：端点（backend_url 可能携带凭据）、密钥与本地路径一律不记录。
        """
        cfg = self.config
        return {
            "version": tradingagents.__version__,
            "llm_provider": cfg.get("llm_provider"),
            "deep_think_provider": tier_provider(cfg, "deep") if cfg.get("llm_provider") else None,
            "deep_think_llm": cfg.get("deep_think_llm"),
            "quick_think_provider": tier_provider(cfg, "quick") if cfg.get("llm_provider") else None,
            "quick_think_llm": cfg.get("quick_think_llm"),
            "analysts": list(self.selected_analysts),
            "max_debate_rounds": cfg.get("max_debate_rounds"),
            "max_risk_discuss_rounds": cfg.get("max_risk_discuss_rounds"),
            "output_language": cfg.get("output_language"),
            "data_vendors": dict(cfg.get("data_vendors") or {}),
            "tool_vendors": dict(cfg.get("tool_vendors") or {}),
        }

    def save_reports(self, final_state, ticker, save_path=None, html=True) -> Path:
        """像 CLI 那样，为一次完成的运行写出报告树。

        编程调用方能得到与 CLI 完全相同的磁盘报告。可传入显式 ``save_path``，
        或默认放在 ``results_dir`` 下；除非 ``html`` 为 False，报告还会额外
        写成一张 HTML 页面。
        """
        if save_path is None:
            save_path = self.default_report_path(ticker)
        return write_report_tree(final_state, ticker, save_path, settings=self.run_settings(), html=html)

    def default_report_path(self, ticker) -> Path:
        """未另行指定时运行报告的存放位置：results_dir 下，以当前时间戳命名。"""
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        return Path(self.config["results_dir"]) / "reports" / f"{safe_ticker_component(ticker)}_{stamp}"

    def create_run_state(self, company_name, trade_date, asset_type: str = "stock", portfolio=None):
        """构建一次运行的初始状态；propagate() 与 CLI 都从这里开始。

        为每个 agent 注入解析好的标的身份（#814）。记忆日志的教训不在这里：
        图里的 Memory Log 步骤会与分析师们并行结算并加载它们（见 ``_memory_step``）。
        """
        trade_date = _validate_trade_date(trade_date)
        return self.propagator.create_initial_state(
            company_name,
            trade_date,
            asset_type=asset_type,
            instrument_context=self.resolve_instrument_context(company_name, asset_type, trade_date),
            portfolio_context=portfolio.render(company_name) if portfolio is not None else "",
        )

    def _memory_step(self, state):
        """图里的 Memory Log 步骤，与分析师们并行（#1428）：结算所有 ticker
        到期决策（#1445），然后返回交易日前已知的教训供组合经理使用（#1251）。

        结算需要抓取价格并让模型对每个决策写反思，因此它与分析师们并行运行，
        而不是先于它们。此处失败不会终止运行：分析师的工作会被保留，
        日志中已有的教训照常使用，报告里会说明哪些决策未能结算。
        """
        note = ""
        try:
            # 若另一次运行正在结算同一日志，就由它完成工作；本次继续往下走。
            done = self.settle_all_pending(wait=False)
            if done.failed:
                note = (f"{len(done.failed)} past decision(s) could not be settled this run "
                        "and stay pending.")
        except Exception as exc:
            logger.warning("Settling past decisions failed: %s", exc)
            note = f"Past decisions could not be settled this run ({type(exc).__name__}); they stay pending."
        try:
            past_context = self.memory_log.get_past_context(
                state["company_of_interest"], as_of=self._memory_as_of(state["trade_date"]))
        except Exception as exc:
            logger.warning("Reading the memory log failed: %s", exc)
            past_context = ""
            note = note or f"The memory log could not be read this run ({type(exc).__name__})."
        return {"past_context": past_context, "memory_note": note}

    def settle_pending(self, company_name) -> settlement.Settlement:
        """结算该 ticker 中持有窗口已开始交易（到期）的决策。

        运行会把所有已到期决策与分析师并行结算，因此本次运行自己的决策会保持
        待结算状态，直到之后的某次运行处理。已完成某 ticker 分析的调用方
        （回测扫描、定时任务）可调用本方法立即结算。返回已结算与失败的内容。
        """
        with run_config(self.config):
            return settlement.settle_pending(company_name, self.memory_log, self.reflector, self.config)

    def settle_all_pending(self, wait: bool = True) -> settlement.Settlement:
        """结算所有 ticker 中持有窗口已到期的决策（#1445）。

        面向 ticker 轮换的调度器：否则停止分析的 ticker 的决策会一直待结算，
        其教训也进不了之后的运行。``wait=False`` 时，不会等待同一日志上
        已在执行的结算过程。
        """
        with run_config(self.config):
            return settlement.settle_all_pending(self.memory_log, self.reflector, self.config, wait=wait)

    def record_decision(self, company_name, trade_date, final_state):
        """记录已完成的运行：写状态日志，并把决策记入记忆日志，
        供下次同一 ticker 运行反思。propagate() 与 CLI 都在此收尾。"""
        self._log_state(trade_date, final_state)
        decision = final_state.get("final_trade_decision")
        if not decision:
            logger.warning("No final decision for %s on %s; nothing added to the memory log",
                           company_name, trade_date)
            return
        self.memory_log.store_decision(
            ticker=company_name, trade_date=trade_date, final_trade_decision=decision,
            rating=run_rating(final_state),
        )

    def _run_graph(self, company_name, trade_date, asset_type: str = "stock",
                   checkpoint_thread_id: str | None = None, portfolio=None):
        """执行图，并把结果状态写入磁盘与记忆日志。"""
        init_agent_state = self.create_run_state(company_name, trade_date, asset_type, portfolio)
        args = self.propagator.get_graph_args()

        # 注入检查点 thread_id（来自 checkpoint_scope），使相同的
        # ticker+日期+图结构得以恢复；不同则从头开始（#1089）。
        if checkpoint_thread_id is not None:
            args.setdefault("config", {}).setdefault("configurable", {})["thread_id"] = checkpoint_thread_id

        # None 表示恢复既有检查点；传入 init_agent_state 则从头开始（#1249）。
        graph_input = self.checkpoint_input(init_agent_state)
        if self.debug:
            # 一个状态会重复它之前的消息，因此每条只打印一次（#1027）。
            final_state, printed = {}, set()
            for messages, state in self.stream_run(graph_input, **args):
                for msg in messages:
                    key = getattr(msg, "id", None) or (type(msg).__name__, getattr(msg, "content", None))
                    if key not in printed:
                        printed.add(key)
                        msg.pretty_print()
                if state is not None:
                    final_state.update(state)
        else:
            final_state = self.graph.invoke(graph_input, **args)

        self.record_decision(company_name, trade_date, final_state)

        # 成功完成后清除检查点，避免残留过期状态。
        self.clear_checkpoint_on_success(company_name, trade_date, asset_type, portfolio)

        return final_state, run_rating(final_state)

    def stream_run(self, graph_input, **args):
        """以 ``(messages, state)`` 对的形式流式输出一次运行。

        ``messages`` 是各 agent 的消息，包含分析师们的。``state`` 是顶层步骤
        之后运行的状态；对于分析师子图内部的步骤，它是该分析师提交后的报告，
        否则为 None。

        每个分析师都在自己的子图里工作，运行状态要等最慢的一位完成后才收录
        分析师们的报告，因此它们的消息与报告来自各自已完成步骤（"tasks"）
        的实时产出。
        """
        args = {**args, "stream_mode": ["values", "tasks"]}
        # 图的自身配置服务于每一次工具调用（与 propagate() 一致），
        # 即使此后进程级配置已经改变。每个步骤都在本次运行的上下文中执行，
        # 调用方在步骤之间保留自己的上下文。
        context = run_config_context(self.config)
        stream = context.run(self.graph.stream, graph_input, subgraphs=True, **args)
        try:
            while (step := context.run(next, stream, None)) is not None:
                namespace, mode, chunk = step
                if namespace:
                    result = chunk.get("result") if mode == "tasks" else None
                    if isinstance(result, dict):
                        report = {k: v for k, v in result.items() if k != "messages" and v}
                        if result.get("messages") or report:
                            yield result.get("messages", []), report or None
                elif mode == "values":
                    yield chunk.get("messages", []), chunk
        finally:
            context.run(stream.close)

    def _log_state(self, trade_date, final_state):
        """把运行的最终状态写成 JSON，放在该运行自己的 ticker 目录下。"""
        entry = {
            "company_of_interest": final_state["company_of_interest"],
            "trade_date": final_state["trade_date"],
            "market_report": final_state["market_report"],
            "sentiment_report": final_state["sentiment_report"],
            "news_report": final_state["news_report"],
            "fundamentals_report": final_state["fundamentals_report"],
            "investment_debate_state": {
                "bull_history": final_state["investment_debate_state"]["bull_history"],
                "bear_history": final_state["investment_debate_state"]["bear_history"],
                "history": final_state["investment_debate_state"]["history"],
                "current_response": final_state["investment_debate_state"][
                    "current_response"
                ],
            },
            "trader_investment_plan": final_state["trader_investment_plan"],
            "risk_debate_state": {
                "aggressive_history": final_state["risk_debate_state"]["aggressive_history"],
                "conservative_history": final_state["risk_debate_state"]["conservative_history"],
                "neutral_history": final_state["risk_debate_state"]["neutral_history"],
                "history": final_state["risk_debate_state"]["history"],
            },
            "investment_plan": final_state["investment_plan"],
            "final_trade_decision": final_state["final_trade_decision"],
            "final_rating": run_rating(final_state),
            "run_settings": self.run_settings(),
        }

        # 拒绝会逃逸出结果目录的 ticker。
        safe_ticker = safe_ticker_component(final_state["company_of_interest"])
        directory = Path(self.config["results_dir"]) / safe_ticker / "TradingAgentsStrategy_logs"
        directory.mkdir(parents=True, exist_ok=True)

        log_path = directory / f"full_states_log_{trade_date}.json"
        with open(log_path, "w", encoding="utf-8") as f:
            # 报告可以是任意语言，且此文件是给人读的。
            json.dump(entry, f, indent=4, ensure_ascii=False)
