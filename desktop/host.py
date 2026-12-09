"""桌面端在 Electron 与 tradingagents 图之间的 stdio 桥。

Electron 主进程以 ``python -X utf8 -u -m desktop`` 启动（包的 ``__main__``
先加载检出目录的 .env，因为 ``tradingagents`` 在导入时依据环境构建其默认
配置），并以按行分隔的 JSON 与本宿主通信：每行一个对象，UTF-8，双向。

::

    请求  →  {"id": 1, "method": "history.scan", "params": {...}}
    响应  ←  {"id": 1, "result": ...}      或  {"id": 1, "error": "..."}
    事件  ←  {"event": "run",  "kind": "stats", "payload": {...}}
             {"event": "auth", "kind": "prompt", "payload": {"text": "..."}}

stdout 只承载协议，不承载其他内容；日志写入桌面日志文件（窗口没有可打印
堆栈的控制台）。与此前的 Qt 窗口一样，同一时间只运行一次分析，因为数据层
的配置按进程共享。
"""

from __future__ import annotations

import dataclasses
import json
import logging
import queue
import sys
import threading
import traceback
from logging.handlers import RotatingFileHandler
from pathlib import Path

from desktop import prefs as desktop_prefs
from desktop.env_store import clear_key, key_optional, key_var, requires_key, save_key, statuses
from desktop.paths import app_log_path, app_prefs_path, env_file
from desktop.providers import (
    LIVE_MODEL_PROVIDERS,
    REGIONS,
    default_url,
    fetch_live_models,
    models_for,
    provider_choices,
)
from desktop.run_settings import (
    ANALYST_KEYS,
    ANALYST_LABELS,
    DATA_VENDOR_CATEGORIES,
    DATA_VENDOR_CHOICES,
    DEPTH_LABELS,
    DEPTHS,
    LANGUAGES,
    THINKING_CHOICES,
    THINKING_KEYS,
    RunSettings,
)
from tradingagents.dataflows.presets import DATA_PRESET_CHOICES

log = logging.getLogger(__name__)


def setup_logging(level: int = logging.INFO) -> None:
    """日志写在 CLI 的文件旁边；吵闹的 HTTP 客户端保持安静。

    stdout 是协议通道，因此运行失败、供应商错误或崩溃都写到这里，
    而不是打印出来。
    """
    path = app_log_path()
    handler: logging.Handler
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            path, maxBytes=2_000_000, backupCount=2, encoding="utf-8"
        )
    except OSError:
        handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(level)
    root.addHandler(handler)
    for noisy in ("httpx", "httpcore", "openai", "urllib3", "yfinance",
                  "langchain_core", "langsmith"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def _seed_prefs() -> dict:
    """记住的设置；首次启动时用 CLI 的上次运行给表单取初值。"""
    data = desktop_prefs.load()
    if app_prefs_path().exists():
        return data
    try:
        from cli.prefs import load_last_run

        last = load_last_run()
    except Exception:   # 便利性状态，绝不能致命  # noqa: BLE001
        return data
    form = data["form"]
    for key in ("output_language", "research_depth", "analysts", "llm_provider",
                "quick_think_llm", "deep_think_llm", "backend_url"):
        value = last.get(key)
        if value not in (None, "", []):
            form[key] = value
    return data


class Host:
    """在 stdio 上分发方法并流式发出事件；同一时间只跑一次分析。"""

    def __init__(self, project_root: Path) -> None:
        self.project_root = project_root
        self.env_path = env_file(project_root)
        self._write_lock = threading.Lock()
        self._stop = threading.Event()
        self._run_thread: threading.Thread | None = None
        self._busy = False
        self._auth_queue: queue.Queue[str] = queue.Queue()
        self._auth_thread: threading.Thread | None = None
        self._auth_running = False

    # -- 线路协议 ----------------------------------------------------------------

    def _send(self, message: dict) -> None:
        line = json.dumps(message, ensure_ascii=False, default=str)
        with self._write_lock:
            sys.stdout.write(line + "\n")
            sys.stdout.flush()

    def _result(self, request_id, result) -> None:
        self._send({"id": request_id, "result": result})

    def _error(self, request_id, message: str) -> None:
        self._send({"id": request_id, "error": message})

    def _event(self, channel: str, kind: str, payload) -> None:
        self._send({"event": channel, "kind": kind, "payload": payload})

    # -- 分发 --------------------------------------------------------------------

    def serve(self) -> None:
        """从 stdin 读取请求行，直到其关闭。"""
        methods = {
            "meta.bootstrap": self._meta_bootstrap,
            "meta.models": self._meta_models,
            "meta.default_url": self._meta_default_url,
            "meta.live_models": self._meta_live_models,
            "run.validate": self._run_validate,
            "run.start": self._run_start,
            "run.cancel": self._run_cancel,
            "run.canonicalize": self._run_canonicalize,
            "keys.statuses": self._keys_statuses,
            "keys.save": self._keys_save,
            "keys.clear": self._keys_clear,
            "history.scan": self._history_scan,
            "history.read": self._history_read,
            "history.memory_log": self._history_memory_log,
            "prefs.save": self._prefs_save,
            "auth.chatgpt_start": self._auth_start,
            "auth.chatgpt_respond": self._auth_respond,
            "auth.chatgpt_status": lambda _params: {"email": self._chatgpt_user()},
        }
        log.info("host ready; project=%s", self.project_root)
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                request = json.loads(line)
            except ValueError:
                log.warning("ignoring a non-JSON line: %.200s", line)
                continue
            request_id = request.get("id")
            method = methods.get(str(request.get("method") or ""))
            params = request.get("params")
            if method is None or request_id is None:
                if request_id is not None:
                    self._error(request_id, f"未知的方法：{request.get('method')}")
                continue
            try:
                self._result(request_id, method(params if isinstance(params, dict) else {}))
            except Exception as exc:   # 调用方需要这条消息  # noqa: BLE001
                log.exception("method %s failed", request.get("method"))
                self._error(request_id, str(exc) or type(exc).__name__)

    # -- 元信息 ------------------------------------------------------------------

    def _meta_bootstrap(self, _params: dict) -> dict:
        """渲染器启动时一次性需要的全部内容。"""
        import tradingagents
        from tradingagents.llm_clients.api_key_env import PROVIDER_API_KEY_ENV

        return {
            "version": tradingagents.__version__,
            "project_root": str(self.project_root),
            "env_path": str(self.env_path),
            "prefs_path": str(app_prefs_path()),
            "log_path": str(app_log_path()),
            "providers": [{"label": display, "value": key}
                          for display, key in provider_choices()],
            "regions": {key: [[label, value] for label, value in pairs]
                        for key, pairs in REGIONS.items()},
            "live_providers": sorted(LIVE_MODEL_PROVIDERS),
            "analyst_keys": list(ANALYST_KEYS),
            "analyst_labels": dict(ANALYST_LABELS),
            "languages": list(LANGUAGES),
            "depths": [{"value": depth, "label": DEPTH_LABELS[depth]} for depth in DEPTHS],
            "vendor_categories": dict(DATA_VENDOR_CATEGORIES),
            "vendor_choices": list(DATA_VENDOR_CHOICES),
            "data_presets": [
                {"value": value, "label": label} for value, label in DATA_PRESET_CHOICES
            ],
            "thinking_choices": {key: [[label, value] for label, value in pairs]
                                 for key, pairs in THINKING_CHOICES.items()},
            "thinking_keys": dict(THINKING_KEYS),
            "key_requirements": {
                provider: {"var": key_var(provider),
                           "optional": key_optional(provider),
                           "requires": requires_key(provider)}
                for provider in PROVIDER_API_KEY_ENV
            },
            "chatgpt_user": self._chatgpt_user(),
            "prefs": _seed_prefs(),
        }

    def _chatgpt_user(self) -> str:
        """已登录的 ChatGPT 账号邮箱；未登录返回 ""（仅本地文件读取）。"""
        try:
            from tradingagents.llm_clients import chatgpt_auth

            return chatgpt_auth.signed_in_as() or ""
        except Exception:   # token 存储不可读按未登录处理  # noqa: BLE001
            return ""

    def _meta_models(self, params: dict) -> list:
        mode = str(params.get("mode") or "quick")
        return [{"label": label, "value": value}
                for label, value in models_for(str(params.get("provider") or ""), mode)]

    def _meta_default_url(self, params: dict) -> str:
        return default_url(str(params.get("provider") or "")) or ""

    def _meta_live_models(self, params: dict) -> list:
        return [{"label": label, "value": value}
                for label, value in fetch_live_models(str(params.get("provider") or ""))]

    # -- 运行 --------------------------------------------------------------------

    def _settings_from(self, params: dict) -> RunSettings:
        fields = {field.name for field in dataclasses.fields(RunSettings)}
        given = params.get("settings") if isinstance(params.get("settings"), dict) else {}
        return RunSettings(**{key: value for key, value in given.items() if key in fields})

    def _run_validate(self, params: dict) -> list:
        return self._settings_from(params).validate(env_path=self.env_path)

    def _run_canonicalize(self, params: dict) -> dict:
        """数据层写法下的 ticker，以及其资产类别。"""
        from cli.prompts import detect_asset_type, parse_ticker

        ticker = parse_ticker(str(params.get("ticker") or ""))
        return {"ticker": ticker, "asset_type": detect_asset_type(ticker).value}

    def _run_start(self, params: dict) -> dict:
        if self._busy:
            raise RuntimeError("已有分析在运行")
        settings = self._settings_from(params)
        problems = settings.validate(env_path=self.env_path)
        if problems:
            raise ValueError("；".join(problems))
        self._busy = True
        self._stop.clear()
        self._run_thread = threading.Thread(
            target=self._run_work, args=(settings,), name="tradingagents-analysis", daemon=True
        )
        self._run_thread.start()
        return {"started": True}

    def _run_cancel(self, _params: dict) -> dict:
        self._stop.set()
        return {"cancelling": self._busy}

    def _run_work(self, settings: RunSettings) -> None:
        from desktop.engine import RunOutcome, run_analysis

        try:
            outcome = run_analysis(
                settings, self._run_emit, self._stop.is_set, self.env_path
            )
        except BaseException as exc:   # 最后一道防线，报告而不抛出  # noqa: BLE001
            log.exception("the analysis worker crashed")
            outcome = RunOutcome(error=str(exc) or type(exc).__name__,
                                 traceback_text=traceback.format_exc())
        finally:
            self._busy = False
        finished = dataclasses.asdict(outcome)
        # 报告事件已经带了 HTML；最终状态只对调试器有用，且可能有数百 KB。
        finished.pop("state", None)
        finished.pop("html", None)
        self._event("run", "finished", finished)

    def _run_emit(self, kind: str, payload) -> None:
        self._event("run", kind, payload)

    # -- 密钥 --------------------------------------------------------------------

    def _keys_statuses(self, _params: dict) -> list:
        return statuses(self.env_path)

    def _keys_save(self, params: dict) -> dict:
        var = save_key(str(params.get("provider") or ""),
                       str(params.get("value") or ""), self.env_path)
        return {"var": var}

    def _keys_clear(self, params: dict) -> dict:
        clear_key(str(params.get("provider") or ""), self.env_path)
        return {"cleared": True}

    # -- 历史 --------------------------------------------------------------------

    def _config(self) -> dict:
        """历史页读取路径所用的配置（不涉及任何运行）。"""
        return RunSettings(advanced=dict(desktop_prefs.load().get("config") or {})).build_config()

    def _history_scan(self, _params: dict) -> dict:
        from desktop.history import scan

        config = self._config()
        entries = scan(Path(config["results_dir"]))
        return {
            "results_dir": config["results_dir"],
            "entries": [{
                "kind": entry.kind,
                "path": str(entry.path),
                "ticker": entry.ticker,
                "trade_date": entry.trade_date,
                "rating": entry.rating,
                "modified": entry.modified,
                "title": entry.title,
                "subtitle": entry.subtitle,
            } for entry in entries],
        }

    def _history_read(self, params: dict) -> dict:
        from desktop.report_render import load_report_html

        return {"html": load_report_html(Path(str(params.get("path") or "")))}

    def _history_memory_log(self, _params: dict) -> dict:
        from desktop.history import memory_log_text

        return {"markdown": memory_log_text(Path(self._config()["memory_log_path"]))}

    # -- 偏好 --------------------------------------------------------------------

    def _prefs_save(self, params: dict) -> dict:
        data = params.get("prefs")
        if not isinstance(data, dict):
            raise ValueError("prefs 必须是一个对象")
        desktop_prefs.save(data, app_prefs_path())
        return {"saved": True}

    # -- ChatGPT 登录 ------------------------------------------------------------

    def _auth_start(self, _params: dict) -> dict:
        if self._auth_running:
            raise RuntimeError("登录已在进行中")
        self._auth_running = True
        self._auth_thread = threading.Thread(
            target=self._auth_work, name="chatgpt-login", daemon=True
        )
        self._auth_thread.start()
        return {"started": True}

    def _auth_respond(self, params: dict) -> dict:
        text = str(params.get("text") or "").strip()
        if text:
            self._auth_queue.put(text)
        return {"queued": bool(text)}

    def _auth_work(self) -> None:
        from tradingagents.llm_clients import chatgpt_auth

        try:
            email = chatgpt_auth.sign_in(
                say=lambda text: self._event("auth", "prompt", {"text": text}),
                read_line=self._auth_queue.get,
                timeout=600,
            )
        except Exception as exc:   # 由对话框展示消息  # noqa: BLE001
            log.exception("chatgpt sign-in failed")
            self._event("auth", "failed", {"message": str(exc) or type(exc).__name__})
        else:
            self._event("auth", "done", {"email": email})
        finally:
            self._auth_running = False


def serve(project_root: Path) -> None:
    """启动协议循环；由 ``desktop.__main__`` 在检出目录的 .env 加载后调用。"""
    setup_logging()
    Host(project_root).serve()
