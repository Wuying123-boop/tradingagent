# TradingAgents 中文使用指南

> 版本 **0.7.1** · 需要 Python **3.11+** · 多智能体 LLM 金融分析框架

本文是项目根目录 [README.md](README.md)（英文原版）的中文详解版，覆盖环境准备、API Key 配置、命令行用法、Python API、配置项、输出产物、Docker 与常见问题。

> ⚠️ **免责声明**：本项目面向研究与教学。分析结果不构成任何财务、投资或交易建议。LLM 输出具有随机性，行情与新闻数据会随时间变化，历史回测收益不代表未来表现。

---

## 目录

1. [项目是什么](#1-项目是什么)
2. [核心特性](#2-核心特性)
3. [工作流架构](#3-工作流架构)
4. [环境准备](#4-环境准备)
5. [配置 LLM API Key](#5-配置-llm-api-key)
6. [数据源与可选 Key](#6-数据源与可选-key)
7. [快速开始：交互式 CLI](#7-快速开始交互式-cli)
8. [命令行完整参考](#8-命令行完整参考)
9. [Python API 用法](#9-python-api-用法)
10. [配置项完整参考](#10-配置项完整参考)
11. [输出产物](#11-输出产物)
12. [记忆日志与决策复盘](#12-记忆日志与决策复盘)
13. [回测与评估](#13-回测与评估)
14. [Docker 运行](#14-docker-运行)
15. [项目结构](#15-项目结构)
16. [开发与测试](#16-开发与测试)
17. [常见问题 FAQ](#17-常见问题-faq)
18. [版本与许可](#18-版本与许可)

---

## 1. 项目是什么

TradingAgents 用多个 LLM 智能体模拟一家真实交易公司的分工，对某只股票（或加密货币）在指定日期做一次完整研判：

- **分析师团队**：技术面、情绪、新闻、基本面四个分析师并行产出报告（技术面/新闻/基本面调用行情、财报与新闻工具；情绪分析师在调用模型前预取新闻、StockTwits、Reddit 内容）
- **研究员团队**：多头研究员与空头研究员进行多轮结构化辩论
- **研究经理**：汇总辩论，形成投资计划
- **交易员**：把计划落成可执行的交易方案（方向、时机、仓位）
- **风控团队**：激进 / 保守 / 中性三位风险分析师再辩论
- **投资组合经理**：结合你的持仓给出最终决策与五档评级

最终评级为 **Buy / Overweight / Hold / Underweight / Sell** 之一；若模型输出无法解析出评级，会得到 `REVIEW`，需人工复核。

---

## 2. 核心特性

| 特性 | 说明 |
| --- | --- |
| 多智能体协作 | 分析师并行 → 多空辩论 → 交易员 → 风险辩论 → 组合经理 |
| 双档模型 | `quick` 档负责分析师/研究员/辩论/交易员，`deep` 档负责研究经理与组合经理，两档可各用不同供应商 |
| 时点一致（point-in-time） | 所有带日期的工具都以 `trade_date` 为上限，不读取该日期之后的数据；美股财报按 SEC 实际提交日还原 |
| 数据供应商路由 | 按类别或按工具配置供应商，支持逗号分隔的可控 fallback 链 |
| 记忆日志 | 每次决策自动落盘；持仓周期到期后自动结算真实收益与 alpha，并生成反思，供后续运行参考 |
| 断点续跑 | 可选 LangGraph checkpoint，崩溃后从最后一个成功节点恢复 |
| 报告树 + 单页 HTML | 五段式 markdown 报告，另生成可打印、可手机阅读的 `complete_report.html` |
| 回测 | 在「代码 × 日期」网格上批量运行并按评级统计 alpha |
| 持仓感知 | 传入当前持仓与现金后，交易员/风控/组合经理按你的真实仓位给出建议 |
| 多入口 | 交互式 CLI、命令行参数（适合定时任务）、Python API、Docker |

---

## 3. 工作流架构

```mermaid
flowchart TD
    S([START]) --> A1[Market Analyst 技术面]
    S --> A2[Sentiment Analyst 情绪]
    S --> A3[News Analyst 新闻]
    S --> A4[Fundamentals Analyst 基本面]
    S --> M[(Memory Log<br/>结算到期决策 + 加载历史教训)]

    A1 --> B[Bull Researcher 多头]
    A2 --> B
    A3 --> B
    A4 --> B
    M --> B

    B <-->|多轮辩论| C[Bear Researcher 空头]
    B --> D[Research Manager 研究经理]
    C --> D

    D --> E[Trader 交易员]
    E --> R1[Aggressive Analyst 激进]
    R1 <-->|多轮辩论| R2[Conservative Analyst 保守]
    R1 <-->|多轮辩论| R3[Neutral Analyst 中性]
    R2 --> P[Portfolio Manager 组合经理]
    R3 --> P
    P --> F([END])
```

要点：

- 四个分析师与 Memory Log 节点**同时启动**；所有分析师报告完成后才进入研究员辩论。
- 每个分析师是独立子图，只向主状态返回自己的报告字段（`market_report`、`sentiment_report`、`news_report`、`fundamentals_report`）。
- 单个分析师的工具调用轮数上限为 `max_tool_rounds`（默认 20），超出后进入 `wrap_up` 节点强制产出报告，避免无限循环。
- 辩论轮数由 `max_debate_rounds`（多空）与 `max_risk_discuss_rounds`（风控）控制。
- 情绪分析师的内部键名是 `social`，但对外展示与命令行别名是 `sentiment`。

对应源码：[setup.py](file:///d:/pyfile/TradingAgents/tradingagents/graph/setup.py)、[state.py](file:///d:/pyfile/TradingAgents/tradingagents/agents/state.py)。

---

## 4. 环境准备

### 4.1 硬性要求

| 项目 | 要求 |
| --- | --- |
| Python | **≥ 3.11**（CI 覆盖 3.11 / 3.12 / 3.13 / 3.14；官方 Docker 镜像使用 3.13） |
| 包管理 | `pip`（也可用 conda / uv） |
| 网络 | 能访问 Yahoo Finance（行情/新闻）、SEC EDGAR（美股财报）、StockTwits、Reddit；可选 FRED、Polymarket、Alpha Vantage。中国大陆网络可直接使用国内源，见 [6.5](#65-在中国大陆网络下使用) |
| 终端 | 交互式 CLI 需要真实终端；Windows 上建议用 Windows Terminal / PowerShell / cmd，而不是被管道或嵌入的终端 |
| 磁盘 | 报告、缓存、记忆日志、检查点会持续写入用户目录 |
| LLM | 至少一家大模型服务的 API Key，或本地 Ollama / 任意 OpenAI 兼容端点 |

> 项目**没有** Web UI（不含 Streamlit / Gradio / FastAPI 服务）。数据侧内置 Yahoo Finance、Alpha Vantage、SEC EDGAR、FRED、Polymarket、StockTwits、Reddit，以及国内免 Key 的东方财富、腾讯行情、新浪财经；运行入口为 CLI、Python API 与 Docker。

### 4.2 获取代码并创建虚拟环境

```powershell
git clone https://github.com/TauricResearch/TradingAgents.git
cd TradingAgents

# 方式一：venv（Windows PowerShell）
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 方式二：conda
conda create -n tradingagents python=3.13
conda activate tradingagents
```

macOS / Linux：

```bash
python -m venv .venv
source .venv/bin/activate
```

使用 uv（可选）：

```bash
uv venv --python 3.13
source .venv/bin/activate
```

### 4.3 安装依赖

```bash
# 普通使用
pip install .

# 开发模式（可编辑安装 + 测试/静态检查工具）
pip install -e ".[dev]"
```

桌面端是 Electron 界面（见 7.3 节），不在 Python 依赖里；用它需要本机装有 Node.js ≥ 18。

`requirements.txt` 只有一行 `.`，实际依赖全部声明在 [pyproject.toml](file:///d:/pyfile/TradingAgents/pyproject.toml) 中：LangGraph、LangChain Core、各厂商 SDK、yfinance、stockstats、typer、rich、questionary、pandas 等。

如需 AWS Bedrock：

```bash
pip install ".[bedrock]"
```

### 4.4 验证安装

```bash
python -c "import tradingagents, cli.main; print('OK', tradingagents.__version__)"
tradingagents --help
```

若 `tradingagents` 命令不可用，也可从源码目录直接运行：

```bash
python -m cli.main
```

### 4.5 默认数据目录

未显式配置时，所有持久化内容都在用户主目录下的 `~/.tradingagents`：

| 路径 | 内容 |
| --- | --- |
| `~/.tradingagents/logs/` | 运行结果、报告、最终状态 JSON |
| `~/.tradingagents/cache/` | 数据缓存、SQLite 检查点 |
| `~/.tradingagents/memory/trading_memory.md` | 决策记忆日志 |

Windows 上即 `C:\Users\<用户名>\.tradingagents`。可用 `TRADINGAGENTS_RESULTS_DIR`、`TRADINGAGENTS_CACHE_DIR`、`TRADINGAGENTS_MEMORY_LOG_PATH` 覆盖。

---

## 5. 配置 LLM API Key

### 5.1 使用 `.env`

项目在导入时会自动加载当前工作目录下的 `.env`（见 [tradingagents/__init__.py](file:///d:/pyfile/TradingAgents/tradingagents/__init__.py)），所以请**在项目根目录启动命令**。

```bash
cp .env.example .env
```

然后编辑 `.env`，填入你所用供应商的 Key 与模型。

### 5.2 支持的 LLM 供应商

| 供应商 | `llm_provider` 取值 | API Key 环境变量 | 默认端点 |
| --- | --- | --- | --- |
| OpenAI | `openai` | `OPENAI_API_KEY` | 官方 SDK 默认（Responses API） |
| Anthropic | `anthropic` | `ANTHROPIC_API_KEY` | 官方 SDK 默认 |
| Google Gemini | `google` | `GOOGLE_API_KEY` | 官方 SDK 默认 |
| xAI Grok | `xai` | `XAI_API_KEY` | `https://api.x.ai/v1` |
| DeepSeek | `deepseek` | `DEEPSEEK_API_KEY` | `https://api.deepseek.com` |
| 通义千问（国际） | `qwen` | `DASHSCOPE_API_KEY` | `dashscope-intl.aliyuncs.com` |
| 通义千问（中国） | `qwen-cn` | `DASHSCOPE_CN_API_KEY` | `dashscope.aliyuncs.com` |
| 智谱 GLM（国际） | `glm` | `ZHIPU_API_KEY` | `https://api.z.ai/...` |
| 智谱 GLM（中国） | `glm-cn` | `ZHIPU_CN_API_KEY` | `https://open.bigmodel.cn/...` |
| MiniMax（国际） | `minimax` | `MINIMAX_API_KEY` | `https://api.minimax.io/v1` |
| MiniMax（中国） | `minimax-cn` | `MINIMAX_CN_API_KEY` | `https://api.minimaxi.com/v1` |
| Kimi（Moonshot） | `kimi` | `MOONSHOT_API_KEY` | `https://api.moonshot.ai/v1` |
| OpenRouter | `openrouter` | `OPENROUTER_API_KEY` | `https://openrouter.ai/api/v1` |
| Mistral | `mistral` | `MISTRAL_API_KEY` | `https://api.mistral.ai/v1` |
| Groq | `groq` | `GROQ_API_KEY` | `https://api.groq.com/openai/v1` |
| NVIDIA NIM | `nvidia` | `NVIDIA_API_KEY` | `https://integrate.api.nvidia.com/v1` |
| Azure OpenAI | `azure` | `AZURE_OPENAI_API_KEY` 等 | 见 `.env.enterprise.example` |
| AWS Bedrock | `bedrock` | AWS 凭证链 | 按 `AWS_DEFAULT_REGION` |
| Ollama（本地） | `ollama` | 无需 Key | `http://localhost:11434/v1` |
| 任意 OpenAI 兼容 | `openai_compatible` | 可选 `OPENAI_COMPATIBLE_API_KEY` | 由 `backend_url` 指定 |
| ChatGPT 订阅 | `chatgpt` | 无需 Key（登录一次） | 固定官方端点 |

> 双区域供应商（qwen / glm / minimax）的国际站与中国站账号及 Key**不通用**。

### 5.3 最小可用 `.env` 示例

**OpenAI（默认配置）**

```dotenv
OPENAI_API_KEY=sk-xxxxxxxx
TRADINGAGENTS_LLM_PROVIDER=openai
TRADINGAGENTS_DEEP_THINK_LLM=gpt-6-sol
TRADINGAGENTS_QUICK_THINK_LLM=gpt-6-luna
TRADINGAGENTS_OUTPUT_LANGUAGE=Chinese
```

**DeepSeek**

```dotenv
DEEPSEEK_API_KEY=sk-xxxxxxxx
TRADINGAGENTS_LLM_PROVIDER=deepseek
TRADINGAGENTS_DEEP_THINK_LLM=deepseek-v4-pro
TRADINGAGENTS_QUICK_THINK_LLM=deepseek-flash
```

**通义千问（中国站）**

```dotenv
DASHSCOPE_CN_API_KEY=sk-xxxxxxxx
TRADINGAGENTS_LLM_PROVIDER=qwen-cn
TRADINGAGENTS_DEEP_THINK_LLM=qwen3.8-max
TRADINGAGENTS_QUICK_THINK_LLM=qwen3.8-flash
```

**智谱 GLM（中国站）**

```dotenv
ZHIPU_CN_API_KEY=xxxxxxxx
TRADINGAGENTS_LLM_PROVIDER=glm-cn
TRADINGAGENTS_DEEP_THINK_LLM=glm-5.3
TRADINGAGENTS_QUICK_THINK_LLM=glm-5.3-flash
```

**本地 Ollama**

```dotenv
TRADINGAGENTS_LLM_PROVIDER=ollama
TRADINGAGENTS_DEEP_THINK_LLM=glm-4.7-flash:latest
TRADINGAGENTS_QUICK_THINK_LLM=qwen3:latest
# 远程 Ollama 时设置：
# OLLAMA_BASE_URL=http://your-host:11434/v1
```

> `output_language` 只影响分析师报告与最终结论的**输出语言**；智能体内部辩论始终保持英文以保证推理质量。

### 5.4 双档模型与跨供应商

- `quick_think_llm`：分析师、多空研究员、风险辩论者、交易员（调用量大，建议选便宜/快的模型）
- `deep_think_llm`：研究经理、组合经理（调用量小，建议选推理更强的模型）

让两档跑在不同供应商上：

```dotenv
TRADINGAGENTS_LLM_PROVIDER=openai
TRADINGAGENTS_QUICK_THINK_LLM=gpt-6-luna
TRADINGAGENTS_DEEP_THINK_PROVIDER=anthropic
TRADINGAGENTS_DEEP_THINK_LLM=claude-opus-5-5
# 仅本地或中转端点才需要单独指定：
# TRADINGAGENTS_DEEP_THINK_BACKEND_URL=
```

注意：某档使用独立供应商时，必须同时设置该档的模型变量，否则 CLI 会直接报错退出。

### 5.5 任意 OpenAI 兼容端点（vLLM / LM Studio / llama.cpp / 中转）

```dotenv
TRADINGAGENTS_LLM_PROVIDER=openai_compatible
TRADINGAGENTS_LLM_BACKEND_URL=http://localhost:8000/v1
TRADINGAGENTS_DEEP_THINK_LLM=your-model-id
TRADINGAGENTS_QUICK_THINK_LLM=your-model-id
# 需要鉴权时：
# OPENAI_COMPATIBLE_API_KEY=xxx
```

### 5.6 其他登录方式

**ChatGPT Plus / Pro 订阅**

```bash
tradingagents login chatgpt    # 浏览器打开打印出的地址完成登录
tradingagents logout chatgpt   # 撤销本机登录
```

登录态保存在 `~/.tradingagents/chatgpt-auth.json`。订阅模式不支持 `temperature` 与 `max_tokens`。

**Azure OpenAI**

```bash
cp .env.enterprise.example .env.enterprise
```

按文件内注释填写 endpoint、deployment、api-version 与 Key。

**AWS Bedrock**

```bash
pip install ".[bedrock]"
```

设置 `llm_provider=bedrock`、`AWS_DEFAULT_REGION`，并使用 Bedrock 模型 ID（如 `us.anthropic.claude-opus-5-5`）。

---

## 6. 数据源与可选 Key

### 6.1 供应商与工具映射

| 类别 | 工具 | 可用供应商 | 是否需要 Key |
| --- | --- | --- | --- |
| `core_stock_apis` | `get_stock_data`（OHLCV） | `yfinance`、`alpha_vantage`、`eastmoney`、`tencent`、`sina` | yfinance 免费；Alpha Vantage 需 `ALPHA_VANTAGE_API_KEY`；国内源免 Key（`sina` 为未复权兜底） |
| `technical_indicators` | `get_indicators`（MACD/RSI 等） | `yfinance`（stockstats）、`alpha_vantage`、`eastmoney`、`tencent`、`sina` | 同上 |
| `fundamental_data` | `get_fundamentals`、`get_balance_sheet`、`get_cashflow`、`get_income_statement` | `sec_edgar`、`yfinance`、`alpha_vantage`、`akshare` | SEC EDGAR 免 Key，仅需联系邮箱；`akshare` 覆盖 A 股财报，免 Key |
| `news_data` | `get_news`、`get_global_news`、`get_insider_transactions` | `yfinance`、`alpha_vantage`、`sina`、`eastmoney` | 免费 / Alpha Vantage Key；国内源免 Key |
| `macro_data` | `get_macro_indicators` | `fred`、`akshare` | FRED 需 `FRED_API_KEY`（免费申请）；`akshare` 提供中国宏观，免 Key |
| `prediction_markets` | `get_prediction_markets` | `polymarket` | 无需 Key |
| 情绪（不走上表路由） | 分析师内部直接抓取 | Yahoo 新闻 + StockTwits + Reddit | 无需 Key；可选 `TYPESAFE_API_KEY` |

国内源的分工：`eastmoney` 覆盖 A 股/港股/美股行情、技术指标与全球 7×24 快讯；`tencent` 覆盖 A 股/港股行情与指标（东方财富被限流时的第二选择）；`sina` 提供 A 股/港股个股新闻；`akshare` 提供 A 股三大报表、公司概览与中国宏观序列（CPI/PPI/PMI/LPR/M2/GDP/社融/失业率）。美股公司新闻国内没有可靠免费源，仍走 Yahoo / Alpha Vantage。

默认配置：

```python
data_vendors = {
    "core_stock_apis": "yfinance",
    "technical_indicators": "yfinance",
    "fundamental_data": "sec_edgar,yfinance",
    "news_data": "yfinance",
    "macro_data": "fred",
    "prediction_markets": "polymarket",
}
```

### 6.2 供应商路由规则

- 配置值就是**精确的调用链**，不会自动扩展到你没选的供应商。
- 每个方法只尝试**注册过该工具**的供应商：例如 `sina` 只实现 `get_news`，`eastmoney` 只实现 `get_stock_data`/`get_indicators`/`get_global_news`，链上其余供应商会被跳过。
- 逗号分隔表示按顺序 fallback，例如 `"yfinance,alpha_vantage"`：Yahoo 失败再试 Alpha Vantage。
- `tool_vendors` 优先级高于 `data_vendors`，可对单个工具覆盖类别配置：

```python
config["tool_vendors"] = {
    "get_stock_data": "alpha_vantage",
    "get_news": "yfinance,alpha_vantage",
}
```

- `macro_data` 与 `prediction_markets` 属于可选增强项：失败时返回占位说明，不中断整次分析；行情、财报、新闻等核心类别失败则会明确报错。
- 数据不可用时工具会返回 `DATA_UNAVAILABLE` / `NO_DATA_AVAILABLE` 提示，模型被要求**不得编造数值**。

### 6.3 可选 Key 说明

```dotenv
# FRED 宏观数据（免费申请：https://fred.stlouisfed.org/docs/api/api_key.html）
FRED_API_KEY=

# Alpha Vantage（可替代/补充 Yahoo）
ALPHA_VANTAGE_API_KEY=

# SEC 要求调用方留下联系方式（建议填自己的）
SEC_EDGAR_USER_AGENT=Your Name your@email.com

# 可选：用 TypeSafe Jev 过滤 StockTwits / Reddit 噪声帖子
TYPESAFE_API_KEY=
TYPESAFE_DEFAULT_MODEL=jev-latest
# TYPESAFE_BASE_URL=https://openrouter.ai/api
```

关于 SEC 财报：美股公司走 SEC EDGAR，按**实际提交日**还原，历史日期能看到当时真实披露的数据；非美股（如港股、A 股）自动回落到 Yahoo。EDGAR 机器可读数据始于 2009 年，且不推导 Q4（只在年报中披露）。

### 6.4 支持的标的

使用 Yahoo Finance 的交易所后缀即可，项目会自动识别公司身份与区域基准指数：

| 市场 | 示例 |
| --- | --- |
| 美股 | `AAPL`、`NVDA`、`SPY` |
| 港股 | `0700.HK` |
| 日股 | `7203.T` |
| 英股 | `AZN.L` |
| 印度 | `RELIANCE.NS`、`.BO` |
| 加拿大 / 澳洲 | `.TO` / `.AX` |
| A 股 | `600519.SS`（上海）、`000001.SZ`（深圳） |
| 加密 | `BTC-USD`、`ETH-USD` |

加密货币会自动切换资产类型；基本面分析师在 crypto 模式下不可用。

### 6.5 在中国大陆网络下使用

代码里的默认源几乎全是国外站点：行情/新闻（Yahoo Finance）、美股财报（SEC EDGAR）、社交情绪（StockTwits、Reddit）、宏观（FRED）、预测市场（Polymarket）。在中国大陆网络中实测：Yahoo 常返回 **429**、Reddit/Polymarket **连接超时**、StockTwits **403**；东方财富、腾讯、新浪可正常访问。

为此内置了一个可选预设：

```dotenv
TRADINGAGENTS_DATA_PRESET=cn
```

或在桌面端「设置 → 数据供应商 → 数据源预设」选择「中国大陆（东财 / 新浪 / AKShare）」。预设只填充没有单独选择的类别，手选值优先（表单里选回 `yfinance` 也会保留）。展开后的链：

| 类别 | cn 预设 |
| --- | --- |
| `core_stock_apis` | `tencent,eastmoney,sina,yfinance` |
| `technical_indicators` | `tencent,eastmoney,sina,yfinance` |
| `fundamental_data` | `akshare,sec_edgar,yfinance` |
| `news_data` | `sina,akshare,yfinance` |
| `macro_data` / `prediction_markets` | `akshare,fred` / `polymarket` |

行为说明：

- A 股/港股的行情、指标、个股新闻、全球快讯均来自国内源，无需 Key；A 股三大报表与中国宏观走 AKShare；美股行情先走 Yahoo，其图表端点作为 yfinance 被限流时的兜底。
- 东方财富的 `push2his` 节点在部分网络会被直接重置：行情/指标先试腾讯（前复权），再试东财，最后用新浪（A 股、未复权）兜底；同一主机冷却 60 秒内不再重试。
- 如果希望境内源（东财、腾讯）走代理（例如本地 Clash），设置 `TRADINGAGENTS_CN_PROXY=http://127.0.0.1:7890`，两家都会生效；`TRADINGAGENTS_EASTMONEY_PROXY` / `TRADINGAGENTS_TENCENT_PROXY` 可单独覆盖，设为 `direct` 则强制该家直连。代理只影响这两家，不会把 Yahoo/Alpha Vantage 等境外源也塞进同一个代理。
- 情绪数据：美股/港股用 StockTwits + Reddit；A 股额外注入东方财富股吧（Reddit 在国内网络被 WAF 屏蔽，且对 A 股没有覆盖）。
- 国内新闻按北京时间理解窗口：A 股/港股当天的隔夜与盘前新闻会包含在内；只取窗口内条目，回溯不到窗口起点时返回覆盖缺口提示，而不是"没有新闻"。
- 财报按公告日（`NOTICE_DATE`）做时点过滤：回溯运行时只看到当日已披露的报告；没有公告日的报表对历史日期整体不予提供。
- 中国宏观只发布"期间"不发布"发布日期"，历史回测按保守发布滞后推断（月度 25～30 天，季度 75 天），报告头会注明该假设。
- `akshare` 为可选依赖（`pip install "tradingagents[cn]"`）；未安装时该供应商报告为"未配置"并自动回退，不影响其余链路。
- 仍不可达的源：Reddit（WAF）、Polymarket（需代理）、港股基本面、加密/指数/期货行情。需要时可为这些地址配置 `HTTPS_PROXY`，或继续使用原默认源。
- 国内接口是公开但非官方稳定 API，可能改版或限流；失败会按供应商链回退并最终返回 `DATA_UNAVAILABLE`，不会编造数据。

---

## 7. 快速开始：交互式 CLI

在项目根目录执行：

```bash
tradingagents
# 或
python -m cli.main
```

CLI 会依次询问以下步骤（上一次运行的答案会作为默认值，直接回车即可）：

| 步骤 | 内容 | 跳过方式 |
| --- | --- | --- |
| 1 | Ticker 代码（默认 SPY） | `--ticker NVDA` |
| 2 | 分析日期 `YYYY-MM-DD`（默认今天，不能晚于今天） | `--date 2026-09-23` |
| 3 | 输出语言（English / 中文 / 日文 / 韩文 / 印地语 / 西班牙语 / 葡萄牙语 / 法语 / 德语 / 阿拉伯语 / 俄语 / 自定义） | `TRADINGAGENTS_OUTPUT_LANGUAGE=Chinese` |
| 4 | 分析师团队（market / sentiment / news / fundamentals，多选） | `--analysts market,news,fundamentals` |
| 5 | 研究深度（Shallow=1 轮 / Medium=3 轮 / Deep=5 轮） | 同时设置 `TRADINGAGENTS_MAX_DEBATE_ROUNDS` 与 `TRADINGAGENTS_MAX_RISK_ROUNDS` |
| 6 | LLM 供应商（qwen / glm / minimax 会再问国际站或中国站） | `TRADINGAGENTS_LLM_PROVIDER=openai` |
| 7 | quick / deep 两档模型 | 设置 `TRADINGAGENTS_QUICK_THINK_LLM` 或 `TRADINGAGENTS_DEEP_THINK_LLM` |
| 8 | 推理强度（Gemini thinking / OpenAI reasoning effort / Claude effort） | 对应 `TRADINGAGENTS_*` 变量 |

运行结束后还会询问：

- `Save report?`（默认 Y）→ 保存报告树
- `Save path`（直接回车用默认目录）
- `Also save it as an HTML page?`（默认 Y）
- `Display full report on screen?`（默认 Y）

### 7.1 完全无交互运行（适合定时任务 / 脚本）

每个命令行参数只跳过它自己的问题；其余问题用 `TRADINGAGENTS_*` 环境变量回答：

```bash
export TRADINGAGENTS_LLM_PROVIDER=openai
export TRADINGAGENTS_QUICK_THINK_LLM=gpt-6-luna
export TRADINGAGENTS_DEEP_THINK_LLM=gpt-6-sol
export TRADINGAGENTS_OUTPUT_LANGUAGE=Chinese
export TRADINGAGENTS_MAX_DEBATE_ROUNDS=1
export TRADINGAGENTS_MAX_RISK_ROUNDS=1

tradingagents --ticker NVDA --date 2026-09-23 \
  --analysts market,news,fundamentals \
  --save --no-show
```

Windows PowerShell：

```powershell
$env:TRADINGAGENTS_LLM_PROVIDER="openai"
$env:TRADINGAGENTS_QUICK_THINK_LLM="gpt-6-luna"
$env:TRADINGAGENTS_DEEP_THINK_LLM="gpt-6-sol"
$env:TRADINGAGENTS_OUTPUT_LANGUAGE="Chinese"
$env:TRADINGAGENTS_MAX_DEBATE_ROUNDS="1"
$env:TRADINGAGENTS_MAX_RISK_ROUNDS="1"

tradingagents --ticker NVDA --date 2026-09-23 --analysts market,news,fundamentals --save --no-show
```

无终端（CI、crontab、被管道）时，缺少的答案会在**调用任何模型之前**一次性列出所需参数，不会跑到一半才失败。

### 7.2 持仓上下文

```bash
tradingagents --portfolio my_book.json
```

`my_book.json` 格式：

```json
{
  "cash": 25000.0,
  "currency": "USD",
  "positions": [
    { "ticker": "NVDA", "quantity": 120, "average_price": 150.0 }
  ]
}
```

`positions` 为空数组表示空仓；**不传**文件表示“不知道你的持仓”，二者语义不同。

---

### 7.3 桌面端（图形界面）

桌面端是 **Electron（窗口外壳）+ React（页面）+ Python stdio 桥（分析内核）**：Electron 主进程拉起项目 `.venv` 里的 `python -m desktop`，页面通过 NDJSON 协议与它通信，分析引擎与 CLI 完全同源。需要本机装有 Node.js ≥ 18。

```bash
pip install -e .            # 首次：安装 Python 侧（分析引擎）
cd electron
npm install                 # 首次：安装 Electron / Vite / React
npm run dev                 # 启动开发模式（Vite 热更新 + 自动开窗）
```

窗口里可以完成整个流程：

- **运行分析**：标的、分析日期、分析师、输出语言、研究深度、服务商（含 qwen / glm / minimax 国际站与中国站）、两档模型、接口地址、推理强度、检查点续跑、报告保存选项、持仓 JSON；
- **实时过程**：智能体进度树、消息与工具调用、正在生成的报告分节、LLM/工具/Token 统计与耗时，可随时停止（在当前步骤结束后生效）；
- **最终报告**：窗口内直接渲染与 CLI 相同的 `complete_report.html`，并可打开报告文件夹或在浏览器打开；
- **历史记录**：读取结果目录下保存的报告树与状态日志，并预览记忆日志 `trading_memory.md`；
- **设置**：结果/缓存/记忆日志路径、温度、输出 Token 上限、重试次数、工具轮次、持有天数、基准标的、数据源预设与各类数据源，以及各服务商的 API 密钥（写入项目 `.env`，界面上只显示掩码；ChatGPT 计划可直接在窗口内登录）。

表单里的值优先于 `.env`，留空的项沿用 `.env` 或程序默认。一次只运行一个分析（数据层配置是进程级共享的）；桌面端产出的结果、报告、状态日志与记忆日志与 CLI 完全一致，检查点续跑同样可用。

## 8. 命令行完整参考

### 8.1 默认命令（分析）

```bash
tradingagents [OPTIONS]
```

| 选项 | 说明 |
| --- | --- |
| `--ticker TEXT` | 标的代码，如 `NVDA`、`0700.HK`、`BTC-USD` |
| `--date TEXT` | 分析日期 `YYYY-MM-DD`，不得晚于今天 |
| `--analysts TEXT` | 逗号分隔，如 `market,news`；`sentiment` 是 `social` 的别名 |
| `--save / --no-save` | 是否保存报告，显式指定后不再询问 |
| `--show / --no-show` | 是否在终端完整展示报告 |
| `--html / --no-html` | 是否额外生成 `complete_report.html`（默认 yes） |
| `--checkpoint / --no-checkpoint` | 是否启用断点续跑；省略时读 `TRADINGAGENTS_CHECKPOINT_ENABLED` |
| `--clear-checkpoints` | 运行前清除全部已保存检查点 |
| `--portfolio PATH` | 传入持仓 JSON 文件 |
| `--help` | 查看帮助 |

### 8.2 回测

```bash
tradingagents backtest NVDA,AAPL --start 2026-06-01 --end 2026-08-01 --every 7
```

| 参数/选项 | 说明 |
| --- | --- |
| `TICKERS`（必填） | 逗号分隔的标的列表 |
| `--start`（必填） | 首个分析日期 |
| `--end`（必填） | 最后分析日期 |
| `--every` | 日期间隔天数，默认 7 |
| `--analysts` | 参与的分析师；省略则使用该资产类型允许的全部 |
| `--asset-type` | `stock`（默认）或 `crypto` |
| `--portfolio` | 持仓 JSON，在整个网格中保持不变 |
| `--run-id` | 续跑之前的批次，已完成的单元格会跳过 |

### 8.3 登录 / 登出（ChatGPT 订阅）

```bash
tradingagents login chatgpt
tradingagents logout chatgpt
```

### 8.4 更新检查

CLI 启动时最多每天一次在后台检查新版本，并展示 Tauric Research 通知。关闭方式：

```dotenv
TRADINGAGENTS_NO_UPDATE_CHECK=1
```

---

## 9. Python API 用法

### 9.1 最小示例

```python
from tradingagents.default_config import DEFAULT_CONFIG
from tradingagents.graph.trading_graph import TradingAgentsGraph

config = DEFAULT_CONFIG.copy()
config["output_language"] = "Chinese"

ta = TradingAgentsGraph(debug=True, config=config)

state, decision = ta.propagate("NVDA", "2026-09-01")
print(decision)             # Buy / Overweight / Hold / Underweight / Sell / REVIEW

ta.save_reports(state, "NVDA")   # 默认写入 results_dir/reports/<ticker>_<时间戳>/
```

### 9.2 自定义配置

```python
config = DEFAULT_CONFIG.copy()
config["llm_provider"] = "deepseek"
config["deep_think_llm"] = "deepseek-v4-pro"
config["quick_think_llm"] = "deepseek-flash"
config["max_debate_rounds"] = 2
config["max_risk_discuss_rounds"] = 2
config["output_language"] = "Chinese"

ta = TradingAgentsGraph(
    selected_analysts=("market", "news", "fundamentals"),
    debug=False,
    config=config,
)
_, decision = ta.propagate("600519.SS", "2026-09-01")
```

在代码里用国内源预设时，先展开再传给 graph（环境变量或桌面端已经展开过，无需重复调用）：

```python
from tradingagents.dataflows.presets import apply_data_preset

config["data_preset"] = "cn"
apply_data_preset(config)   # 只填充未单独选择的类别
```

### 9.3 持仓上下文

```python
from tradingagents.portfolio import PortfolioContext

portfolio = PortfolioContext.model_validate({
    "cash": 25000.0,
    "currency": "USD",
    "positions": [{"ticker": "NVDA", "quantity": 120, "average_price": 150.0}],
})
_, decision = ta.propagate("NVDA", "2026-09-01", portfolio=portfolio)
```

### 9.4 断点续跑

```python
config["checkpoint_enabled"] = True
ta = TradingAgentsGraph(config=config)
_, decision = ta.propagate("NVDA", "2026-09-01")
```

检查点按标的存放在 `~/.tradingagents/cache/checkpoints/<TICKER>.db`；成功完成后自动清除。运行参数（分析师组合、辩论轮数、模型、供应商等）变化会使用新的检查点签名，不会错误续跑旧图。

### 9.5 结算记忆日志

```python
result = ta.settle_all_pending()
print(result.settled)   # [(ticker, date), ...] 已结算
print(result.failed)    # [(ticker, date, reason), ...] 未结算及原因
```

用于定时任务，无需跑完整分析即可把到期决策结算为真实收益与 alpha。

### 9.6 回测

```python
from tradingagents.backtest import iter_grid, run_backtest, summarize

dates = iter_grid("2026-06-01", "2026-08-01", every_n_days=7)
result = run_backtest(["NVDA", "AAPL"], dates, config, selected_analysts=["market", "news"])
print(summarize(result).render())
```

回测使用独立记忆日志，不会写入你的主日志；以决策后**第一个收盘价**入场，避免使用当日收盘后才发布的新闻。

---

## 10. 配置项完整参考

所有键都在 [default_config.py](file:///d:/pyfile/TradingAgents/tradingagents/default_config.py) 中定义；标注“环境变量”的键可被同名 `TRADINGAGENTS_*` 覆盖。环境变量在**导入包时**读取，运行时修改需重新调用 `build_default_config()`。

### 10.1 路径与持久化

| 配置键 | 环境变量 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `results_dir` | `TRADINGAGENTS_RESULTS_DIR` | `~/.tradingagents/logs` | 报告与状态 JSON 根目录 |
| `data_cache_dir` | `TRADINGAGENTS_CACHE_DIR` | `~/.tradingagents/cache` | 数据缓存、检查点 |
| `memory_log_path` | `TRADINGAGENTS_MEMORY_LOG_PATH` | `~/.tradingagents/memory/trading_memory.md` | 决策记忆日志 |
| `memory_log_max_entries` | — | `None` | 已结算条目的上限；`None` 不轮转，pending 永不删除 |
| `checkpoint_enabled` | `TRADINGAGENTS_CHECKPOINT_ENABLED` | `False` | 是否保存每节点状态以支持续跑 |

### 10.2 模型与推理

| 配置键 | 环境变量 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `llm_provider` | `TRADINGAGENTS_LLM_PROVIDER` | `openai` | 主供应商 |
| `deep_think_llm` | `TRADINGAGENTS_DEEP_THINK_LLM` | `gpt-6-sol` | 研究经理 / 组合经理模型 |
| `quick_think_llm` | `TRADINGAGENTS_QUICK_THINK_LLM` | `gpt-6-luna` | 其他智能体模型 |
| `backend_url` | `TRADINGAGENTS_LLM_BACKEND_URL` | `None` | 自定义/中转端点 |
| `quick_think_provider` | `TRADINGAGENTS_QUICK_THINK_PROVIDER` | `None` | quick 档单独供应商 |
| `deep_think_provider` | `TRADINGAGENTS_DEEP_THINK_PROVIDER` | `None` | deep 档单独供应商 |
| `quick_think_backend_url` | `TRADINGAGENTS_QUICK_THINK_BACKEND_URL` | `None` | quick 档单独端点 |
| `deep_think_backend_url` | `TRADINGAGENTS_DEEP_THINK_BACKEND_URL` | `None` | deep 档单独端点 |
| `temperature` | `TRADINGAGENTS_TEMPERATURE` | `None` | 采样温度；推理模型大多忽略 |
| `llm_max_retries` | `TRADINGAGENTS_LLM_MAX_RETRIES` | `None` | SDK 重试次数，遇 429 限流可调高 |
| `max_tokens` | `TRADINGAGENTS_MAX_TOKENS` | `None` | 输出 token 上限（Gemini 映射为 `max_output_tokens`） |
| `google_thinking_level` | `TRADINGAGENTS_GOOGLE_THINKING_LEVEL` | `None` | Gemini 思考级别 |
| `openai_reasoning_effort` | `TRADINGAGENTS_OPENAI_REASONING_EFFORT` | `None` | OpenAI 推理强度 |
| `anthropic_effort` | `TRADINGAGENTS_ANTHROPIC_EFFORT` | `None` | Claude effort |

### 10.3 流程与语言

| 配置键 | 环境变量 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `output_language` | `TRADINGAGENTS_OUTPUT_LANGUAGE` | `English` | 报告与最终结论语言 |
| `max_debate_rounds` | `TRADINGAGENTS_MAX_DEBATE_ROUNDS` | `1` | 多空辩论轮数 |
| `max_risk_discuss_rounds` | `TRADINGAGENTS_MAX_RISK_ROUNDS` | `1` | 风控辩论轮数 |
| `max_tool_rounds` | `TRADINGAGENTS_MAX_TOOL_ROUNDS` | `20` | 单个分析师工具调用轮数上限 |
| `max_recur_limit` | — | `100` | LangGraph 递归上限；必须满足 `2 * max_tool_rounds + 2 < max_recur_limit` |

### 10.4 新闻与数据

| 配置键 | 默认值 | 说明 |
| --- | --- | --- |
| `news_article_limit` | `20` | 单标的新闻条数上限 |
| `global_news_article_limit` | `10` | 宏观新闻条数上限 |
| `global_news_lookback_days` | `7` | 宏观新闻回溯天数 |
| `global_news_queries` | 5 条查询 | 宏观新闻主题（美联储/通胀、美股盈利/GDP、地缘风险、其他央行、大宗商品） |
| `data_vendors` | 见 6.1 | 类别级供应商链 |
| `tool_vendors` | `{}` | 工具级覆盖，优先于类别级 |
| `data_preset` | `None` | 命名数据源预设；`cn` 使用国内源，见 [6.5](#65-在中国大陆网络下使用) |
| `holding_period_days` | `5` | 决策收益评估的交易日数 |
| `benchmark_ticker` | `None` | 全局 alpha 基准；`None` 时按后缀自动映射 |
| `benchmark_map` | 见下 | 各市场默认基准 |

默认基准映射：`.NS→^NSEI`、`.BO→^BSESN`、`.T→^N225`、`.TW/.TWO→^TWII`、`.KS→^KS11`、`.KQ→^KQ11`、`.HK→^HSI`、`.SI→^STI`、`.L→^FTSE`、`.DE→^GDAXI`、`.PA→^FCHI`、`.AS→^AEX`、`.SW→^SSMI`、`.MI→FTSEMIB.MI`、`.TO→^GSPTSE`、`.AX→^AXJO`、`.SS→000001.SS`、`.SZ→399001.SZ`、`.SA→^BVSP`，无后缀（美股）→ `SPY`。

---

## 11. 输出产物

### 11.1 报告树

CLI 保存报告的默认位置：

```
~/.tradingagents/logs/reports/<ticker>_<YYYYmmdd_HHMMSS>/
├── 1_analysts/
│   ├── market.md
│   ├── sentiment.md
│   ├── news.md
│   └── fundamentals.md
├── 2_research/
│   ├── bull.md          # 多头研究员发言
│   ├── bear.md          # 空头研究员发言
│   └── manager.md       # 研究经理投资计划
├── 3_trading/
│   └── trader.md        # 交易员方案
├── 4_risk/
│   ├── aggressive.md
│   ├── conservative.md
│   └── neutral.md
├── 5_portfolio/
│   └── decision.md      # 组合经理最终决策 + 评级
├── complete_report.md   # 五段合并报告
└── complete_report.html # 单页 HTML（侧栏目录，可打印/移动端阅读）
```

只写出本次实际产生内容的章节；复用同一目录时会删除本次不存在的章节文件，但不会动你自己的其他文件。报告头部包含分析日期、评级、生成时间、模型与供应商、分析师组合、辩论轮数、数据供应商、记忆日志路径等可复现信息。

### 11.2 最终状态 JSON

```
~/.tradingagents/logs/<ticker>/TradingAgentsStrategy_logs/full_states_log_<YYYY-MM-DD>.json
```

包含四个分析师报告、多空辩论历史、投资计划、交易员方案、风控辩论历史、最终决策与 `final_rating`、`run_settings`。中文内容以 UTF-8 原样保存（`ensure_ascii=False`）。

### 11.3 记忆日志

```
~/.tradingagents/memory/trading_memory.md
```

追加式 Markdown，每条记录带标记（如 `[2026-09-01 | NVDA | Hold | pending]`），后续运行会就地更新为已结算并附带反思。

### 11.4 缓存与检查点

```
~/.tradingagents/cache/
└── checkpoints/<TICKER>.db
```

---

## 12. 记忆日志与决策复盘

- **始终开启**：每次完成的运行都会把决策写入记忆日志。
- **自动结算**：后续运行开始时（与分析师工作并行），凡是已过 `holding_period_days` 的 pending 决策，都会拉取真实收益、计算相对基准的 alpha，并生成一段反思。
- **反哺决策**：组合经理会读到同一标的最远 5 条历史决策，以及跨标的最远 3 条经验教训。
- **时点过滤**：历史日期 / 回测运行只会看到在该日期之前已经结算的经验，避免未来信息泄漏。
- **容错**：结算失败不会中断本次分析，报告会注明。
- **手动结算**：`ta.settle_all_pending()`。

---

## 13. 回测与评估

单次运行只能给出一个决策，无法判断系统长期决策质量。回测会把同一流程跑在「标的 × 日期」网格上：

```bash
tradingagents backtest NVDA,AAPL --start 2026-06-01 --end 2026-08-01 --every 7
```

- 每个单元格在决策后第一个收盘价入场，按 `holding_period_days` 衡量真实收益与相对区域基准的 alpha
- 结果按五档评级分组统计
- 使用独立记忆日志，不污染你的主日志
- `--run-id` 可断点续跑，已完成的单元格跳过

注意：回测数字**不保证**与任何公开结果一致，它依赖模型、温度、日期区间、数据质量与采样随机性。请把它当作研究多智能体协作的实验脚手架，而不是稳定盈利策略。

---

## 14. Docker 运行

```bash
cp .env.example .env     # 填入 API Key（Docker 镜像不包含 .env）

# 构建并运行
docker compose run --rm tradingagents

# 代码更新后重建
docker compose build
```

数据持久化：

- 默认写入名为 `tradingagents_data` 的 Docker volume
- 想落在宿主机目录：`mkdir data`，然后在 `.env` 设置 `TRADINGAGENTS_DATA_DIR=./data`
- 容器内挂载点为 `/home/appuser/.tradingagents`

本地 Ollama：

```bash
docker compose --profile ollama run --rm tradingagents-ollama
```

该服务会自动设置 `TRADINGAGENTS_LLM_PROVIDER=ollama` 与 `OLLAMA_BASE_URL=http://ollama:11434/v1`。

---

## 15. 项目结构

```
TradingAgents/
├── main.py                     # 最小 Python 示例
├── pyproject.toml              # 依赖、脚本入口、pytest/ruff 配置
├── requirements.txt            # 仅 "."，依赖见 pyproject
├── Dockerfile / docker-compose.yml
├── .env.example                # 环境变量模板
├── .env.enterprise.example     # Azure OpenAI 模板
├── cli/
│   ├── main.py                 # Typer 入口（analyze / backtest / login / logout）
│   ├── run.py                  # 单次运行编排：构建图、实时视图、保存报告
│   ├── selections.py           # 交互步骤与 flag/env 跳过逻辑
│   ├── prompts.py              # 交互问答、模型选择、Key 检查
│   ├── models.py               # AnalystType / AssetType
│   ├── display.py / prefs.py / stats_handler.py / updates.py
│   └── static/                 # 欢迎横幅等静态资源
├── desktop/                    # 桌面端的 Python 侧：stdio host 与 Qt 无关的分析引擎
│   ├── __main__.py             # python -m desktop 入口（加载 .env 后启动 host）
│   ├── host.py                 # NDJSON stdio 桥：方法分发 + 运行/登录事件流
│   ├── engine.py               # 脱离界面的运行引擎：事件流 + 与 CLI 一致的落盘
│   ├── run_settings.py         # 表单 → 校验 → TradingAgentsGraph 配置
│   ├── providers.py / env_store.py / prefs.py / paths.py / history.py
│   └── report_render.py        # 报告与 Markdown 预览页面（复用 report_html）
├── electron/                   # Electron 桌面端外壳（浅色极简 UI）
│   ├── main.cjs / preload.cjs  # 主进程：spawn Python host、NDJSON 分帧、IPC
│   ├── vite.config.js          # React 18 + Vite 开发模式
│   └── src/                    # 页面（运行分析/历史记录/设置）与组件
├── tradingagents/
│   ├── __init__.py             # 版本号与 .env 自动加载
│   ├── default_config.py       # 全部默认配置 + 环境变量覆盖
│   ├── agents/
│   │   ├── analysts/           # 技术面 / 情绪 / 新闻 / 基本面
│   │   ├── researchers/        # 多空研究员
│   │   ├── managers/           # 研究经理 / 组合经理
│   │   ├── trader/             # 交易员
│   │   ├── risk_mgmt/          # 激进 / 保守 / 中性
│   │   ├── tools.py            # 12 个 LangChain 数据工具
│   │   ├── state.py            # AgentState 与辩论状态
│   │   ├── rating.py / schemas.py / structured.py / post_screen.py
│   ├── graph/
│   │   ├── setup.py            # 图拓扑与节点连接
│   │   ├── trading_graph.py    # TradingAgentsGraph 主类
│   │   ├── conditional_logic.py / propagation.py / checkpointer.py
│   │   └── analyst_execution.py
│   ├── dataflows/
│   │   ├── router.py           # 工具 → 供应商路由与 fallback
│   │   ├── vendors/            # yahoo / alpha_vantage / sec_edgar / fred / polymarket / reddit / stocktwits
│   │   ├── date_window.py / symbols.py / net.py / errors.py / config.py / files.py
│   ├── llm_clients/            # 各供应商客户端、模型目录、工厂
│   ├── memory/                 # 记忆日志、结算、反思
│   ├── reporting.py            # 报告树与合并报告
│   ├── report_html.py          # 单页 HTML 渲染
│   ├── backtest.py             # 回测网格
│   └── portfolio.py            # 持仓上下文
├── tests/                      # pytest 测试
├── assets/                     # 文档图片与 Logo
└── .github/workflows/ci.yml    # 测试矩阵 + 干净安装 + ruff
```

### 关键模块职责

- **[trading_graph.py](file:///d:/pyfile/TradingAgents/tradingagents/graph/trading_graph.py)**：对外主类，负责创建双档 LLM、编译图、`propagate()`、报告保存、检查点、记忆结算、状态落盘。
- **[setup.py](file:///d:/pyfile/TradingAgents/tradingagents/graph/setup.py)**：定义分析师子图、节点与条件边。
- **[tools.py](file:///d:/pyfile/TradingAgents/tradingagents/agents/tools.py)**：12 个工具——`get_stock_data`、`get_indicators`、`get_verified_market_snapshot`、`get_fundamentals`、`get_balance_sheet`、`get_cashflow`、`get_income_statement`、`get_news`、`get_global_news`、`get_insider_transactions`、`get_macro_indicators`、`get_prediction_markets`。
- **[router.py](file:///d:/pyfile/TradingAgents/tradingagents/dataflows/router.py)**：按类别/工具解析供应商，按配置顺序尝试。
- **[reporting.py](file:///d:/pyfile/TradingAgents/tradingagents/reporting.py)**：五段报告树与 `complete_report.md/html`。
- **[default_config.py](file:///d:/pyfile/TradingAgents/tradingagents/default_config.py)**：配置唯一来源。

---

## 16. 开发与测试

```bash
# 安装开发依赖
pip install -e ".[dev]"

# 运行默认测试（pytest 配置默认排除 integration）
pytest -q

# 只跑单元测试 / 冒烟测试
pytest -m unit
pytest -m smoke

# 需要外部服务的集成测试（按需）
pytest -m integration

# 静态检查（CI 同样执行）
ruff check .
```

配置说明：

- `pyproject.toml` 中 `addopts = "-ra --strict-markers -m \"not integration\""`，所以默认不会访问外部 API。
- ruff 目标 `py311`，行宽 100，规则集 `E,W,F,I,B,UP,C4,SIM`（E501 交给格式化器）。
- CI 矩阵覆盖 Python 3.11–3.14，并额外用一个非 UTC 时区（America/New_York）跑一遍；另有“干净安装后可导入”的 smoke 任务。
- 测试目录：[tests](file:///d:/pyfile/TradingAgents/tests)。

---

## 17. 常见问题 FAQ

**Q1：一定要 OpenAI Key 吗？**
不需要。默认配置指向 OpenAI，但只要在 `.env` 改 `TRADINGAGENTS_LLM_PROVIDER` 并填入对应 Key 即可。也可以完全本地运行（Ollama / vLLM / LM Studio）。

**Q2：国内网络访问 Yahoo Finance 不稳定怎么办？**
Yahoo 是默认行情与新闻源。可在系统/终端层设置标准代理变量（`HTTPS_PROXY` / `HTTP_PROXY`，遵循各 HTTP 客户端约定），或改用 `alpha_vantage` 作为主供应商，并配置 fallback 链：

```python
config["data_vendors"]["core_stock_apis"] = "alpha_vantage,yfinance"
config["data_vendors"]["news_data"] = "alpha_vantage,yfinance"
```

**Q3：提示 `FRED_API_KEY environment variable is not set`？**
宏观数据默认走 FRED。申请免费 Key 填入 `.env`，或把 `macro_data` 改成其他可用供应商（若没有，宏观工具会降级为不可用提示，不影响主流程）。

**Q4：Windows 上报 `NoConsoleScreenBufferError`？**
交互式 CLI 需要真实控制台缓冲区。请用 Windows Terminal / PowerShell / cmd 直接运行，不要在被管道、IDE 内嵌终端或重定向环境中运行；或改用全参数 + 环境变量的非交互模式。

**Q5：无人值守运行时报“没有终端来回答配置问题”？**
无 TTY 时必须提供：`--ticker`、`--date`、`--analysts`、`--save/--no-save`、`--show/--no-show`，以及 `TRADINGAGENTS_OUTPUT_LANGUAGE`、两个辩论轮数变量、`TRADINGAGENTS_LLM_PROVIDER`、至少一个模型变量。

**Q6：出现 `DATA_UNAVAILABLE` / `NO_DATA_AVAILABLE`？**
说明当前配置的供应商链都无法提供该数据（代码错误、退市、无覆盖、数据过期或限流）。系统会要求模型不要编造数值。可检查标的后缀是否正确、切换供应商、或稍后重试。

**Q7：为什么历史日期的财报“缺失”？**
这是刻意的时点一致性：SEC 只提供该日期前已提交的报表；Yahoo 无法判断历史时点是否已公开，因此历史运行会标注为不可用；内部人交易按发生日而非提交日，历史运行同样会隐藏。

**Q8：同一标的同一天跑两次结果不同？**
LLM 采样本身不确定，推理模型差异更大；新闻/社交数据是“当下”的，不是历史快照。可降低 `temperature`、改用非推理模型、或固定数据与日期，但无法做到逐字节一致。

**Q9：一次运行大概调用多少次模型？**
取决于分析师数量、工具轮数、辩论轮数。费用敏感时：减少分析师、把研究深度设为 Shallow（1 轮）、调低 `max_tool_rounds`、为 quick 档选择便宜模型。

**Q10：Qwen / GLM / MiniMax 该选国际站还是中国站？**
两站账号和 Key 不通用，端点不同。大陆账号选 `qwen-cn` / `glm-cn` / `minimax-cn`，并填对应的 `*_CN_API_KEY`。

**Q11：如何完全关闭联网更新提示？**
`TRADINGAGENTS_NO_UPDATE_CHECK=1`。无终端运行本来就不会检查。

**Q12：可以分析 A 股 / 港股 / 加密吗？**
可以。A 股用 `.SS` / `.SZ` 后缀，港股 `.HK`，加密用 `BTC-USD` 等。非美股财报会从 SEC 自动回落到 Yahoo；加密模式不支持基本面分析师。

---

## 18. 版本与许可

- 当前版本：`0.7.1`（见 [tradingagents/\_\_init\_\_.py](file:///d:/pyfile/TradingAgents/tradingagents/__init__.py)）
- 变更记录：[CHANGELOG.md](file:///d:/pyfile/TradingAgents/CHANGELOG.md)
- 许可证：[LICENSE](file:///d:/pyfile/TradingAgents/LICENSE)
- 论文引用：

```bibtex
@misc{xiao2025tradingagentsmultiagentsllmfinancial,
      title={TradingAgents: Multi-Agents LLM Financial Trading Framework},
      author={Yijia Xiao and Edward Sun and Di Luo and Wei Wang},
      year={2025},
      eprint={2412.20138},
      archivePrefix={arXiv},
      primaryClass={q-fin.TR},
      url={https://arxiv.org/abs/2412.20138},
}
```

再次提醒：本项目仅用于研究与学习，不构成投资建议。
