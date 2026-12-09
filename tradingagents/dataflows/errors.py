"""供应商数据错误分类。

单一继承体系，让路由层按*行为*而非按供应商作出反应：
凡是供应商拿不到可用数据的情形，都从 ``VendorError`` 派生，路由捕获这些基类。
新增一家供应商只需抛这些（或一层以供应商命名的薄子类），不必新增 ``except`` 分支。

    VendorError
    ├── NoMarketDataError          没有可用的数据行（结果为空或数据陈旧）
    ├── VendorUnavailableError     请求被限流或失败 -> 换下一家供应商
    └── VendorNotConfiguredError   缺少 API key／配置 -> 该供应商不可用

类型的数量等于路由的不同反应数量，而不是人类可描述的原因数量：
空数据与陈旧数据走完全相同的处理，因此共用 ``NoMarketDataError``，
只靠自由文本 ``detail`` 区分。
"""

from __future__ import annotations


class VendorError(Exception):
    """供应商拿不到可用数据的所有情形之基类。"""


class NoMarketDataError(VendorError):
    """某供应商对该代码没有返回可用数据行（结果为空或数据陈旧）。

    同时携带用户请求的代码、实际查询供应商时使用的规范代码，以及自由文本
    ``detail``，让调用方能构造清晰的提示，而不是往数据通道里塞一个
    供应商特有的空字符串。
    """

    def __init__(self, symbol: str, canonical: str | None = None, detail: str = ""):
        self.symbol = symbol
        self.canonical = canonical or symbol
        self.detail = detail
        msg = f"No market data for {symbol!r}"
        if canonical and canonical != symbol:
            msg += f" (queried as {canonical!r})"
        if detail:
            msg += f": {detail}"
        super().__init__(msg)


class VendorUnavailableError(VendorError):
    """供应商无法作答：请求被限流或失败。

    这不说明标的本身的任何情况；路由会跳到下一家供应商。
    """


class VendorNotConfiguredError(VendorError, ValueError):
    """供应商已被选中，但它的 API key／配置缺失。

    同时继承 ``ValueError``，让原本捕获 ``ValueError`` 的调用方继续可用，
    而路由层又能把它当作“供应商不可用”处理。
    """
