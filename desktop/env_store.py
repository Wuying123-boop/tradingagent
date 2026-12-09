"""API key：哪个供应商需要哪个变量，以及如何把一个 key 写入 .env。

窗口只显示 key 是否存在、来自哪里。它从不把已保存的值读回可见的控件：
粘贴过一次的 key 之后一直以掩码展示，因此窗口截图不会泄露它。
"""

from __future__ import annotations

import contextlib
import os
from pathlib import Path

from dotenv import dotenv_values, set_key

from tradingagents.llm_clients.api_key_env import PROVIDER_API_KEY_ENV, get_api_key_env
from tradingagents.llm_clients.openai_client import OPENAI_COMPATIBLE_PROVIDERS


def key_var(provider: str) -> str | None:
    """保存 ``provider`` key 的环境变量；没有则返回 None。"""
    return get_api_key_env(provider)


def key_optional(provider: str) -> bool:
    """没有该供应商的 key 是否也能启动运行。

    本地运行时与免 key 的中转服务器属于 key 可选；原生供应商
    （Anthropic、Google、Bedrock）不在 OpenAI 兼容注册表中，
    由下面的 :func:`requires_key` 处理。
    """
    spec = OPENAI_COMPATIBLE_PROVIDERS.get(provider.lower())
    return bool(spec and spec.key_optional)


def requires_key(provider: str) -> bool:
    """没有该供应商的 key 时窗口是否应拒绝启动。"""
    if key_optional(provider):
        return False
    spec = OPENAI_COMPATIBLE_PROVIDERS.get(provider.lower())
    if spec is not None and spec.credential is not None:
        return False  # signed in, not keyed
    return key_var(provider) is not None


def _file_values(env_path: Path) -> dict:
    """.env 文件中的非空值；文件不可读时按空处理。"""
    try:
        values = dotenv_values(env_path)
    except OSError:
        return {}
    return {key: value for key, value in values.items() if value}


def mask(value: str | None) -> str:
    """key 的可见形式：四个字符、一段掩码、四个字符。"""
    if not value:
        return ""
    if len(value) <= 8:
        return "•" * len(value)
    return f"{value[:4]}{'•' * 6}{value[-4:]}"


def status(provider: str, env_path: Path) -> dict:
    """``{"var", "present", "source"（"env" / ".env" / ""）, "masked"}``。"""
    var = key_var(provider)
    if var is None:
        return {"var": None, "present": False, "source": "", "masked": ""}
    from_file = _file_values(env_path).get(var)
    from_env = os.environ.get(var)
    value = from_file or from_env
    source = ".env" if from_file else ("env" if from_env else "")
    return {"var": var, "present": bool(value), "source": source, "masked": mask(value)}


def statuses(env_path: Path, providers=None) -> list[dict]:
    """每个有 key 变量的供应商一条状态，按表格顺序。"""
    names = providers if providers is not None else PROVIDER_API_KEY_ENV
    listed = []
    for provider in names:
        if key_var(provider) is None:
            continue
        listed.append({"provider": provider, **status(provider, env_path)})
    return listed


def save_key(provider: str, value: str, env_path: Path) -> str:
    """把一个供应商的 key 持久化到 .env 并写入当前进程；返回变量名。"""
    var = key_var(provider)
    if var is None:
        raise ValueError(f"{provider} has no API-key variable")
    value = value.strip()
    if not value:
        raise ValueError("key is empty")
    env_path.parent.mkdir(parents=True, exist_ok=True)
    # 该文件存有凭证：仅属主可用，不存在时以 0600 创建，
    # 存在时收紧权限（set_key 会保留读到的模式）。
    if not env_path.exists():
        env_path.touch(mode=0o600)
    with contextlib.suppress(OSError):   # Windows 没有可设置的 POSIX 权限位
        os.chmod(env_path, 0o600)
    set_key(str(env_path), var, value)
    os.environ[var] = value
    return var


def clear_key(provider: str, env_path: Path) -> None:
    """在此忘记一个 key：在 .env 中置空，并在当前进程中取消设置。"""
    var = key_var(provider)
    if var is None:
        return
    if env_path.exists():
        set_key(str(env_path), var, "")
    os.environ.pop(var, None)
