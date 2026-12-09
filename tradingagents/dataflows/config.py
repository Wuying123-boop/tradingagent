from contextlib import contextmanager
from contextvars import Context, ContextVar, copy_context
from copy import deepcopy

import tradingagents.default_config as default_config

# 使用默认配置，但允许被覆盖
_config: dict | None = None

# 当前正在运行的配置。一个 graph 在整次运行期间绑定自己的配置，
# 因此即使多个 graph 共用一个进程，它调用的数据工具读到的也是该 graph 的
# 供应商设置。LangGraph 会把这个上下文带入工具调用。
_run_config: ContextVar[dict | None] = ContextVar("tradingagents_run_config", default=None)


def initialize_config():
    """用默认值初始化配置。"""
    global _config
    if _config is None:
        _config = deepcopy(default_config.DEFAULT_CONFIG)


def _merge(base: dict, config: dict) -> dict:
    """合并 ``config`` 到 ``base``：字典值合入一层，标量直接替换。"""
    for key, value in deepcopy(config).items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            base[key].update(value)
        else:
            base[key] = value
    return base


def set_config(config: dict):
    """用自定义值更新配置。

    字典值的键（如 ``data_vendors``）只合入一层，因此像
    ``{"data_vendors": {"core_stock_apis": "alpha_vantage"}}`` 这样的部分更新
    会保留默认里的其他嵌套键；标量键则直接替换。
    """
    initialize_config()
    _merge(_config, config)


@contextmanager
def run_config(config: dict):
    """在块内发生的每一次读取都返回 ``config``（在默认值之上叠加）。"""
    token = _run_config.set(_merge(deepcopy(default_config.DEFAULT_CONFIG), config))
    try:
        yield
    finally:
        _run_config.reset(token)


def run_config_context(config: dict) -> Context:
    """一个在自身内提供 ``config``（叠加在默认值之上）的 context。

    用于在步骤之间让出的运行：此时 ``run_config`` 块会在调用方上下文里
    一直开启，直到它把结果交出去为止。
    """
    context = copy_context()
    context.run(_run_config.set, _merge(deepcopy(default_config.DEFAULT_CONFIG), config))
    return context


def get_config() -> dict:
    """返回当前运行中的配置，否则返回进程级的那份。"""
    scoped = _run_config.get()
    if scoped is not None:
        return deepcopy(scoped)
    if _config is None:
        initialize_config()
    return deepcopy(_config)


initialize_config()
