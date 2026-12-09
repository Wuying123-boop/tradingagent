"""价格的书写方式，所有供应商共用。"""

import math


def price_text(value: float) -> str:
    """六位有效数字、至少两位小数的价格。

    固定小数位会把不足一分钱的币种打印成 0.00，也会让货币对丢掉它的点值；
    这样处理两者都可读。
    """
    if not math.isfinite(value):
        return str(value)
    decimals = 2 if value == 0 else max(2, 5 - math.floor(math.log10(abs(value))))
    whole, _, fraction = f"{value:.{decimals}f}".partition(".")
    return f"{whole}.{fraction.rstrip('0').ljust(2, '0')}"
