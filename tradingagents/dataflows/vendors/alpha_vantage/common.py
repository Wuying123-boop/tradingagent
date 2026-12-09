import json
import os
from datetime import datetime
from io import StringIO

import pandas as pd

from tradingagents.dataflows.errors import VendorNotConfiguredError, VendorUnavailableError
from tradingagents.dataflows.net import get_scrubbed

API_BASE_URL = "https://www.alphavantage.co/query"

# 网络超时（秒），避免卡住的 Alpha Vantage 请求无限拖住 CLI/agent（#990）。
REQUEST_TIMEOUT = 30


class AlphaVantageNotConfiguredError(VendorNotConfiguredError):
    """选中了 Alpha Vantage 但未配置 API key 时抛出。

    它是 VendorNotConfiguredError（因此仍是 ValueError），所以路由层的
    “供应商不可用”处理和现有的 ValueError 调用方都能照常工作。
    """
    pass


def get_api_key() -> str:
    """从环境变量读取 Alpha Vantage 的 API key。"""
    api_key = os.getenv("ALPHA_VANTAGE_API_KEY")
    if not api_key:
        raise AlphaVantageNotConfiguredError(
            "ALPHA_VANTAGE_API_KEY environment variable is not set."
        )
    return api_key


def format_datetime_for_api(date_input, end_of_day: bool = False) -> str:
    """把各种日期格式转为 Alpha Vantage 期望的 YYYYMMDDTHHMM。

    纯日期意味着午夜，即当天开始。作为窗口的结束时要传 ``end_of_day``，
    让当天本身落在窗口内，而不是把分析日发布的内容全部丢掉。
    """
    if isinstance(date_input, str):
        # 已经是正确格式就直接返回
        if len(date_input) == 13 and 'T' in date_input:
            return date_input
        # 尝试解析常见日期格式
        try:
            dt = datetime.strptime(date_input, "%Y-%m-%d")
            return dt.strftime("%Y%m%dT2359" if end_of_day else "%Y%m%dT0000")
        except ValueError:
            try:
                dt = datetime.strptime(date_input, "%Y-%m-%d %H:%M")
                return dt.strftime("%Y%m%dT%H%M")
            except ValueError:
                raise ValueError(f"Unsupported date format: {date_input}") from None
    elif isinstance(date_input, datetime):
        return date_input.strftime("%Y%m%dT%H%M")
    else:
        raise ValueError(f"Date must be string or datetime object, got {type(date_input)}")


class AlphaVantageRateLimitError(VendorUnavailableError):
    """Alpha Vantage API 超出速率限制时抛出。"""
    pass


def _make_api_request(function_name: str, params: dict) -> dict | str:
    """发起 API 请求并处理响应的辅助函数。

    Raises:
        AlphaVantageRateLimitError: API 速率限制被超出时
    """
    # 复制一份 params，避免修改调用方传入的原对象
    api_key = get_api_key()
    api_params = params.copy()
    api_params.update({
        "function": function_name,
        "apikey": api_key,
        "source": "trading_agents",
    })

    # 处理 params 或全局变量里可能存在的 entitlement 参数
    current_entitlement = globals().get('_current_entitlement')
    entitlement = api_params.get("entitlement") or current_entitlement

    if entitlement:
        api_params["entitlement"] = entitlement
    elif "entitlement" in api_params:
        # entitlement 为 None 或空时移除
        api_params.pop("entitlement", None)

    response = get_scrubbed(
        API_BASE_URL, params=api_params, timeout=REQUEST_TIMEOUT, secret=api_key
    )

    response_text = response.text

    # 错误响应是 JSON；数据响应通常是 CSV（或按数据键组织的 JSON）。
    # 非 JSON 的正文就是正常数据。
    try:
        response_json = json.loads(response_text)
    except json.JSONDecodeError:
        return response_text

    # Alpha Vantage 通过 "Information" / "Note" 报告问题。需要分类，
    # 以免真正的限流和无效/缺失的 key 被混为一谈（#991）：
    # 先检查限流措辞，因为那些提示也会提到“API key”
    # （“your API key ... 25 requests per day”）。
    def scrubbed(text: str) -> str:
        # Alpha Vantage 可能在提示里回显 key；错误文本会进入日志。
        return text.replace(api_key, "***") if api_key else text

    notice = response_json.get("Information") or response_json.get("Note")
    if notice:
        notice = scrubbed(notice)
        low = notice.lower()
        if any(m in low for m in ("rate limit", "requests per day", "call frequency", "premium")):
            raise AlphaVantageRateLimitError(f"Alpha Vantage rate limit exceeded: {notice}")
        if "api key" in low or "apikey" in low:
            # 复用现有的“未配置”错误，让坏 key 表现为真实、可行动的失败，
            # 而不是被误标为限流（#991）。
            raise AlphaVantageNotConfiguredError(f"Alpha Vantage API key invalid or missing: {notice}")

    # 被拒绝的调用会返回 {"Error Message": ...}，未知代码和格式错误的调用
    # 都是如此，所以它并不说明该标的如何（#1442）。
    rejection = response_json.get("Error Message")
    if rejection:
        raise VendorUnavailableError(f"Alpha Vantage rejected the request: {scrubbed(rejection)}")

    return response_text


def _filter_csv_by_date_range(csv_data: str, start_date: str, end_date: str) -> str:
    """
    过滤 CSV 数据，只保留指定日期区间内的行。

    Args:
        csv_data: Alpha Vantage API 返回的 CSV 字符串
        start_date: 起始日期，yyyy-mm-dd 格式
        end_date: 结束日期，yyyy-mm-dd 格式

    Returns:
        过滤后的 CSV 字符串
    """
    if not csv_data or csv_data.strip() == "":
        return csv_data

    # 故意不加保护：TIME_SERIES_DAILY_ADJUSTED 返回截至今天的完整序列，
    # 所以这次裁剪是阻止 end_date 之后 K 线进入历史运行的唯一屏障。
    # 吞掉解析失败会返回未裁剪的正文，连带未来价格一起。
    df = pd.read_csv(StringIO(csv_data))

    # 假定第一列是日期列（时间戳）
    date_col = df.columns[0]
    df[date_col] = pd.to_datetime(df[date_col])

    start_dt = pd.to_datetime(start_date)
    end_dt = pd.to_datetime(end_date)
    filtered_df = df[(df[date_col] >= start_dt) & (df[date_col] <= end_dt)]

    return filtered_df.to_csv(index=False)
