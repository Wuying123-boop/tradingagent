"""从 CLI 执行一次分析：构建图、流式送入实时视图、保存报告。"""

import os
import sys
import time
import webbrowser
from functools import wraps
from pathlib import Path

import typer
from rich.live import Live

from cli.display import (
    ANALYST_ORDER,
    AnalystWallTimeTracker,
    apply_chunk_updates,
    classify_message_type,
    console,
    create_layout,
    display_complete_report,
    message_buffer,
    update_display,
)
from cli.selections import depth_from_env, get_user_selections, unattended_gaps
from cli.stats_handler import StatsCallbackHandler
from tradingagents.agents.rating import is_review, run_rating
from tradingagents.dataflows.symbols import safe_ticker_component
from tradingagents.default_config import DEFAULT_CONFIG
from tradingagents.graph.analyst_execution import (
    build_analyst_execution_plan,
)
from tradingagents.graph.trading_graph import TradingAgentsGraph


def _run_directory(config: dict, ticker: str, trade_date: str) -> Path:
    """本次运行的写入目录，ticker 会先按路径组件校验。

    其他所有拼接 ticker 的路径都会先校验；这里的值若为
    ".." 会把运行写到 results 目录之外。
    """
    return Path(config["results_dir"]) / safe_ticker_component(ticker) / trade_date


def _announce_checkpoint_state(graph, ticker: str, trade_date: str) -> None:
    """在用户能看到的地方说明本次运行是否恢复了已保存的运行。

    图会记录这件事，但 CLI 未配置日志，且实时视图独占屏幕，
    因此"恢复运行"此前不可见。
    """
    if getattr(graph, "_resuming", False):
        message_buffer.add_message(
            "System", f"Resuming the saved run for {ticker} on {trade_date}"
        )
    else:
        message_buffer.add_message("System", f"Starting fresh for {ticker} on {trade_date}")


def _build_run_config(selections: dict, checkpoint: bool | None) -> dict:
    """由交互式选择组装运行配置，遵循环境变量优先。

    轮数与检查点遵循"显式环境变量/标志优先"：DEFAULT_CONFIG 上由环境变量
    写入的值保持不变，除非用户在 CLI 上覆盖。
    """
    config = DEFAULT_CONFIG.copy()
    # 研究深度决定两个轮数，但显式的环境覆盖
    # （TRADINGAGENTS_MAX_DEBATE_ROUNDS / _MAX_RISK_ROUNDS）优先于
    # 交互式选择——保留环境变量写入的值（#977）。
    rounds = (("TRADINGAGENTS_MAX_DEBATE_ROUNDS", "max_debate_rounds"),
              ("TRADINGAGENTS_MAX_RISK_ROUNDS", "max_risk_discuss_rounds"))
    depth_was_asked = not depth_from_env()
    for env_var, key in rounds:
        if not os.environ.get(env_var):
            config[key] = selections["research_depth"]
        elif depth_was_asked:
            # 深度问题是问过的（仅当两者都已设置时跳过），
            # 所以说明答案的哪一半被环境变量覆盖了。
            console.print(
                f"[green]✓ {key} from environment:[/green] {config[key]} "
                f"(set by {env_var}, so the research depth you chose does not apply to it)"
            )
    config["quick_think_llm"] = selections["quick_think_llm"]
    config["deep_think_llm"] = selections["deep_think_llm"]
    config["backend_url"] = selections["backend_url"]
    config["llm_provider"] = selections["llm_provider"].lower()
    # 供应商特有的思考配置。只询问主供应商的；跑在其他供应商上的档位
    # 保留其配置值（#1440）。
    for key in ("google_thinking_level", "openai_reasoning_effort", "anthropic_effort"):
        if selections.get(key) is not None:
            config[key] = selections[key]
    config["output_language"] = selections.get("output_language", "English")
    # --checkpoint/--no-checkpoint 仅在显式给出时覆盖；省略该标志
    # 则保留 TRADINGAGENTS_CHECKPOINT_ENABLED / 默认值（#976）。
    if checkpoint is not None:
        config["checkpoint_enabled"] = checkpoint
    return config


def run_analysis(checkpoint: bool | None = None, portfolio=None, flags=None):
    flags = flags or {}
    # 没有终端就没有东西能回答提示：在任何模型被调用之前列出所有仍悬而未决
    # 的问题，而不是碰到第一个就停下。
    if not (sys.stdin and sys.stdin.isatty()):
        gaps = unattended_gaps(flags)
        if gaps:
            console.print("[red]No terminal to answer the setup questions. Set:[/red]")
            for gap in gaps:
                console.print(f"  {gap}")
            raise typer.Exit(code=1)

    selections = get_user_selections(flags)

    config = _build_run_config(selections, checkpoint)

    stats_handler = StatsCallbackHandler()

    # 把分析师选择规范到预定义顺序（选择是集合，顺序固定）
    selected_set = {analyst.value for analyst in selections["analysts"]}
    selected_analyst_keys = [a for a in ANALYST_ORDER if a in selected_set]
    analyst_execution_plan = build_analyst_execution_plan(selected_analyst_keys)
    analyst_wall_time_tracker = AnalystWallTimeTracker(analyst_execution_plan)

    graph = TradingAgentsGraph(
        selected_analyst_keys,
        config=config,
        debug=True,
        callbacks=[stats_handler],
    )

    message_buffer.init_for_analysis(selected_analyst_keys)

    # 记录开始时间，用于展示已耗时
    start_time = time.time()

    results_dir = _run_directory(config, selections["ticker"], selections["analysis_date"])
    results_dir.mkdir(parents=True, exist_ok=True)
    report_dir = results_dir / "reports"
    report_dir.mkdir(parents=True, exist_ok=True)
    log_file = results_dir / "message_tool.log"
    log_file.touch(exist_ok=True)

    def save_message_decorator(obj, func_name):
        func = getattr(obj, func_name)

        @wraps(func)
        def wrapper(*args, **kwargs):
            func(*args, **kwargs)
            timestamp, message_type, content = obj.messages[-1]
            content = content.replace("\n", " ")  # 把换行替换为空格
            with open(log_file, "a", encoding="utf-8") as f:
                f.write(f"{timestamp} [{message_type}] {content}\n")
        return wrapper

    def save_tool_call_decorator(obj, func_name):
        func = getattr(obj, func_name)

        @wraps(func)
        def wrapper(*args, **kwargs):
            func(*args, **kwargs)
            timestamp, tool_name, args = obj.tool_calls[-1]
            args_str = ", ".join(f"{k}={v}" for k, v in args.items())
            with open(log_file, "a", encoding="utf-8") as f:
                f.write(f"{timestamp} [Tool Call] {tool_name}({args_str})\n")
        return wrapper

    def save_report_section_decorator(obj, func_name):
        func = getattr(obj, func_name)

        @wraps(func)
        def wrapper(section_name, content):
            func(section_name, content)
            if section_name in obj.report_sections and obj.report_sections[section_name] is not None:
                content = obj.report_sections[section_name]
                if content:
                    file_name = f"{section_name}.md"
                    text = "\n".join(str(item) for item in content) if isinstance(content, list) else content
                    with open(report_dir / file_name, "w", encoding="utf-8") as f:
                        f.write(text)
        return wrapper

    message_buffer.add_message = save_message_decorator(message_buffer, "add_message")
    message_buffer.add_tool_call = save_tool_call_decorator(message_buffer, "add_tool_call")
    message_buffer.update_report_section = save_report_section_decorator(message_buffer, "update_report_section")

    layout = create_layout()

    # 备用屏幕让超出窗口高度的布局不必靠滚动来重绘；最终报告在本块结束后
    # 打印在正常屏幕上。
    with Live(layout, refresh_per_second=4, screen=True):
        # 初始展示
        update_display(layout, stats_handler=stats_handler, start_time=start_time)

        message_buffer.add_message("System", f"Selected ticker: {selections['ticker']}")
        if selections["asset_type"] != "stock":
            message_buffer.add_message("System", f"Detected asset type: {selections['asset_type']}")
        message_buffer.add_message(
            "System", f"Analysis date: {selections['analysis_date']}"
        )
        message_buffer.add_message(
            "System",
            f"Selected analysts: {', '.join(analyst.value for analyst in selections['analysts'])}",
        )
        update_display(layout, stats_handler=stats_handler, start_time=start_time)

        # 所有分析师同时启动。
        for spec in analyst_execution_plan.specs:
            message_buffer.update_agent_status(spec.agent_node, "in_progress")
            analyst_wall_time_tracker.mark_started(spec.key)
        update_display(layout, stats_handler=stats_handler, start_time=start_time)

        spinner_text = (
            f"Analyzing {selections['ticker']} on {selections['analysis_date']}..."
        )
        update_display(layout, spinner_text, stats_handler=stats_handler, start_time=start_time)

        # 与 propagate() 构建的初始状态相同，但带已解析的工具身份；
        # 图的 Memory Log 步骤会结算过往决策，并与分析师并行加载其经验。
        init_agent_state = graph.create_run_state(
            selections["ticker"], selections["analysis_date"], selections["asset_type"], portfolio
        )
        # 把回调传给图配置，用于追踪工具执行
        # （LLM 追踪通过 LLM 构造函数单独处理）
        args = graph.propagator.get_graph_args(callbacks=[stats_handler])

        # 用检查点器重新编译并注入 thread_id，使 --checkpoint
        # 在 CLI 路径上真正保存与恢复（#1249）；检查点禁用时为空操作。
        # 在下面的 finally 中拆除。
        checkpoint_tid = graph.begin_checkpoint(
            selections["ticker"], selections["analysis_date"], selections["asset_type"], portfolio
        )
        if checkpoint_tid is not None:
            args.setdefault("config", {}).setdefault("configurable", {})["thread_id"] = checkpoint_tid
            _announce_checkpoint_state(graph, selections["ticker"], selections["analysis_date"])

        # 流式执行分析。恢复运行时传入 None，让 LangGraph 继续被中断的运行，
        # 而不是重复追加初始状态（#1249）；try/finally 确保即使流失效
        # 也会拆除检查点器。
        trace = []
        try:
            for messages, chunk in graph.stream_run(graph.checkpoint_input(init_agent_state), **args):
                for message in messages:
                    msg_id = getattr(message, "id", None)
                    if msg_id is not None:
                        if msg_id in message_buffer._processed_message_ids:
                            continue
                        message_buffer._processed_message_ids.add(msg_id)

                    msg_type, content = classify_message_type(message)
                    if content and content.strip():
                        message_buffer.add_message(msg_type, content)

                    if hasattr(message, "tool_calls") and message.tool_calls:
                        for tool_call in message.tool_calls:
                            if isinstance(tool_call, dict):
                                message_buffer.add_tool_call(tool_call["name"], tool_call["args"])
                            else:
                                message_buffer.add_tool_call(tool_call.name, tool_call.args)

                if chunk is None:   # 分析师图内部的一步：只有消息
                    update_display(layout, stats_handler=stats_handler, start_time=start_time)
                    continue

                # 分析师状态、研究与交易团队、风险辩论：
                # 与桌面应用相同的步骤处理器。
                apply_chunk_updates(
                    message_buffer, chunk, wall_time_tracker=analyst_wall_time_tracker
                )

                update_display(layout, stats_handler=stats_handler, start_time=start_time)

                trace.append(chunk)

            # 流式块是各节点的增量，而非完整状态。合并它们，
            # 使运行过程中填充的每个报告字段都存在。
            final_state = {}
            for chunk in trace:
                final_state.update(chunk)

            # 干净完成：记录决策，然后丢弃本次运行的检查点，使之后的运行
            # 从头开始。流中途失败则两者都跳过，保留检查点供恢复。
            graph.record_decision(selections["ticker"], selections["analysis_date"], final_state)
            graph.clear_checkpoint_on_success(
                selections["ticker"], selections["analysis_date"], selections["asset_type"], portfolio
            )
        finally:
            # 无论如何都恢复不带检查点的普通图，即使失败。
            graph.end_checkpoint()

        for agent in message_buffer.agent_status:
            message_buffer.update_agent_status(agent, "completed")

        message_buffer.add_message(
            "System", f"Completed analysis for {selections['analysis_date']}"
        )
        message_buffer.add_message("System", analyst_wall_time_tracker.format_summary())

        for section in message_buffer.report_sections:
            if section in final_state:
                message_buffer.update_report_section(section, final_state[section])

        update_display(layout, stats_handler=stats_handler, start_time=start_time)

    # 分析后的提示（在 Live 上下文之外，交互更干净）
    console.print("\n[bold cyan]Analysis Complete![/bold cyan]\n")

    # 没人能读懂的决策不算一个仓位。在这里明说，
    # 而不是让这次运行看起来像正常结果。
    if is_review(run_rating(final_state)):
        console.print(
            "[yellow]No rating could be read from the final decision, so this run "
            "is recorded for review rather than as a position. Re-run, or read the "
            "decision text below and judge it yourself.[/yellow]\n"
        )
    console.print(f"[dim]{analyst_wall_time_tracker.format_summary()}[/dim]")

    _offer_reports(final_state, graph, selections["ticker"],
                   save=flags.get("save"), show=flags.get("show"), html=flags.get("html"))


def _yes(question: str) -> bool:
    return typer.prompt(question, default="Y").strip().upper() in ("Y", "YES", "")


def _graphical_browser():
    """在本机用独立窗口打开页面的浏览器；没有则返回 None。

    通过 SSH 时页面在远端机器上，而终端浏览器（lynx、w3m、elinks）
    会接管终端，因此两者都不提供。
    """
    if os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_TTY"):
        return None
    try:
        browser = webbrowser.get()
    except webbrowser.Error:
        return None
    if type(browser) is webbrowser.GenericBrowser or isinstance(browser, webbrowser.Elinks):
        return None
    return browser


def _open_page(page: Path) -> None:
    """主动询问是否在浏览器窗口中打开已保存的页面，打不开时告知其位置。"""
    browser = _graphical_browser()
    if browser is None or not _yes("Open it in your browser?"):
        return
    try:
        opened = browser.open(page.as_uri())
    except (webbrowser.Error, OSError):
        opened = False
    if not opened:
        console.print(f"  [dim]Could not open a browser; the page is at:[/dim] {page}")


def _offer_reports(final_state, graph, ticker, save=None, show=None, html=None):
    """保存报告树并展示；``save``/``show``/``html`` 给出时直接代答相应问题。

    保存的报告默认包含 HTML 页面，除非 ``html`` 为 False。在提示处回答保存
    问题的人还会被问到页面并收到打开邀请；由标志代答保存问题的运行则两者都不问。
    """
    asked = save is None
    if asked:
        save = typer.prompt("Save report?", default="Y").strip().upper() in ("Y", "YES", "")
    if save:
        # 放在 results_dir 而非工作目录下：在 Docker 中工作目录位于容器内部，
        # 报告会随容器消失，而 results_dir 是挂载卷，本次运行其余部分本就写入那里。
        save_path = graph.default_report_path(ticker)
        if asked:   # 在提示处回答的人可以另选文件夹
            save_path = Path(typer.prompt(
                "Save path (press Enter for default)", default=str(save_path)
            ).strip())
        if html is None:
            html = _yes("Also save it as an HTML page?") if asked else True
        saved = False
        try:
            report_file = graph.save_reports(final_state, ticker, save_path, html=html)
            saved = True
            console.print(f"\n[green]✓ Report saved to:[/green] {save_path.resolve()}")
            console.print(f"  [dim]Complete report:[/dim] {report_file.name}")
        except Exception as e:
            console.print(f"[red]Error saving report: {e}[/red]")
        if saved and html:
            page = (save_path / "complete_report.html").resolve()
            console.print(f"  [dim]HTML report:[/dim] {page.name}")
            if asked:
                _open_page(page)

    if show is None:
        show = typer.prompt("\nDisplay full report on screen?", default="Y").strip().upper() in ("Y", "YES", "")
    if show:
        display_complete_report(final_state)
