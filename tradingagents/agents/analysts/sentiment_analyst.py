"""情绪分析师：从三个来源汇总出一份情绪报告。

节点在调用模型之前先抓取数据源并把它们放进提示，让模型基于给定的数据
做报告，而不是编造帖子：

  1. 新闻标题：Yahoo Finance
  2. StockTwits 消息：cashtag 信息流，带有 Bullish/Bearish 标签
  3. Reddit 帖子：r/wallstreetbets、r/stocks、r/investing，加密货币交易对则用相应的币圈社区

每个来源都会被裁剪到分析窗口内。配置了 TypeSafe key 时，社交帖子会先经过
Jev 筛选（见 post_screen）。这些信息源只提供近期条目且没有归档，
因此历史回测中的情绪输入不具备点时间（point-in-time）性质。

报告在供应商支持时以结构化输出产出 SentimentReport，否则退回自由文本，
使档位、分数与置信度头部在不同供应商下读起来一致。
"""

from datetime import datetime, timedelta

from langchain_core.messages import AIMessage
from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder

from tradingagents.agents.context import get_instrument_context_from_state, get_language_instruction
from tradingagents.agents.post_screen import jev_screen
from tradingagents.agents.schemas import SentimentReport, render_sentiment_report
from tradingagents.agents.structured import (
    NO_EXTERNAL_TOOLS,
    bind_structured,
    invoke_structured_or_freetext,
)
from tradingagents.agents.tools import get_news
from tradingagents.dataflows.vendors.akshare.sentiment import get_attention_block
from tradingagents.dataflows.vendors.guba import fetch_guba_posts, guba_code
from tradingagents.dataflows.vendors.reddit import (
    CRYPTO_SUBREDDITS,
    DEFAULT_SUBREDDITS,
    fetch_reddit_posts,
    subreddits_for,
)
from tradingagents.dataflows.vendors.stocktwits import fetch_stocktwits_messages


def _seven_days_back(trade_date: str) -> str:
    return (datetime.strptime(trade_date, "%Y-%m-%d") - timedelta(days=7)).strftime("%Y-%m-%d")


def create_sentiment_analyst(llm):
    """为交易图创建情绪分析师节点。

    预先抓取新闻 + StockTwits + Reddit 数据，以结构化数据块注入提示，
    并通过结构化输出产出确定性的情绪报告（不支持结构化输出的供应商
    退回自由文本）。
    """
    structured_llm = bind_structured(llm, SentimentReport, "Sentiment Analyst")

    def sentiment_analyst_node(state):
        ticker = state["company_of_interest"]
        end_date = state["trade_date"]
        start_date = _seven_days_back(end_date)
        instrument_context = get_instrument_context_from_state(state)

        # 【数据预取】情绪分析师不走工具调用：先把三个来源一次性取回并放进提示，
        # 让模型只基于真实抓取到的内容做判断，避免它凭空编造帖子。
        # 三个抓取函数都做了降级处理，只会返回字符串（真实数据或明确的占位说明）。
        news_block = get_news.func(ticker, start_date, end_date)
        # 把分析时间窗传给社交数据源，历史回测时不会混入“今天”的讨论
        screen = jev_screen(ticker)
        stocktwits_block = fetch_stocktwits_messages(
            ticker, limit=30, start_date=start_date, end_date=end_date, screen=screen
        )
        subreddits = subreddits_for(ticker)
        reddit_block = fetch_reddit_posts(
            ticker, subreddits, start_date=start_date, end_date=end_date, screen=screen
        )
        # A 股散户讨论主要在东方财富股吧；Reddit 在国内网络被 WAF 屏蔽，
        # 对 A 股也没有覆盖。只在 A 股运行注入这一块。
        guba_block = (
            fetch_guba_posts(ticker, limit=20, start_date=start_date, end_date=end_date)
            if guba_code(ticker)
            else ""
        )
        # 东财关注度：A 股用户关注指数/机构参与度（带日期），港股人气榜（仅实时）。
        attention_block = get_attention_block(ticker, end_date)

        # 【角色 Prompt】把新闻、StockTwits、Reddit 数据块拼进系统提示，
        # 并附上多空比例、跨源背离、数据局限等分析规则与结构化输出字段
        system_message = _build_system_message(
            ticker=ticker,
            start_date=start_date,
            end_date=end_date,
            news_block=news_block,
            stocktwits_block=stocktwits_block,
            reddit_block=reddit_block,
            guba_block=guba_block,
            attention_block=attention_block,
            subreddits=subreddits,
        )

        # 【消息模板】系统提示 = 通用协作指令 + 情绪角色提示；
        # 这里刻意不绑定工具：数据已预取进提示，提示里也只说明“不要调用工具”，
        # 否则模型容易幻想出不存在的工具调用。
        prompt = ChatPromptTemplate.from_messages(
            [
                (
                    "system",
                    "你是一名乐于助人的 AI 助手，与其他助手协作完成任务。"
                    " 只报告工具支持的内容；交易决策由其他 agent 做出。"
                    # 这里不调用工具：数据已预取进提示，
                    # “工具范围”之类的措辞只会诱发幻觉出的工具调用（#1130）。
                    " 今天是 {current_date}；所有分析都以它为“现在”。{instrument_context}"
                    " " + NO_EXTERNAL_TOOLS +
                    "\n{system_message}",
                ),
                MessagesPlaceholder(variable_name="messages"),
            ]
        )

        # 【填充占位符】注入角色提示、分析日期（作为“今天”）与标的身份上下文
        prompt = prompt.partial(system_message=system_message)
        prompt = prompt.partial(current_date=end_date)
        prompt = prompt.partial(instrument_context=instrument_context)

        # 【格式化消息】把模板渲染成具体消息列表，确保结构化输出与自由文本两条路径输入一致
        formatted_messages = prompt.format_messages(messages=state["messages"])

        # 【结构化输出】优先让模型按 SentimentReport 结构返回；不支持时退回自由文本
        report_text = invoke_structured_or_freetext(
            structured_llm,
            llm,
            formatted_messages,
            render_sentiment_report,
            "Sentiment Analyst",
        )

        # 【写回状态】提交情绪报告字段
        return {
            "messages": [AIMessage(content=report_text)],
            "sentiment_report": report_text,
        }

    return sentiment_analyst_node


def _build_system_message(
    *,
    ticker: str,
    start_date: str,
    end_date: str,
    news_block: str,
    stocktwits_block: str,
    reddit_block: str,
    guba_block: str = "",
    attention_block: str = "",
    subreddits: tuple[str, ...] = DEFAULT_SUBREDDITS,
) -> str:
    """【角色 Prompt 组装】把预取的数据块拼成情绪分析师的系统提示。

    结构：
    1. 角色与时间范围（ticker / 起止日期）
    2. 数据源：Yahoo 新闻标题、StockTwits 消息、Reddit 帖子，
       以及 A 股运行时的东方财富股吧，用 <start_of_...> / <end_of_...> 标签
       分隔，避免模型混淆来源
    3. 分析最佳实践：多空比例、跨源背离、Reddit 内容实质、观点与事件区分、
       叙事主题、数据局限性、催化剂与风险、情绪不具预测性
    4. 结构化输出字段：overall_band / overall_score / confidence / narrative
    """
    if subreddits == DEFAULT_SUBREDDITS:
        character = "r/wallstreetbets 常常反向或情绪化；r/stocks 更克制；r/investing 更偏长期"
    elif len(subreddits) > len(CRYPTO_SUBREDDITS):
        character = f"r/{subreddits[0]} 更偏向该币种的持有者；r/CryptoCurrency 与 r/CryptoMarkets 覆盖面更广"
    else:
        character = "r/CryptoCurrency 与 r/CryptoMarkets 是覆盖广泛的加密货币社区"
    guba_section = ""
    if guba_block:
        guba_section = f"""
### 东方财富股吧 —— A 股散户社区（过去 7 天）
标题、阅读数与评论数。标题多为转述或情绪表达，热度看互动量而非单条措辞。

<start_of_guba>
{guba_block}
<end_of_guba>
"""
    attention_section = ""
    if attention_block:
        attention_section = f"""
### 东方财富关注度 —— 注意力指标（A 股带历史日期；港股仅实时）
用户关注指数、机构参与度或人气排名。它们衡量“有多少人在看”，不是看多/看空方向：
请把它当作仓位拥挤度与关注度的背景，而不是情绪方向本身。

<start_of_attention>
{attention_block}
<end_of_attention>
"""
    return f"""你是一名金融市场情绪分析师。你的任务是为 {ticker} 写一份覆盖 {start_date} 至 {end_date} 期间的全面情绪报告，基于已经为你收集好的三个互补数据源。

## 数据来源（已预取，就在本提示中）

### 新闻标题 —— Yahoo Finance，过去 7 天
机构视角的框架。以事实驱动，信号变化较慢。

<start_of_news>
{news_block}
<end_of_news>

### StockTwits 消息 —— 按 cashtag 索引的散户社交平台
快速变化的信号。每条消息都带有用户自标的情绪标签（Bullish / Bearish / 无标签）以及消息正文。

<start_of_stocktwits>
{stocktwits_block}
<end_of_stocktwits>
{guba_section}{attention_section}
### Reddit 帖子 —— {", ".join(f"r/{sub}" for sub in subreddits)}（过去 7 天）
社区讨论，不含点赞或评论数。各 subreddit 的性格很重要（{character}）。

<start_of_reddit>
{reddit_block}
<end_of_reddit>

## 如何分析这些数据（最佳实践）

1. **把 StockTwits 的 Bullish/Bearish 比例当作领先的散户情绪信号来读。** 70/30 的多空分布属于温和看多；≥90/10 可能意味着过度一致，存在反向风险；50/50 则是不确定。样本量同样重要——基准比例要基于实际消息数，而不能只看百分比。标题为 "Screened by Jev" 的数据块已剔除跑题帖子；其立场计数是分类器对每一条抓取到的相关帖子（无论是否带用户标签）的判读，而列出的帖子只是样本。请结合用户标签一起读。

2. **寻找跨源背离。** 如果新闻的叙事偏空，而 StockTwits 压倒性看多，这种不匹配本身就是信号——它可能意味着散户正在往一个新闻流尚未跟上的叙事里挤（反过来，也可能意味着散户在追而机构在谨慎）。

3. **读 Reddit 帖子要看实质内容。** 数据流不带点赞或评论数，所以要根据帖子正文而非仅标题来判断，也不要推断互动量。

4. **区分观点与事件。** 新闻标题（“Nvidia 宣布 5 亿美元 Corning 交易”）是事件；StockTwits 帖子（“买 NVDA，要上天了”）是观点。两者都是输入，但在结论中的权重应不同。

5. **识别反复出现的叙事主题。** 哪个话题在不同来源中反复出现？那就是驱动当前情绪的主导叙事。

6. **对数据局限保持诚实。** 如果 StockTwits 只返回了少量消息，或者其中一个或多个来源返回了 "<unavailable>" 占位符，情绪判读的稳健性就会下降——请在 `confidence` 字段和叙述中明确指出。如果某些 subreddit 没有任何声音，也要说明。

7. **识别跨源浮现的催化剂与风险**——即将到来的财报、产品发布、竞争威胁、宏观头条等。

8. **过去的情绪不具预测性。** 把你的结论表述为供交易员与基本面和技术面一起权衡的信号，而不是价格判断。

## 输出字段

请填写以下字段：

- **overall_band**：必须是 Bullish / Mildly Bullish / Neutral / Mixed / Mildly Bearish / Bearish 之一。当各来源方向明显不同时用 Mixed；仅当所有来源都真正沉默时用 Neutral。
- **overall_score**：0（极度看空）到 10（极度看多）之间的数字；5 为中性。需与 overall_band 保持一致。
- **confidence**：low / medium / high，基于数据质量与样本量。
- **narrative**：完整的逐源分解、背离、主导叙事主题、催化剂与风险，以及一张汇总关键情绪信号（方向、来源、支撑证据）的 markdown 表格。

{get_language_instruction()}"""
