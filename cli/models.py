from enum import StrEnum


class AnalystType(StrEnum):
    MARKET = "market"
    # 存储值保持 "social"，兼容已保存的配置与按字符串键传参的调用方；
    # 用户看到的名称是 "Sentiment Analyst"。
    SOCIAL = "social"
    NEWS = "news"
    FUNDAMENTALS = "fundamentals"
    # 需主动开启：依赖 FinRL-Trading 检出目录（见 quant_factor 配置节），
    # 因此永不出现在默认选择里。
    QUANT = "quant"


class AssetType(StrEnum):
    STOCK = "stock"
    CRYPTO = "crypto"
