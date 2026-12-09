"""供窗口 web 视图使用的报告页与 markdown 页。

完成的报告用项目自己的页面（``tradingagents.report_html``），并固定为
浅色调色板，即使系统处于深色模式也能与浅色窗口融为一体。markdown 预览
（正在撰写的分节、记忆日志、已保存的 .md）使用同一调色板。模型产生的
原始 HTML 一律不渲染：两条 markdown 路径都关闭了 raw HTML，与项目的
报告页一致。
"""

from __future__ import annotations

import json
from datetime import datetime
from html import escape
from pathlib import Path

from markdown_it import MarkdownIt

from tradingagents.report_html import render_report
from tradingagents.reporting import report_parts

# 报告各分节在窗口中的名称。
SECTION_TITLES = {
    "market_report": "技术面分析",
    "sentiment_report": "情绪面分析",
    "news_report": "新闻分析",
    "fundamentals_report": "基本面分析",
    "quant_factor_report": "量化因子报告",
    "investment_plan": "研究团队决策",
    "trader_investment_plan": "交易计划",
    "final_trade_decision": "组合经理决策",
}

# 报告页会跟随系统的深色模式；桌面窗口始终是浅色，因此针对页面的
# 深色媒体查询把其自身调色板固定为浅色。注入位置在页面样式之后，
# 页面样式设置了同名变量。
_LIGHT = """
@media (prefers-color-scheme: dark) {
  :root {
    --paper: #fbfbfa; --ink: #1c2126; --muted: #5d6670; --rule: #e2e5e8; --wash: #f2f4f5;
    --accent: #087a59; --up: #087a59; --down: #b4372f; --level: #5d6670; --edge: #d3d8dc; --mark: #878f97;
    color-scheme: light;
  }
}
"""

_MD_CSS = """
:root {
  --paper: #fbfbfa; --ink: #1c2126; --muted: #5d6670; --rule: #e2e5e8; --wash: #f2f4f5;
  --accent: #087a59; --code: #3d4750; color-scheme: light;
}
* { box-sizing: border-box; }
body {
  margin: 0; padding: 1.4rem 1.6rem 3rem; background: var(--paper); color: var(--ink);
  font: 15px/1.65 "Segoe UI", "Microsoft YaHei UI", system-ui, sans-serif;
  overflow-wrap: break-word;
}
h1, h2, h3, h4 { color: var(--ink); line-height: 1.35; margin: 1.6rem 0 0.7rem; }
h1 { font-size: 1.35rem; } h2 { font-size: 1.2rem; border-bottom: 1px solid var(--rule); padding-bottom: 0.35rem; }
h3 { font-size: 1.05rem; color: var(--accent); } h4 { font-size: 0.98rem; }
p, ul, ol, blockquote, pre, table { margin: 0 0 0.9rem; }
li { margin: 0.2rem 0; }
a { color: var(--accent); text-decoration: none; }
a:hover { text-decoration: underline; }
strong { font-weight: 650; }
blockquote { margin-left: 0; padding: 0.2rem 0 0.2rem 0.9rem; border-left: 3px solid var(--rule); color: var(--muted); }
code { font: 0.88em/1.45 ui-monospace, Consolas, monospace; background: var(--wash); padding: 0.1em 0.35em; border-radius: 4px; color: var(--code); }
pre { background: var(--wash); padding: 0.85rem 1rem; border-radius: 8px; overflow-x: auto; }
pre code { background: none; padding: 0; }
hr { border: 0; border-top: 1px solid var(--rule); margin: 1.5rem 0; }
table { border-collapse: collapse; width: 100%; font-size: 0.88rem; }
th, td { padding: 0.4rem 0.6rem; text-align: left; vertical-align: top; border-bottom: 1px solid var(--rule); }
th { color: var(--muted); border-bottom-color: var(--muted); }
.meta { color: var(--muted); font-size: 0.82rem; margin-bottom: 1.4rem; }
"""


def _markdown() -> MarkdownIt:
    md = MarkdownIt("commonmark", {"html": False}).enable("table").disable("image")
    md.add_render_rule("table_open", lambda *a: '<div class="table"><table>\n')
    md.add_render_rule("table_close", lambda *a: "</table></div>\n")
    return md


def markdown_page(markdown: str, title: str = "", meta: str = "") -> str:
    """把一份 markdown 文档渲染为浅色、自包含的页面。"""
    body = _markdown().render(markdown or "")
    heading = f"<h1>{escape(title)}</h1>" if title else ""
    extra = f'<div class="meta">{escape(meta)}</div>' if meta else ""
    return (
        '<!doctype html><html lang="zh"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{escape(title or 'TradingAgents')}</title><style>{_MD_CSS}</style></head>"
        f"<body>{heading}{extra}{body}</body></html>"
    )


def force_light(html: str) -> str:
    """即使系统处于深色模式，也把报告固定为浅色调色板。"""
    style = f"<style>{_LIGHT}</style>"
    if "</head>" in html:
        return html.replace("</head>", f"{style}</head>", 1)
    return html + style


def state_to_html(state: dict, settings: dict | None = None) -> str:
    """一次运行最终状态对应的完成报告，与保存的页面渲染结果一致。"""
    ticker = str(state.get("company_of_interest") or "—")
    return force_light(render_report(ticker, state, settings, report_parts(state)))


def section_to_html(section: str, content: str) -> str:
    """正在撰写的分节，标题与窗口中的命名一致。"""
    title = SECTION_TITLES.get(section, section)
    return markdown_page(content, title)


def load_report_html(path: Path) -> str:
    """把已保存的报告、状态日志或 markdown 文件读作页面。

    报告目录通过其 ``complete_report.html`` 读取；状态日志从 JSON 渲染，
    因此未保存报告的运行在这里仍然可读。
    """
    path = Path(path)
    if path.is_dir():
        page = path / "complete_report.html"
        if page.is_file():
            return force_light(page.read_text(encoding="utf-8"))
        markdown = path / "complete_report.md"
        if markdown.is_file():
            return markdown_page(markdown.read_text(encoding="utf-8"), path.name)
        raise ValueError(f"{path} 中没有报告")
    suffix = path.suffix.lower()
    if suffix == ".html":
        return force_light(path.read_text(encoding="utf-8"))
    if suffix == ".md":
        return markdown_page(path.read_text(encoding="utf-8"), path.stem)
    if suffix == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError(f"{path} 不是状态日志")
        settings = data.get("run_settings") if isinstance(data.get("run_settings"), dict) else None
        state = data
        if not data.get("company_of_interest"):
            raise ValueError(f"{path} 缺少标的字段")
        return state_to_html(state, settings)
    raise ValueError(f"无法预览的文件类型：{path.suffix or path.name}")


def rating_tone(rating: str) -> str:
    """评级给人的观感：``good``、``bad``、``neutral`` 或 ``review``。"""
    if rating in ("Buy", "Overweight"):
        return "good"
    if rating in ("Underweight", "Sell"):
        return "bad"
    if rating == "Hold":
        return "neutral"
    return "review"


def generated_stamp() -> str:
    """预览渲染的时间，用于页面的 meta 行。"""
    return datetime.now().strftime("%Y-%m-%d %H:%M")
