from datetime import datetime

from tradingagents.dataflows.vendors.alpha_vantage.common import (
    _filter_csv_by_date_range,
    _make_api_request,
)


def get_stock(
    symbol: str,
    start_date: str,
    end_date: str
) -> str:
    """
    返回过滤到指定日期区间的原始每日 OHLCV、复权收盘价以及历史拆股/分红事件。

    Args:
        symbol: 标的名。例如：symbol=IBM
        start_date: 起始日期，yyyy-mm-dd 格式
        end_date: 结束日期，yyyy-mm-dd 格式

    Returns:
        过滤到该日期区间的每日复权时间序列 CSV 字符串。
    """
    start_dt = datetime.strptime(start_date, "%Y-%m-%d")
    today = datetime.now()

    # 根据请求区间是否落在最近 100 天内选择 outputsize
    # Compact 返回最近 100 个数据点，所以先检查 start_date 是否足够新
    days_from_today_to_start = (today - start_dt).days
    outputsize = "compact" if days_from_today_to_start < 100 else "full"

    params = {
        "symbol": symbol,
        "outputsize": outputsize,
        "datatype": "csv",
    }

    response = _make_api_request("TIME_SERIES_DAILY_ADJUSTED", params)

    return _filter_csv_by_date_range(response, start_date, end_date)
