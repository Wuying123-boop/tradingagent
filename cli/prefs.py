"""上次运行的选择，作为下次运行的默认值回显。

交互流程每次都问同样的问题，而其中只有一部分有环境变量可以跳过
（分析师集合就没有）。记住的答案预填到提示中，按回车即接受；它们从不
跳过任何步骤，因此运行总是从用户见过的选择开始。

只保留运行之间稳定的答案。ticker 与分析日期不在其列：它们每次都变，
记住的日期会悄悄提供一个过时的默认值。

每个取值返回前都会对照当前选项校验，因为模型与供应商会在版本间
增删。已不再提供的记住的模型会被丢弃，而不是展示出来。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from cli.models import AnalystType, AssetType
from cli.prompts import LISTED_LIVE, _llm_provider_table, filter_analysts_for_asset_type
from tradingagents.dataflows.files import replace_file
from tradingagents.llm_clients.model_catalog import get_model_options

_PREFS_PATH = Path(os.path.expanduser("~")) / ".tradingagents" / "cli_prefs.json"

REMEMBERED = (
    "output_language", "analysts", "research_depth", "llm_provider",
    "quick_think_llm", "deep_think_llm", "backend_url",
)


def load_last_run() -> dict:
    """上一次运行的答案；没有可用内容时返回空 dict。

    便利性状态：文件不可读或损坏意味着没有默认值，
    绝不让报错挡在用户面前。
    """
    try:
        data = json.loads(_PREFS_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_last_run(selections: dict) -> None:
    """记录值得下次提供回显的答案；失败绝不致命。"""
    kept = {k: v for k, v in selections.items() if k in REMEMBERED and v not in (None, "", [])}
    kept["analysts"] = [getattr(a, "value", a) for a in kept.get("analysts", [])] or None
    kept = {k: v for k, v in kept.items() if v is not None}
    try:
        _PREFS_PATH.parent.mkdir(parents=True, exist_ok=True)
        # 并发的运行要么读到这一个文件，要么读到那一个。
        replace_file(_PREFS_PATH, lambda temp: Path(temp).write_text(json.dumps(kept, indent=2), encoding="utf-8"))
    except OSError:
        return


def sanitize(prefs: dict, asset_type) -> dict:
    """只保留现在仍可选择的那些记住的答案。"""
    kept: dict = {}
    if isinstance(prefs.get("output_language"), str):
        kept["output_language"] = prefs["output_language"]
    if prefs.get("research_depth") in (1, 3, 5):
        kept["research_depth"] = prefs["research_depth"]

    known = {a.value for a in AnalystType}
    analysts = [a for a in prefs.get("analysts") or [] if a in known]
    allowed = filter_analysts_for_asset_type([AnalystType(a) for a in analysts], AssetType(asset_type))
    if allowed:
        kept["analysts"] = [a.value for a in allowed]

    provider = prefs.get("llm_provider")
    # 地区专属供应商（qwen-cn）在第二个提示中选择，因此供应商菜单
    # 匹配的是基础键。
    base = (provider or "").split("-cn")[0]
    if base and base in {key for _, key, _ in _llm_provider_table()}:
        kept["llm_provider"] = provider
        if isinstance(prefs.get("backend_url"), str) and prefs["backend_url"]:
            kept["backend_url"] = prefs["backend_url"]
        for field, mode in (("quick_think_llm", "quick"), ("deep_think_llm", "deep")):
            try:
                offered = {model for _, model in get_model_options(base, mode)}
            except KeyError:
                continue
            # 实时列出的模型不在目录中，因此任何模型 ID 都保留。
            listed_live = base in LISTED_LIVE and isinstance(prefs.get(field), str)
            if prefs.get(field) in offered or listed_live:
                kept[field] = prefs[field]
    return kept
