"""一次运行的全部选择：先校验，再转换为图读取的配置。

优先级与窗口展示一致：表单的值优先于环境变量，后者只在启动时给表单取初值。
表单未涉及的项（各档位供应商、供应商覆盖、重试预算、数据上限）保留
``DEFAULT_CONFIG`` 中经环境变量覆盖的默认值。

校验返回人类可读的问题而非抛异常，因此窗口可以一次展示全部问题，
引擎也能在任何模型被调用之前拒绝运行。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from cli.prompts import detect_asset_type, parse_analysis_date, parse_ticker
from desktop.env_store import requires_key, status
from desktop.providers import (
    base_provider,
    default_url,
    display_name,
    provider_keys,
    requires_endpoint,
)
from tradingagents.dataflows.presets import DATA_PRESET_LABELS, apply_data_preset
from tradingagents.default_config import (
    DEFAULT_CONFIG,
    DEFAULT_GLOBAL_NEWS_QUERIES,
    STOCK_DATA_VENDORS,
)
from tradingagents.llm_clients.openai_client import check_endpoint

ANALYST_KEYS = ("market", "social", "news", "fundamentals", "quant")
ANALYST_LABELS = {
    "market": "技术面 (Market)",
    "social": "情绪面 (Sentiment)",
    "news": "新闻 (News)",
    "fundamentals": "基本面 (Fundamentals)",
    "quant": "量化因子 (Quant)",
}
LANGUAGES = (
    "English", "Chinese", "Japanese", "Korean", "Hindi", "Spanish",
    "Portuguese", "French", "German", "Arabic", "Russian",
)
DEPTHS = (1, 3, 5)
DEPTH_LABELS = {1: "浅 · 1 轮辩论", 3: "中 · 3 轮辩论", 5: "深 · 5 轮辩论"}
# 一次运行的工具所经过的类别，与配置中的命名一致。
DATA_VENDOR_CATEGORIES = {
    "core_stock_apis": "行情价格",
    "technical_indicators": "技术指标",
    "fundamental_data": "财务数据",
    "news_data": "新闻数据",
    "macro_data": "宏观数据",
    "prediction_markets": "预测市场",
}
DATA_VENDOR_CHOICES = (
    "default", "yfinance", "alpha_vantage", "sec_edgar", "fred", "polymarket",
    "eastmoney", "tencent", "sina", "akshare",
)
PATH_KEYS = ("results_dir", "data_cache_dir", "memory_log_path")

# 供应商特有的推理旋钮，及其填充的配置 key。
THINKING_CHOICES = {
    "google": (("思考：高度（推荐）", "high"), ("思考：最小", "minimal")),
    "openai": (("推理强度：中（默认）", "medium"), ("推理强度：高", "high"), ("推理强度：低", "low")),
    "anthropic": (("Effort：高（推荐）", "high"), ("Effort：中", "medium"), ("Effort：低", "low")),
}
THINKING_KEYS = {
    "google": "google_thinking_level",
    "openai": "openai_reasoning_effort",
    "anthropic": "anthropic_effort",
}


@dataclass
class RunSettings:
    """一次运行所需的全部内容，按窗口收集的形式。"""

    ticker: str = ""
    trade_date: str = ""
    analysts: list[str] = field(default_factory=lambda: list(ANALYST_KEYS))
    llm_provider: str = "openai"
    quick_think_llm: str = ""
    deep_think_llm: str = ""
    backend_url: str = ""
    output_language: str = "English"
    research_depth: int = 1
    google_thinking_level: str = ""
    openai_reasoning_effort: str = ""
    anthropic_effort: str = ""
    checkpoint: bool = False
    save_report: bool = True
    html_report: bool = True
    save_path: str = ""
    portfolio_path: str = ""
    # 设置页负责的部分：路径覆盖与可选旋钮。空值表示
    # "保留默认值（或环境变量的值）"。
    advanced: dict = field(default_factory=dict)

    def analyst_keys(self) -> list[str]:
        """按图期望的规范顺序排列的已选分析师。"""
        chosen = {str(name) for name in self.analysts}
        return [key for key in ANALYST_KEYS if key in chosen]

    def canonical_ticker(self) -> str:
        """数据层的写法下的 ticker（``BTCUSD`` -> ``BTC-USD``）。"""
        return parse_ticker(self.ticker)

    def asset_type(self) -> str:
        """``stock`` 或 ``crypto``，按规范 symbol 判定。"""
        return detect_asset_type(self.canonical_ticker()).value

    # -- 校验 --------------------------------------------------------------------

    def validate(self, env_path: Path | None = None) -> list[str]:
        """本次运行无法启动的所有原因，用窗口的语言表述。"""
        problems: list[str] = []
        try:
            parse_ticker(self.ticker)
        except ValueError as exc:
            problems.append(f"标的代码无效：{exc}")
        try:
            parse_analysis_date(self.trade_date)
        except ValueError as exc:
            problems.append(f"分析日期无效：{exc}")

        unknown = [name for name in self.analysts if name not in ANALYST_KEYS]
        if unknown:
            problems.append(f"未知的分析师：{', '.join(unknown)}")
        if not self.analyst_keys():
            problems.append("至少选择一名分析师。")
        if "fundamentals" in self.analyst_keys():
            try:
                asset = self.asset_type()
            except ValueError:
                asset = "stock"
            if asset == "crypto":
                problems.append("加密货币分析不包含基本面分析师，请取消勾选。")

        provider = self.llm_provider.lower()
        if base_provider(provider) not in provider_keys():
            problems.append(f"未知的模型服务商：{provider}")
        if not self.quick_think_llm.strip() or not self.deep_think_llm.strip():
            problems.append("快速模型与深度模型都必须填写。")

        url = (self.backend_url or "").strip()
        if url and not url.lower().startswith(("http://", "https://")):
            problems.append("接口地址必须以 http:// 或 https:// 开头。")
        if requires_endpoint(provider) and not url:
            problems.append(f"{display_name(provider)}需要填写接口地址。")
        try:
            check_endpoint(provider, url or None)
        except ValueError as exc:
            problems.append(str(exc))

        try:
            depth = int(self.research_depth)
        except (TypeError, ValueError):
            depth = 0
        if depth not in DEPTHS:
            problems.append("研究深度只能是 1、3 或 5。")
        if not self.output_language.strip():
            problems.append("输出语言不能为空。")

        if self.portfolio_path.strip():
            portfolio = Path(self.portfolio_path).expanduser()
            if not portfolio.is_file():
                problems.append(f"持仓文件不存在：{portfolio}")

        problems.extend(self._advanced_problems())
        if env_path is not None:
            problems.extend(self._key_problems(env_path))
        return problems

    def _advanced_problems(self) -> list[str]:
        """设置页负责的数值旋钮与路径的问题。"""
        _numbers, problems = self._advanced_numbers()
        advanced = self.advanced or {}
        preset = str(advanced.get("data_preset") or "").strip().lower()
        if preset and preset not in DATA_PRESET_LABELS:
            problems.append(
                f"未知的数据源预设：{preset}；可选：{'、'.join(DATA_PRESET_LABELS)}"
            )
        for key in PATH_KEYS:
            raw = str(advanced.get(key) or "").strip()
            if not raw:
                continue
            path = Path(raw).expanduser()
            if path.exists() and not path.is_dir():
                problems.append(f"{key} 必须是一个目录：{path}")
        return problems

    def _key_problems(self, env_path: Path) -> list[str]:
        """缺失的 key 或登录，按设置页的叫法表述。"""
        provider = self.llm_provider.lower()
        if requires_key(provider):
            key_state = status(provider, env_path)
            if not key_state["present"]:
                return [
                    f"未找到 {key_state['var']}：请在「设置 → API 密钥」中填写，或写入 .env。"
                ]
        if base_provider(provider) == "chatgpt":
            from tradingagents.llm_clients import chatgpt_auth

            if chatgpt_auth.signed_in_as() is None:
                return ["使用 ChatGPT 计划需要先在「设置 → API 密钥」中登录。"]
        return []

    def _advanced_numbers(self) -> tuple[dict, list[str]]:
        """已转换类型的数值覆盖，以及读不出来的项。"""
        advanced = self.advanced or {}
        numbers: dict = {}
        problems: list[str] = []
        specs = (
            ("temperature", float, 0.0, 2.0, "温度"),
            ("max_tokens", int, 1, None, "输出 Token 上限"),
            ("llm_max_retries", int, 0, None, "重试次数"),
            ("max_tool_rounds", int, 1, None, "工具轮次"),
            ("holding_period_days", int, 1, 365, "持有天数"),
        )
        for key, cast, low, high, label in specs:
            raw = advanced.get(key)
            if raw is None or raw == "":
                continue
            try:
                value = cast(raw)
            except (TypeError, ValueError):
                problems.append(f"{label}需要一个数字（当前：{raw!r}）。")
                continue
            if low is not None and value < low:
                problems.append(f"{label}不能小于 {low}。")
                continue
            if high is not None and value > high:
                problems.append(f"{label}不能大于 {high}。")
                continue
            numbers[key] = value
        rounds = numbers.get("max_tool_rounds")
        limit = DEFAULT_CONFIG["max_recur_limit"]
        if rounds is not None and 2 * rounds + 2 >= limit:
            problems.append(f"工具轮次不能超过 {(limit - 3) // 2}（受图递归上限 {limit} 限制）。")
        return numbers, problems

    # -- 运行 --------------------------------------------------------------------

    def build_config(self) -> dict:
        """交给 ``TradingAgentsGraph`` 的本次运行配置字典。"""
        numbers, _problems = self._advanced_numbers()
        advanced = self.advanced or {}
        config = DEFAULT_CONFIG.copy()

        for key in PATH_KEYS:
            value = str(advanced.get(key) or "").strip()
            if value:
                config[key] = str(Path(value).expanduser())
        for key in ("temperature", "max_tokens", "llm_max_retries",
                    "max_tool_rounds", "holding_period_days"):
            if key in numbers:
                config[key] = numbers[key]
        benchmark = str(advanced.get("benchmark_ticker") or "").strip()
        config["benchmark_ticker"] = benchmark or None
        vendors = {
            name: str(value).strip()
            for name, value in (advanced.get("data_vendors") or {}).items()
            if str(value or "").strip() and str(value).strip() != "default"
        }
        preset = str(advanced.get("data_preset") or "").strip().lower()
        if preset:
            # 预设是基底而非锁定：从股票链出发，让预设填充表单未选择的
            # 类别，再把已选的放回去。"global" 即股票链原样不变。
            config["data_vendors"] = dict(STOCK_DATA_VENDORS)
            config["tool_vendors"] = {}
            config["global_news_queries"] = list(DEFAULT_GLOBAL_NEWS_QUERIES)
            config["data_preset"] = preset
            if preset != "global":
                for category in config["data_vendors"]:
                    if category not in vendors:
                        config["data_vendors"][category] = "default"
                apply_data_preset(config)
        if vendors:
            config["data_vendors"] = {**config["data_vendors"], **vendors}

        provider = self.llm_provider.lower()
        config["llm_provider"] = provider
        config["quick_think_llm"] = self.quick_think_llm.strip()
        config["deep_think_llm"] = self.deep_think_llm.strip()
        config["backend_url"] = (self.backend_url or "").strip() or default_url(provider)
        config["output_language"] = self.output_language.strip() or "English"
        config["max_debate_rounds"] = int(self.research_depth)
        config["max_risk_discuss_rounds"] = int(self.research_depth)
        config["checkpoint_enabled"] = bool(self.checkpoint or advanced.get("checkpoint_enabled"))
        for key in ("google_thinking_level", "openai_reasoning_effort", "anthropic_effort"):
            value = str(getattr(self, key) or "").strip()
            config[key] = value or None
        return config

    def describe(self) -> list[tuple[str, str]]:
        """以几行带标签的文字概括本次运行，供窗口的摘要面板使用。"""
        provider = self.llm_provider.lower()
        endpoint = (self.backend_url or "").strip() or default_url(provider) or "服务商默认"
        try:
            depth = DEPTH_LABELS.get(int(self.research_depth), str(self.research_depth))
        except (TypeError, ValueError):
            depth = str(self.research_depth)
        advanced = self.advanced or {}
        preset = str(advanced.get("data_preset") or "").strip().lower()
        return [
            ("服务商", display_name(provider)),
            ("快速模型", self.quick_think_llm or "—"),
            ("深度模型", self.deep_think_llm or "—"),
            ("接口地址", endpoint),
            ("数据源预设", DATA_PRESET_LABELS.get(preset, "跟随默认")),
            ("分析师", "、".join(ANALYST_LABELS[key] for key in self.analyst_keys()) or "—"),
            ("研究深度", depth),
            ("输出语言", self.output_language or "—"),
            ("检查点续跑", "开启" if (self.checkpoint or advanced.get("checkpoint_enabled")) else "关闭"),
            ("保存报告", "是" if self.save_report else "否"),
        ]
