import datetime
import os
import subprocess
import sys
from pathlib import Path

import questionary
import typer
from dotenv import find_dotenv, set_key
from rich.markup import escape

from cli.display import console
from cli.models import AnalystType, AssetType
from tradingagents.dataflows.symbols import safe_ticker_component
from tradingagents.llm_clients.api_key_env import get_api_key_env
from tradingagents.llm_clients.model_catalog import get_model_options
from tradingagents.llm_clients.openai_client import OPENAI_COMPATIBLE_PROVIDERS, SIGNED_IN_PROVIDERS

TICKER_INPUT_EXAMPLES = "SPY, 0700.HK, BTC-USD"

ANALYST_CHOICES = [
    ("Market Analyst", AnalystType.MARKET),
    ("Sentiment Analyst", AnalystType.SOCIAL),
    ("News Analyst", AnalystType.NEWS),
    ("Fundamentals Analyst", AnalystType.FUNDAMENTALS),
    ("Quant Factor Analyst", AnalystType.QUANT),
]

CRYPTO_SUFFIXES = ("-USD", "-USDT", "-USDC", "-BTC", "-ETH")


# 所有选择菜单的样式。
_MENU_STYLE = questionary.Style([
    ("selected", "fg:magenta noinherit"),
    ("highlighted", "fg:magenta noinherit"),
    ("pointer", "fg:magenta noinherit"),
])


def is_valid_ticker_input(value: str) -> bool:
    """ticker 输入是否指明了运行可用的 symbol。

    它解析出的 symbol（``XAUUSD+`` -> ``GC=F``）必须通过数据层自己的
    校验，因此提示拒绝的内容与运行拒绝的完全一致。
    允许空输入（下游默认 SPY）。
    """
    if not value.strip():
        return True
    try:
        safe_ticker_component(normalize_ticker_symbol(value))
    except ValueError:
        return False
    return True


def get_ticker() -> str:
    """提示用户输入 ticker symbol，保留交易所后缀。

    使用 questionary.text（而非 typer.prompt——它在某些 shell 上会剥掉
    ``000404.SH`` 这类尾部的点后缀），并校验 symbol 字符集，使明显的
    拼写错误在运行开始前就被拦下。
    """
    ticker = questionary.text(
        f"Enter ticker symbol (e.g. {TICKER_INPUT_EXAMPLES}):",
        validate=lambda x: (
            is_valid_ticker_input(x)
            or "Please enter a valid ticker symbol, e.g. AAPL, 000404.SZ, 0700.HK, GC=F."
        ),
        style=questionary.Style(
            [
                ("text", "fg:green"),
                ("highlighted", "noinherit"),
            ]
        ),
    ).ask()

    if ticker is None:
        console.print("\n[red]No ticker symbol provided. Exiting...[/red]")
        exit(1)

    return normalize_ticker_symbol(ticker) if ticker.strip() else "SPY"


def parse_ticker(value: str) -> str:
    """命令行给出的 ticker，转为规范形式；空白或格式错误则拒绝。"""
    if not value.strip() or not is_valid_ticker_input(value):
        raise ValueError(f"not a ticker symbol: {value!r} (e.g. {TICKER_INPUT_EXAMPLES})")
    return normalize_ticker_symbol(value)


def parse_analysis_date(value: str) -> str:
    """分析日期，格式 YYYY-MM-DD，不晚于今天。"""
    try:
        day = datetime.datetime.strptime(value.strip(), "%Y-%m-%d").date()
    except ValueError:
        raise ValueError(f"not a date: {value!r}; use YYYY-MM-DD") from None
    if day > datetime.date.today():
        raise ValueError(f"{value} is in the future")
    return day.isoformat()


def parse_analysts(value: str, asset_type: AssetType) -> list[AnalystType]:
    """逗号分隔的分析师名，按规范顺序返回，并对照资产类型校验。"""
    # "sentiment" 是用户看到的名称；分析师的 key 是 "social"。
    names = [{"sentiment": "social"}.get(n, n) for n in (n.strip().lower() for n in value.split(",")) if n]
    if not names:
        raise ValueError("name at least one analyst")
    known = {a.value: a for a in AnalystType}
    unknown = [n for n in names if n not in known]
    if unknown:
        choices = ", ".join("sentiment" if name == "social" else name for name in known)
        raise ValueError(f"unknown analyst {', '.join(unknown)}; choose from {choices}")
    available = filter_analysts_for_asset_type(list(known.values()), asset_type)
    unavailable = [n for n in names if known[n] not in available]
    if unavailable:
        raise ValueError(f"{', '.join(unavailable)} is not available for {asset_type.value}")
    return [a for a in available if a.value in names]


def normalize_ticker_symbol(ticker: str) -> str:
    """把用户输入解析为规范的 Yahoo symbol（唯一事实来源）。

    委托给数据层的 ``normalize_symbol``，使 CLI 传入流水线的 symbol
    与数据路径实际定价的完全一致（例如 ``BTCUSD`` -> ``BTC-USD``，
    ``XAUUSD`` -> ``GC=F``）。数据层不可用时回退为简单的大写。
    """
    try:
        from tradingagents.dataflows.symbols import normalize_symbol

        return normalize_symbol(ticker)
    except Exception:
        return ticker.strip().upper()


def detect_asset_type(ticker: str) -> AssetType:
    """基于规范 symbol 分类，使 BTCUSD 与 BTC-USDT 都读作
    crypto（#981/#982），与数据路径实际抓取的内容一致。"""
    canonical = normalize_ticker_symbol(ticker)
    if canonical.endswith(CRYPTO_SUFFIXES):
        return AssetType.CRYPTO
    return AssetType.STOCK


def filter_analysts_for_asset_type(
    analysts: list[AnalystType], asset_type: AssetType
) -> list[AnalystType]:
    if asset_type != AssetType.CRYPTO:
        return analysts
    return [
        analyst
        for analyst in analysts
        if analyst != AnalystType.FUNDAMENTALS
    ]


def _matching_choice(options, default):
    """等于 ``default`` 的选项值；没有时返回 None，保持菜单原状。"""
    return next((value for _, value in options if value == default), None)


def select_analysts(asset_type: AssetType = AssetType.STOCK, default=None) -> list[AnalystType]:
    """用交互式复选框选择分析师。

    ``default`` 会预勾选上次运行的分析师；提示仍会展示。
    """
    available_analysts = filter_analysts_for_asset_type(
        [value for _, value in ANALYST_CHOICES],
        asset_type,
    )
    choices = questionary.checkbox(
        "Select Your [Analysts Team]:",
        choices=[
            questionary.Choice(display, value=value, checked=value.value in (default or []))
            for display, value in ANALYST_CHOICES
            if value in available_analysts
        ],
        instruction="\n- Press Space to select/unselect analysts\n- Press 'a' to select/unselect all\n- Press Enter when done",
        validate=lambda x: len(x) > 0 or "You must select at least one analyst.",
        style=questionary.Style(
            [
                ("checkbox-selected", "fg:green"),
                ("selected", "fg:green noinherit"),
                ("highlighted", "noinherit"),
                ("pointer", "noinherit"),
            ]
        ),
    ).ask()

    if not choices:
        console.print("\n[red]No analysts selected. Exiting...[/red]")
        exit(1)

    return choices


def select_research_depth(default=None) -> int:
    """用交互式选择菜单选择研究深度。"""

    DEPTH_OPTIONS = [
        ("Shallow - Quick research, few debate and strategy discussion rounds", 1),
        ("Medium - Middle ground, moderate debate rounds and strategy discussion", 3),
        ("Deep - Comprehensive research, in depth debate and strategy discussion", 5),
    ]

    choice = questionary.select(
        "Select Your [Research Depth]:",
        choices=[
            questionary.Choice(display, value=value) for display, value in DEPTH_OPTIONS
        ],
        default=_matching_choice(DEPTH_OPTIONS, default),
        instruction="\n- Use arrow keys to navigate\n- Press Enter to select",
        style=questionary.Style(
            [
                ("selected", "fg:yellow noinherit"),
                ("highlighted", "fg:yellow noinherit"),
                ("pointer", "fg:yellow noinherit"),
            ]
        ),
    ).ask()

    if choice is None:
        console.print("\n[red]No research depth selected. Exiting...[/red]")
        exit(1)

    return choice


# OpenRouter 上主流聊天 LLM 供应商的命名空间。我们展示这些命名空间下
# 最新的模型，而不是全局最新的——后者被小众/实验性发布占据。这些是
# 通用聊天供应商；更企业化/垂直的命名空间（nvidia、cohere、amazon 等）
# 最新发布的往往是研究/安全变体，因此不进候选短名单。供应商名是
# 稳定的（不像模型 ID），所以这里很少需要改动；不在此列的仍可通过
# Custom ID 使用。
_OPENROUTER_MAINSTREAM = {
    "openai", "anthropic", "google", "deepseek", "qwen", "mistralai",
    "meta-llama", "x-ai", "z-ai", "minimax", "moonshotai",
}


def _fetch_openrouter_models() -> list[tuple[str, str]]:
    """从 OpenRouter API 获取可用模型。"""
    import requests
    try:
        resp = requests.get("https://openrouter.ai/api/v1/models", timeout=10)
        resp.raise_for_status()
        models = resp.json().get("data", [])
        # 最新的排在前面，使展示的 top-N 确实是当前最新——API 目前就按此
        # 顺序返回，但显式排序，让提示里的 "latest available" 标签与
        # 应答顺序无关都能成立。
        models.sort(key=lambda m: m.get("created") or 0, reverse=True)
        return [(m.get("name") or m["id"], m["id"]) for m in models]
    except Exception as e:
        console.print(f"\n[yellow]Could not fetch OpenRouter models: {e}[/yellow]")
        return []


def select_chatgpt_model(mode: str, default=None) -> str:
    """从 ChatGPT 套餐的模型中选择一个，或输入模型 ID。"""
    from tradingagents.llm_clients import chatgpt_auth
    try:
        models = chatgpt_auth.list_models()
    except Exception as e:
        console.print(f"\n[yellow]Could not list your ChatGPT plan's models: {escape(str(e))}[/yellow]")
        models = []
    return _select_listed_model(f"Select Your [{mode.title()}-Thinking] ChatGPT Plan Model:",
                                models, default, _prompt_custom_model_id)


def _select_listed_model(title: str, models, default, custom) -> str:
    """从 ``models``（(名称, 模型 ID) 对，实时列出）中选择，或用 ``custom`` 输入一个。"""
    choices = [questionary.Choice(name, value=mid) for name, mid in models]
    choices.append(questionary.Choice("Custom model ID", value="custom"))
    choice = questionary.select(
        title,
        choices=choices,
        default=default if any(c.value == default for c in choices) else None,
        instruction="\n- Use arrow keys to navigate\n- Press Enter to select",
        style=_MENU_STYLE,
    ).ask()
    if choice is None:
        console.print("\n[red]No model selected. Exiting...[/red]")
        exit(1)
    return custom() if choice == "custom" else choice


def _require_text(message: str, hint: str) -> str:
    """提示输入必填值；用户取消时干净退出。

    ``questionary.text(...).ask()`` 在 Ctrl-C/Esc 时返回 None；与其他
    必选选择保持一致，取消即退出，使取消的提示永远不会带着空的
    模型/部署名返回并在下游失败。
    """
    response = questionary.text(
        message,
        validate=lambda x: len(x.strip()) > 0 or hint,
    ).ask()
    if response is None:
        console.print("\n[red]Cancelled. Exiting...[/red]")
        exit(1)
    return response.strip()


def select_openrouter_model(mode: str, default=None) -> str:
    """从最新的可用模型中选择 OpenRouter 模型，或输入自定义 ID。

    ``mode``（"quick"/"deep"）会标注提示，使连续两次 OpenRouter
    选择可以区分，与其他供应商一致（#1000）。
    """
    models = _fetch_openrouter_models()  # 最新的排在前面
    # 优先取主流供应商的最新模型，免得短名单被小众/实验性发布挤占；
    # 一个匹配的都没有时回退到全部。
    mainstream = [
        (name, mid) for name, mid in models
        if not mid.startswith("~")  # 跳过变体/别名的重复路由
        and mid.split("/", 1)[0] in _OPENROUTER_MAINSTREAM
    ]
    top = (mainstream or models)[:5]
    return _select_listed_model(
        f"Select Your [{mode.title()}-Thinking] OpenRouter Model (latest available):", top, default,
        lambda: _require_text("Enter OpenRouter model ID (e.g. google/gemma-4-26b-a4b-it):",
                              "Please enter a model ID."))


# 模型实时列出的供应商，及其提供选项的菜单。
LISTED_LIVE = {"openrouter": select_openrouter_model, "chatgpt": select_chatgpt_model}


def _prompt_custom_model_id() -> str:
    """提示用户输入自定义模型 ID。"""
    return _require_text("Enter model ID:", "Please enter a model ID.")


def _select_model(provider: str, mode: str, default=None) -> str:
    """为给定供应商与模式（quick/deep）选择一个模型。"""
    listed = LISTED_LIVE.get(provider.lower())
    if listed is not None:
        return listed(mode, default)

    if provider.lower() == "azure":
        return _require_text(
            f"Enter Azure deployment name ({mode}-thinking):",
            "Please enter a deployment name.",
        )

    choice = questionary.select(
        f"Select Your [{mode.title()}-Thinking LLM Engine]:",
        choices=[
            questionary.Choice(display, value=value)
            for display, value in get_model_options(provider, mode)
        ],
        default=_matching_choice(get_model_options(provider, mode), default),
        instruction="\n- Use arrow keys to navigate\n- Press Enter to select",
        style=_MENU_STYLE,
    ).ask()

    if choice is None:
        console.print(f"\n[red]No {mode} thinking llm engine selected. Exiting...[/red]")
        exit(1)

    if choice == "custom":
        return _prompt_custom_model_id()

    return choice


def select_shallow_thinking_agent(provider, default=None) -> str:
    """用交互式选择菜单选择浅思考 llm 引擎。"""
    return _select_model(provider, "quick", default)


def select_deep_thinking_agent(provider, default=None) -> str:
    """用交互式选择菜单选择深思考 llm 引擎。"""
    return _select_model(provider, "deep", default)


def _llm_provider_table() -> list[tuple[str, str, str | None]]:
    """每个受支持供应商的 (显示名, 供应商键, base_url)。

    交互选择器与环境变量驱动的配置共用它，使环境变量设置的供应商
    解析到的默认端点与菜单使用的完全一致。Ollama 用户可通过
    OLLAMA_BASE_URL 指向远程 ollama-serve（沿用更大的 Ollama 生态的
    惯例）；未设置时回退到 localhost 默认值。
    """
    ollama_url = os.environ.get("OLLAMA_BASE_URL") or "http://localhost:11434/v1"
    return [
        ("OpenAI", "openai", "https://api.openai.com/v1"),
        ("Google", "google", None),
        ("Anthropic", "anthropic", "https://api.anthropic.com/"),
        ("ChatGPT (Plus or Pro plan)", "chatgpt", "https://api.openai.com/v1"),
        ("xAI", "xai", "https://api.x.ai/v1"),
        ("DeepSeek", "deepseek", "https://api.deepseek.com"),
        ("Qwen", "qwen", "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"),
        # Z.AI 国际站，ZHIPU_API_KEY 所属的平台；中国区平台是另一个
        # glm-cn 键，在地区提示中选择。
        ("GLM", "glm", "https://api.z.ai/api/paas/v4/"),
        ("MiniMax", "minimax", "https://api.minimax.io/v1"),
        ("OpenRouter", "openrouter", "https://openrouter.ai/api/v1"),
        ("Mistral", "mistral", "https://api.mistral.ai/v1"),
        ("Kimi (Moonshot)", "kimi", "https://api.moonshot.ai/v1"),
        ("Groq", "groq", "https://api.groq.com/openai/v1"),
        ("NVIDIA NIM", "nvidia", "https://integrate.api.nvidia.com/v1"),
        ("Azure OpenAI", "azure", None),
        ("Amazon Bedrock", "bedrock", None),
        ("Ollama", "ollama", ollama_url),
        ("OpenAI-compatible (vLLM, LM Studio, llama.cpp, custom relay)", "openai_compatible", None),
    ]


def get_provider_table() -> list[tuple[str, str, str | None]]:
    """(显示名, 供应商键, 默认 base URL)，供非 questionary 的调用方使用。

    desktop 应用用同一张表构建它的供应商选择器，因此为 CLI 新增的
    供应商会在两边同时出现。
    """
    return _llm_provider_table()


def provider_default_url(provider_key: str) -> str | None:
    """返回供应商键的默认 backend URL；未知时返回 None。"""
    key = provider_key.lower()
    for _, pk, url in _llm_provider_table():
        if pk == key:
            return url
    return None


def resolve_backend_url(
    provider: str, menu_url: str | None = None, env_url: str | None = None
) -> str | None:
    """按正确优先级解析 backend URL。

    显式的环境变量覆盖（``env_url``，来自 ``TRADINGAGENTS_LLM_BACKEND_URL``
    经 ``DEFAULT_CONFIG['backend_url']``）无论供应商如何选出（交互式
    还是来自环境变量）都优先（#978）。否则依次取菜单/地区 URL、
    供应商默认值。
    """
    return env_url or menu_url or provider_default_url(provider)


def prompt_openai_compatible_url(default=None) -> str:
    """提示输入自定义 OpenAI 兼容端点的 base URL。"""
    url = questionary.text(
        "Enter the OpenAI-compatible base URL "
        "(e.g. http://localhost:8000/v1 for vLLM, http://localhost:1234/v1 for LM Studio):",
        default=default or "",
        validate=lambda x: x.strip().startswith(("http://", "https://"))
        or "Enter a URL starting with http:// or https://",
    ).ask()
    if not url:
        console.print("\n[red]No endpoint URL provided. Exiting...[/red]")
        exit(1)
    return url.strip()


# 把通过个人套餐使用的供应商归为一组的菜单项。
_SUBSCRIPTION = ("subscription", None)


def select_llm_provider(default=None) -> tuple[str, str | None]:
    """选择 LLM 供应商及其 API 端点。"""
    PROVIDERS = _llm_provider_table()
    # 地区专属键（qwen-cn）在后续提示中选择；
    # 菜单列出的是基础供应商。
    base = (default or "").split("-cn")[0]
    choices = []
    for display, provider_key, url in PROVIDERS:
        if provider_key in SIGNED_IN_PROVIDERS:
            continue
        choices.append(questionary.Choice(display, value=(provider_key, url)))
        if provider_key == "anthropic":
            choices.append(questionary.Choice("Subscription (use your ChatGPT plan)", value=_SUBSCRIPTION))
    preselected = _SUBSCRIPTION if base in SIGNED_IN_PROVIDERS else next(
        ((key, url) for _, key, url in PROVIDERS if key == base), None
    )

    choice = questionary.select(
        "Select your LLM Provider:",
        choices=choices,
        default=preselected,
        instruction="\n- Use arrow keys to navigate\n- Press Enter to select",
        style=_MENU_STYLE,
    ).ask()

    if choice is None:
        console.print("\n[red]No LLM provider selected. Exiting...[/red]")
        exit(1)

    if choice == _SUBSCRIPTION:
        choice = questionary.select(
            "Select your subscription:",
            choices=[questionary.Choice(display, value=(key, url))
                     for display, key, url in PROVIDERS if key in SIGNED_IN_PROVIDERS],
            style=_MENU_STYLE,
        ).ask()
        if choice is None:
            console.print("\n[red]No subscription selected. Exiting...[/red]")
            exit(1)

    provider, url = choice
    return provider, url


def ask_openai_reasoning_effort() -> str:
    """询问 OpenAI 推理强度档位。"""
    choices = [
        questionary.Choice("Medium (Default)", "medium"),
        questionary.Choice("High (More thorough)", "high"),
        questionary.Choice("Low (Faster)", "low"),
    ]
    return questionary.select(
        "Select Reasoning Effort:",
        choices=choices,
        style=questionary.Style([
            ("selected", "fg:cyan noinherit"),
            ("highlighted", "fg:cyan noinherit"),
            ("pointer", "fg:cyan noinherit"),
        ]),
    ).ask()


def ask_anthropic_effort() -> str | None:
    """询问 Anthropic effort 档位。

    控制 Claude 4.5 / 4.6 / 4.7 模型上的 token 用量与回答详尽度。
    API 也接受 "max"；我们对外提供 low/medium/high 作为
    常用选择范围。
    """
    return questionary.select(
        "Select Effort Level:",
        choices=[
        questionary.Choice("High (recommended)", "high"),
        questionary.Choice("Medium (balanced)", "medium"),
        questionary.Choice("Low (faster, cheaper)", "low"),
        ],
        style=questionary.Style([
            ("selected", "fg:cyan noinherit"),
            ("highlighted", "fg:cyan noinherit"),
            ("pointer", "fg:cyan noinherit"),
        ]),
    ).ask()


def ask_gemini_thinking_config() -> str | None:
    """询问 Gemini 思考配置。

    返回 thinking_level："high" 或 "minimal"。
    客户端根据模型系列映射到对应的 API 参数。
    """
    return questionary.select(
        "Select Thinking Mode:",
        choices=[
        questionary.Choice("Enable Thinking (recommended)", "high"),
        questionary.Choice("Minimal/Disable Thinking", "minimal"),
        ],
        style=questionary.Style([
            ("selected", "fg:green noinherit"),
            ("highlighted", "fg:green noinherit"),
            ("pointer", "fg:green noinherit"),
        ]),
    ).ask()


def ask_glm_region() -> tuple[str, str]:
    """询问使用哪个 GLM 平台（Z.AI 国际站还是 BigModel 中国区）。

    智谱以两个品牌提供相同的 GLM 模型，账号相互独立；
    key 不可互换。返回 (provider_key, backend_url)。
    """
    return questionary.select(
        "Select GLM platform:",
        choices=[
            questionary.Choice(
                "Z.AI — api.z.ai (international, uses ZHIPU_API_KEY)",
                value=("glm", "https://api.z.ai/api/paas/v4/"),
            ),
            questionary.Choice(
                "BigModel — open.bigmodel.cn (China, uses ZHIPU_CN_API_KEY)",
                value=("glm-cn", "https://open.bigmodel.cn/api/paas/v4/"),
            ),
        ],
        style=questionary.Style([
            ("selected", "fg:cyan noinherit"),
            ("highlighted", "fg:cyan noinherit"),
            ("pointer", "fg:cyan noinherit"),
        ]),
    ).ask()


def ask_qwen_region() -> tuple[str, str]:
    """询问使用哪个 Qwen 地区（国际站还是中国区）。

    阿里 DashScope 以两个账号相互独立的端点提供服务——一个地区的
    key 不能用于另一个地区（修复 #758）。返回 (provider_key, backend_url)。
    """
    return questionary.select(
        "Select Qwen region:",
        choices=[
            questionary.Choice(
                "International — dashscope-intl.aliyuncs.com (uses DASHSCOPE_API_KEY)",
                value=("qwen", "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"),
            ),
            questionary.Choice(
                "China — dashscope.aliyuncs.com (uses DASHSCOPE_CN_API_KEY)",
                value=("qwen-cn", "https://dashscope.aliyuncs.com/compatible-mode/v1"),
            ),
        ],
        style=questionary.Style([
            ("selected", "fg:cyan noinherit"),
            ("highlighted", "fg:cyan noinherit"),
            ("pointer", "fg:cyan noinherit"),
        ]),
    ).ask()


def ask_minimax_region() -> tuple[str, str]:
    """询问使用哪个 MiniMax 地区（全球还是中国区）。

    MiniMax 以两个账号相互独立的端点提供服务——一个地区的 key
    不能用于另一个地区。返回 (provider_key, backend_url)。
    """
    return questionary.select(
        "Select MiniMax region:",
        choices=[
            questionary.Choice(
                "Global — api.minimax.io (uses MINIMAX_API_KEY)",
                value=("minimax", "https://api.minimax.io/v1"),
            ),
            questionary.Choice(
                "China — api.minimaxi.com (uses MINIMAX_CN_API_KEY)",
                value=("minimax-cn", "https://api.minimaxi.com/v1"),
            ),
        ],
        style=questionary.Style([
            ("selected", "fg:cyan noinherit"),
            ("highlighted", "fg:cyan noinherit"),
            ("pointer", "fg:cyan noinherit"),
        ]),
    ).ask()


def confirm_ollama_endpoint(url: str) -> None:
    """在选择供应商之后展示解析出的 Ollama 端点。

    在模型选择前向用户展示三件有益的事：实际会请求哪个 URL、它来自哪里
    （`OLLAMA_BASE_URL` 还是默认值），以及 URL 缺少 ollama-serve 期望的
    协议/端口时的软警告。警告仅供参考——我们不拒绝畸形输入，因为用户
    可能有意为之（例如反向代理路径）。
    """
    from_env = os.environ.get("OLLAMA_BASE_URL")
    origin = " (from OLLAMA_BASE_URL)" if from_env and from_env == url else ""
    console.print(f"[green]✓ Using Ollama at {url}{origin}[/green]")

    if not url.startswith(("http://", "https://")):
        console.print(
            f"[yellow]Note: {url!r} is missing a scheme. "
            f"Ollama-serve typically expects a URL like "
            f"http://<host>:11434/v1.[/yellow]"
        )
    elif ":11434" not in url and "://localhost" not in url and "://127.0.0.1" not in url:
        # 端口与 ollama-serve 默认值不同、且主机不是本地（用户有时在 :80
        # 上做代理）时的软提示。
        console.print(
            f"[yellow]Note: {url!r} doesn't include port 11434. "
            f"Make sure your remote ollama-serve listens on the port "
            f"shown above.[/yellow]"
        )


def ensure_signed_in(provider: str) -> None:
    """在运行前确保套餐供应商的登录可用，并提供立即登录的选项。

    登录作为独立进程运行（``tradingagents login chatgpt``），因此它对
    粘贴地址的读取会随该进程结束，绝不会吞掉之后的输入。"""
    if provider.lower() not in SIGNED_IN_PROVIDERS:
        return
    from tradingagents.llm_clients import chatgpt_auth  # the one signed-in provider

    try:
        chatgpt_auth.access_token()
    except chatgpt_auth.ChatGPTUnreachable as exc:
        console.print(f"[red]{escape(str(exc))}[/red]")
        raise typer.Exit(code=1) from None
    except chatgpt_auth.ChatGPTAuthError as exc:
        if not sys.stdin.isatty():
            console.print(f"[red]{escape(str(exc))}[/red]")
            raise typer.Exit(code=1) from None
        console.print(f"\n[yellow]{escape(str(exc))}[/yellow]")
        # -P 防止工作目录里的 cli/ 包遮蔽我们的包。
        login = [sys.executable, "-P", "-m", "cli.main", "login", "chatgpt"]
        if subprocess.run(login).returncode != 0:
            raise typer.Exit(code=1) from None
    console.print(f"[green]✓ Using your ChatGPT plan:[/green] {escape(chatgpt_auth.signed_in_as() or '')}")


def ensure_api_key(provider: str) -> str | None:
    """确保 `provider` 的 API key 在环境中可用。

    环境变量已设置时原样返回其值。否则交互式询问用户，经 python-dotenv
    的 set_key 持久化到项目的 .env 文件（需要时创建 .env），并导出到
    os.environ，使当前进程立即可用。

    对不需要 key 的供应商（例如 ollama）以及规范映射中找不到的供应商
    返回 None。
    """
    env_var = get_api_key_env(provider)
    if env_var is None:
        return None  # ollama / 未知——无法检查 key

    # key 可选的供应商（通用 OpenAI 兼容 / 本地服务器）有 key 时读取它，
    # 但绝不能强制进行交互式提示。
    spec = OPENAI_COMPATIBLE_PROVIDERS.get(provider.lower())
    if spec is not None and spec.key_optional:
        return os.environ.get(env_var)

    existing = os.environ.get(env_var)
    if existing:
        return existing

    if not sys.stdin.isatty():
        console.print(f"[red]{env_var} is not set; there is no terminal to ask for it.[/red]")
        raise typer.Exit(code=1)

    console.print(
        f"\n[yellow]{env_var} is not set in your environment.[/yellow]"
    )
    key = questionary.password(
        f"Paste your {env_var} (will be saved to .env):",
        style=questionary.Style([
            ("text", "fg:cyan"),
            ("highlighted", "noinherit"),
        ]),
    ).ask()
    if not key:
        console.print(
            f"[red]Skipped. API calls will fail until {env_var} is set.[/red]"
        )
        return None

    env_path = find_dotenv(usecwd=True) or str(Path.cwd() / ".env")
    # 该文件存有凭证，所以写入前设为仅属主可用：不存在时以 0600 创建，
    # 已存在时收紧权限（set_key 会保留文件模式）。
    if not os.path.exists(env_path):
        os.close(os.open(env_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    os.chmod(env_path, 0o600)
    set_key(env_path, env_var, key)
    os.environ[env_var] = key
    console.print(f"[green]Saved {env_var} to {env_path}[/green]")
    return key


def ask_output_language(default=None) -> str:
    """询问报告输出语言。

    ``default`` 只有在是列出语言之一时才会被预选：上次输入的自定义语言
    是自由文本，菜单无法预选它。
    """
    choices = [
        questionary.Choice("English (default)", "English"),
        questionary.Choice("Chinese (中文)", "Chinese"),
        questionary.Choice("Japanese (日本語)", "Japanese"),
        questionary.Choice("Korean (한국어)", "Korean"),
        questionary.Choice("Hindi (हिन्दी)", "Hindi"),
        questionary.Choice("Spanish (Español)", "Spanish"),
        questionary.Choice("Portuguese (Português)", "Portuguese"),
        questionary.Choice("French (Français)", "French"),
        questionary.Choice("German (Deutsch)", "German"),
        questionary.Choice("Arabic (العربية)", "Arabic"),
        questionary.Choice("Russian (Русский)", "Russian"),
        questionary.Choice("Custom language", "custom"),
    ]
    choice = questionary.select(
        "Select Output Language:",
        choices=choices,
        default=_matching_choice([(c.title, c.value) for c in choices], default),
        style=questionary.Style([
            ("selected", "fg:yellow noinherit"),
            ("highlighted", "fg:yellow noinherit"),
            ("pointer", "fg:yellow noinherit"),
        ]),
    ).ask()

    # 输出语言有合理默认值，因此取消时回退到 English，而不是退出
    # 整次运行（与其他必选的模型/供应商提示不同）。
    if choice is None:
        return "English"
    if choice == "custom":
        return (questionary.text(
            "Enter language name (e.g. Turkish, Vietnamese, Thai, Indonesian):",
            validate=lambda x: len(x.strip()) > 0 or "Please enter a language name.",
        ).ask() or "").strip() or "English"

    return choice
