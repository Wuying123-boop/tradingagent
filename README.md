# TradingAgents · 多智能体金融研究工作台

> 一个基于大语言模型的多智能体投研框架：模拟真实交易公司的分工，对指定标的和日期完成从数据收集、多空辩论到最终评级的一整套研判；内置聊天式 Web 工作台、中国大陆数据源与量化轮动因子信号。

> ⚠️ **免责声明**：本项目面向研究与教学，所有输出均不构成任何财务、投资或交易建议。LLM 输出具有随机性，行情与新闻数据随时间变化，历史回测收益不代表未来表现。

---

## 项目简介

TradingAgents 用多个 LLM 智能体模拟一家真实交易公司的分工，对某只股票（或加密货币、指数等标的）在指定日期做一次完整研判：

1. **分析师团队**并行收集证据并出具报告：技术面（Market）、情绪面（Sentiment）、新闻（News）、基本面（Fundamentals），以及可选的量化因子（Quant）；
2. **多头 / 空头研究员**围绕分析师报告进行多轮结构化辩论；
3. **研究经理**汇总辩论形成投资计划；
4. **交易员**把计划落成可执行的交易方案（方向、时机、仓位）；
5. **风控团队**（激进 / 保守 / 中性）再辩论，**投资组合经理**给出最终决策与评级。

最终评级为 **Buy / Overweight / Hold / Underweight / Sell** 之一；若模型输出无法解析出评级，会得到 `REVIEW`，需人工复核。

---

## 核心特性

| 特性 | 说明 |
| --- | --- |
| 多智能体协作 | 分析师并行 → 多空辩论 → 交易员 → 风控辩论 → 组合经理 |
| 聊天式 Web 工作台 | 输入「分析 NVDA」即可自动识别代码与日期；支持历史对话、SSE 实时事件流、轨迹回放、中途停止、一页 HTML 报告 |
| 双档模型 | `quick` 档负责分析师/研究员/辩论/交易员，`deep` 档负责研究经理与组合经理，两档可各用不同供应商与模型 |
| 多模型供应商 | OpenAI、Google、Anthropic、xAI、DeepSeek、Qwen、GLM、MiniMax（国际/国内双区域）、OpenRouter、Mistral、Kimi、Groq、NVIDIA NIM、Azure OpenAI、Amazon Bedrock、Ollama、任意 OpenAI 兼容端点 |
| 国内数据源与 `cn` 预设 | 东方财富、腾讯、新浪、AKShare、百度、东方财富股吧优先，Yahoo 等海外源作为后备；A 股 / 港股 / 美股均可查 |
| 时点一致（point-in-time） | 所有带日期的工具都以 `trade_date` 为上限，不读取该日期之后的数据；美股财报按 SEC 实际提交日还原 |
| 量化因子分析师 | 内置自适应多资产轮动（Adaptive Rotation）引擎，输出目标权重、资产分组排名、组内动量 Z-score、市场状态与风险约束，以及策略曲线回放统计 |
| 记忆日志与复盘 | 每次决策自动落盘；持有周期到期后自动结算真实收益与相对基准的 alpha，生成反思供后续运行参考 |
| 报告产物 | 五段式分节 Markdown 报告、汇总 `complete_report.md`，以及自包含、可打印的单页 `complete_report.html` |
| 回测与持仓感知 | 在「代码 × 日期」网格上批量评估决策质量；可传入当前持仓与现金，让交易员/风控/组合经理按真实仓位给建议 |
| 断点续跑 | 可选 LangGraph checkpoint，崩溃后从最后一个成功节点恢复 |
| 多入口 | Web 工作台、Python API、可编程回测（可选 AKQuant 回测引擎） |

---

## 工作流程

```mermaid
flowchart TD
    S([START]) --> A1[Market Analyst 技术面]
    S --> A2[Sentiment Analyst 情绪面]
    S --> A3[News Analyst 新闻]
    S --> A4[Fundamentals Analyst 基本面]
    S --> A5[Quant Analyst 量化因子（可选）]
    M[(Memory Log<br/>结算到期决策 / 加载历史教训)] --> B

    A1 & A2 & A3 & A4 & A5 --> B[Bull Researcher 多头]
    B <-->|多轮辩论| C[Bear Researcher 空头]
    B --> D[Research Manager 研究经理]
    C --> D

    D --> E[Trader 交易员]
    E --> R1[Aggressive Analyst 激进]
    R1 <-->|多轮辩论| R2[Conservative Analyst 保守]
    R1 <-->|多轮辩论| R3[Neutral Analyst 中性]
    R2 --> P[Portfolio Manager 组合经理]
    R3 --> P
    P --> F([最终决策与评级])
```

- 各分析师是独立子图，拥有自己的工具与消息历史，互不干扰；全部完成后才进入研究员辩论。
- 单个分析师的工具调用轮数上限为 `max_tool_rounds`（默认 20），超出后强制收尾产出报告，避免无限循环。
- 辩论轮数由 `max_debate_rounds`（多空）与 `max_risk_discuss_rounds`（风控）控制。

---

## 快速开始

### 环境要求

- Python **≥ 3.11**
- 可访问对应的 LLM 服务；国内网络可直接使用国内数据源（`cn` 预设）
- 行情/财报数据的内存与磁盘缓存、报告、记忆日志默认写入 `~/.tradingagents/`

### 安装

```bash
git clone <your-repo-url> TradingAgents
cd TradingAgents

python -m venv .venv
# Windows (PowerShell): .\.venv\Scripts\Activate.ps1
# macOS / Linux:        source .venv/bin/activate

# Web 工作台 + 国内数据源（推荐）
pip install -e ".[web,cn]"

# 可选附件
pip install -e ".[akquant]"   # AKQuant 事件回测引擎（量化因子曲线回测）
pip install -e ".[bedrock]"   # Amazon Bedrock 支持
pip install -e ".[dev]"       # 开发 / 测试（pytest、ruff）
```

### 配置 LLM

```bash
cp .env.example .env
```

在 `.env` 中填入你所用供应商的 API Key（如 `OPENAI_API_KEY`、`DEEPSEEK_API_KEY`、`DASHSCOPE_API_KEY` / `DASHSCOPE_CN_API_KEY`、`ZHIPU_API_KEY`、`MINIMAX_API_KEY`、`MOONSHOT_API_KEY` 等），或启动 Web 后在页面「设置」里直接填写。`.env.example` 内附有全部可选项与中文注释。

### 启动 Web 工作台

```bash
python -m web
# 或：tradingagents-web
# 浏览器打开 http://127.0.0.1:5050
```

使用步骤：

1. 首次打开页面注册一个本机账号（账号与用户画像保存在 `~/.tradingagents/tradingagents.db`，无需额外数据库服务）；
2. 打开右上角齿轮「设置」：
   - **模型服务**：选择服务商、粘贴 API Key（保存到本机 `.env`）、填写快速/深度模型，点击「测试连接」；
   - **数据来源**：选择数据源预设（全球 / 中国大陆）；
   - **信息因子**：勾选要启用的分析师（技术面、情绪面、新闻、基本面、量化因子）；
   - **运行参数**：分析日期、研究深度、输出语言；
   - **用户画像**：昵称、风险偏好、投资周期、关注方向；
3. 回到对话框输入例如 `分析 NVDA`、`看看 0700.HK 2026-11-28`，即可开始一次完整分析；
4. 运行中可查看实时进度与轨迹、随时停止；结束后可阅读分节报告并打开单页 HTML 报告。

可通过环境变量修改监听地址与端口：`TRADINGAGENTS_WEB_HOST`（默认 `127.0.0.1`）、`TRADINGAGENTS_WEB_PORT`（默认 `5050`）。

### Python API

```python
from tradingagents.default_config import DEFAULT_CONFIG
from tradingagents.graph.trading_graph import TradingAgentsGraph

# DEFAULT_CONFIG 已自动应用 .env 中的 TRADINGAGENTS_* 覆盖项
config = DEFAULT_CONFIG.copy()

# 默认四位分析师：("market", "social", "news", "fundamentals")
# 需要量化因子时加上 "quant"
ta = TradingAgentsGraph(
    selected_analysts=("market", "social", "news", "fundamentals", "quant"),
    debug=True,
    config=config,
)

_, decision = ta.propagate("NVDA", "2026-09-01")
print(decision)
```

也可以用 `main.py` 直接运行上面的最小示例。

---

## 主要配置项

所有配置均可通过 `.env` 中的 `TRADINGAGENTS_*` 环境变量覆盖（完整列表见 `.env.example`）：

| 环境变量 | 说明 | 示例 |
| --- | --- | --- |
| `TRADINGAGENTS_LLM_PROVIDER` | 默认模型供应商 | `openai` / `deepseek` / `qwen` / `glm` / `ollama` … |
| `TRADINGAGENTS_DEEP_THINK_LLM` / `TRADINGAGENTS_QUICK_THINK_LLM` | 深度 / 快速两档模型 | `gpt-6-sol` / `gpt-6-luna` |
| `TRADINGAGENTS_DEEP_THINK_PROVIDER` / `TRADINGAGENTS_QUICK_THINK_PROVIDER` | 为单个档位单独指定供应商 | 供应商 key |
| `TRADINGAGENTS_LLM_BACKEND_URL` | 自定义 OpenAI 兼容端点（vLLM、LM Studio、中转等） | `http://localhost:8000/v1` |
| `TRADINGAGENTS_DATA_PRESET` | 数据源预设：`global`（默认）/ `cn` | `cn` |
| `TRADINGAGENTS_OUTPUT_LANGUAGE` | 报告输出语言 | `Chinese` / `English` |
| `TRADINGAGENTS_MAX_DEBATE_ROUNDS` / `TRADINGAGENTS_MAX_RISK_ROUNDS` | 多空 / 风控辩论轮数 | `1` |
| `TRADINGAGENTS_MAX_TOOL_ROUNDS` | 分析师工具调用轮数上限 | `20` |
| `TRADINGAGENTS_CHECKPOINT_ENABLED` | 开启断点续跑 | `true` |
| `TRADINGAGENTS_CN_PROXY` | 国内行情源代理（如 Clash） | `http://127.0.0.1:7890` |
| `TRADINGAGENTS_BENCHMARK_TICKER` | 覆盖 alpha 计算基准 | `SPY` |
| `TRADINGAGENTS_QUANT_FACTOR_ROTATION_CONFIG` | 自定义轮动策略 YAML 路径 | 留空使用随包默认配置 |
| `TRADINGAGENTS_QUANT_FACTOR_BACKTEST_ENGINE` | 曲线回测引擎：`auto` / `akquant` / `internal` | `auto` |

---

## 数据源

数据请求按类别路由到供应商链，链中按顺序容错回退；`cn` 预设会把行情、指标与新闻指向国内源，海外源保留为后备。

| 类别 | 主要供应商 |
| --- | --- |
| 行情 K 线 / 技术指标 | 腾讯、东方财富、新浪、Yahoo Finance、Alpha Vantage |
| 基本面 / 财报 | AKShare（A 股报表）、SEC EDGAR（美股按提交日）、Yahoo Finance、Alpha Vantage |
| 个股新闻 | 新浪、AKShare、东方财富、Yahoo Finance、SEC EDGAR（美股内部人） |
| 全球新闻 / 历史归档 | 东方财富、GDELT（免 Key）、NewsAPI、Yahoo Finance |
| 宏观数据 | AKShare（中国）、FRED（美国，需 `FRED_API_KEY`） |
| 资金流 / 财报日历 | AKShare（南北向资金）、东方财富 / 百度（财报日历） |
| 预测市场 | Polymarket（免 Key） |
| 社区情绪 | 东方财富股吧（A 股）、StockTwits、Reddit |

---

## 项目结构

```text
TradingAgents/
├── main.py                      # Python API 最小示例
├── pyproject.toml               # 依赖、可选附件与工具配置
├── .env.example                 # 全部环境变量示例与说明
├── tradingagents/               # 核心框架
│   ├── agents/                  # 分析师 / 研究员 / 交易员 / 风控 / 经理 / 工具
│   ├── graph/                   # LangGraph 工作流编排、检查点、条件路由
│   ├── dataflows/               # 数据层：路由、预设、国内/海外供应商
│   ├── llm_clients/             # 各家 LLM 客户端、模型目录与能力表
│   ├── memory/                  # 记忆日志、收益结算与反思
│   ├── quant_factor/            # 量化因子集成（含内置 Adaptive Rotation 引擎）
│   ├── backtest.py              # 代码 × 日期网格回测与评级统计
│   ├── portfolio.py             # 持仓账本（持仓感知）
│   ├── reporting.py             # 分节 Markdown 报告写入
│   ├── report_html.py           # 自包含单页 HTML 报告
│   └── default_config.py        # 默认配置与环境变量覆盖
├── web/                         # Flask 聊天式 Web 工作台
│   ├── app.py                   # 路由与 API
│   ├── engine.py                # 后台运行与事件流
│   ├── runs.py / settings.py    # 运行管理、参数校验
│   ├── conversations.py / db.py # 对话存储、本机 SQLite 账号
│   ├── templates/               # 页面模板
│   └── static/                  # 前端脚本与样式
├── scripts/                     # AKQuant / Polymarket 辅助验证脚本
└── tests/                       # 单元测试（默认跳过需要外部服务的集成测试）
```

---

## 开发与测试

```bash
# 运行单元测试（默认排除 integration 标记）
pytest

# 代码检查
ruff check .
```

---

## 致谢与来源

本项目由 GitHub 上的两个开源项目改编而来，在此向原作者及社区表示诚挚感谢：

### 1. TradingAgents — [TauricResearch/TradingAgents](https://github.com/TauricResearch/TradingAgents)

- 多智能体 LLM 金融交易框架，原项目版本 **v0.7.1**（Apache License 2.0），论文见 [arXiv:2412.20138](https://arxiv.org/abs/2412.20138)。
- 本项目的多智能体工作流（分析师 → 多空研究员辩论 → 研究经理 → 交易员 → 风控辩论 → 组合经理）、记忆日志、回测、报告体系等均源自该项目。
- 我们在其基础上的主要改动：
  - 新增 Flask 聊天式 Web 工作台（实时事件流、轨迹回放、本机账号与 SQLite 存储、用户画像、设置抽屉、模型连接测试、数据源预检等），取代原 CLI / Electron 桌面端入口；
  - 补充中国大陆数据源（东方财富、腾讯、新浪、AKShare、百度、股吧等）与 `cn` 数据预设、国内代理支持；
  - 接入量化因子分析师（见下）；
  - 增强持仓感知、单页 HTML 报告与回测相关能力。

### 2. FinRL-Trading（FinRL-X）— [AI4Finance-Foundation/FinRL-Trading](https://github.com/AI4Finance-Foundation/FinRL-Trading)

- **Adaptive Multi-Asset Rotation**（自适应多资产轮动策略，v1.2.1）引擎源码（`tradingagents/quant_factor/engine/`）与策略配置随本项目一起发布；原项目为 AI 原生的模块化量化交易基础设施（Apache License 2.0），论文见 [arXiv:2603.21330](https://arxiv.org/abs/2603.21330)。
- 本项目将该引擎集成并桥接为「量化因子分析师」：
  - 数据始终来自 TradingAgents 数据层的日线行情，截断到分析日，不使用策略原项目自带的数据流水线；
  - 引擎输出（目标权重、资产分组排名、组内动量 Z-score、市场状态与风险约束）作为确定性证据交给分析师解读；
  - 策略曲线回测支持内置周度回放，也支持可选的 AKQuant 事件回测引擎。

两个上游项目均采用 Apache License 2.0 许可。
