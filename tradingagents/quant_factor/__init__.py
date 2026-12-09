"""量化因子集成：为量化因子分析师提供 FinRL Adaptive Rotation 信号。"""

from .curve_cache import get_strategy_curve_stats
from .engine_adapter import QuantFactorError, compute_quant_factor
from .schemas import CurveStats, QuantFactorResult, render_factor_report

__all__ = [
    "CurveStats",
    "QuantFactorError",
    "QuantFactorResult",
    "compute_quant_factor",
    "get_strategy_curve_stats",
    "render_factor_report",
]
