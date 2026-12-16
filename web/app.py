"""The Flask front end: one chat page over the analysis graph.

Routes:

``GET  /``                       the page
``GET  /login``                  sign in / create an account
``POST /api/auth/login``         sign in
``POST /api/auth/register``      create an account (and sign in)
``POST /api/auth/logout``        sign out
``GET  /api/me``                 the signed-in user and their profile
``POST /api/profile``            save the user's profile
``GET  /api/meta``               factors, provider list and run defaults
``GET  /api/conversations``      saved conversations, newest first
``POST /api/conversations``      a new, empty conversation
``GET  /api/conversations/<id>`` one conversation with its messages
``DELETE /api/conversations/<id>`` remove a conversation
``POST /api/chat``               a message in, a reply or a started run out
``POST /api/settings/key``       store one provider's API key in .env
``POST /api/settings/test``      ask the configured models to answer once
``GET  /api/runs/<id>/events``   the run's SSE feed (replayed from the start)
``POST /api/runs/<id>/stop``     ask the run to stop after its current step
``GET  /api/runs/<id>/report``   the finished run's one-page HTML report
``GET  /api/runs/<id>/trace``    a finished run's saved event trail (replay)
``GET  /api/runs/<id>``          the run's status and terminal summary

The analysis itself is driven by ``desktop.engine.run_analysis`` — the same
plain-Python engine the desktop app uses — so the web page validates, streams
and saves runs exactly the way the other front ends do.
"""

from __future__ import annotations

import json
import logging
import os
import re
from datetime import date, datetime, timedelta
from pathlib import Path

from flask import (
    Flask,
    Response,
    abort,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    url_for,
)

import tradingagents
from tradingagents.dataflows.presets import DATA_PRESET_CHOICES
from tradingagents.dataflows.symbols import safe_ticker_component
from tradingagents.default_config import DEFAULT_CONFIG
from tradingagents.llm_clients.api_key_env import get_api_key_env
from web.auth import sign_in, sign_out, signed_in_user_id
from web.chat import find_date, find_ticker
from web.conversations import ConversationStore
from web.data_probe import probe_price_data
from web.db import Database
from web.env_store import requires_key, save_key, status
from web.model_probe import test_models
from web.paths import app_home, env_file, find_project_root
from web.providers import (
    base_provider,
    default_model,
    default_url,
    display_name,
    models_for,
    provider_choices,
    provider_keys,
    requires_endpoint,
)
from web.runs import RunManager, localize_decision, render_markdown
from web.settings import (
    ANALYST_KEYS,
    DEPTH_LABELS,
    DEPTHS,
    LANGUAGES,
    RunSettings,
)
from web.symbols import detect_asset_type, parse_analysis_date

PROJECT_ROOT = find_project_root()
ENV_PATH = env_file(PROJECT_ROOT)

log = logging.getLogger(__name__)

_RUN_ID_RE = re.compile(r"[0-9a-f]{12}")

FACTORS = (
    {"key": "market", "label": "技术面", "desc": "价格走势、MACD / RSI 等技术指标"},
    {"key": "social", "label": "情绪面", "desc": "新闻标题、StockTwits、Reddit 讨论"},
    {"key": "news", "label": "新闻", "desc": "公司新闻与全球宏观事件"},
    {"key": "fundamentals", "label": "基本面", "desc": "财务报表、估值与经营质量"},
    {"key": "quant", "label": "量化因子", "desc": "FinRL 自适应轮动因子信号"},
)
FACTOR_LABELS = {factor["key"]: factor["label"] for factor in FACTORS}

DEFAULT_ANALYSTS = ["market", "social", "news", "fundamentals"]

# Providers whose key is present but that are not the configured one may still
# be the sensible default (a shell with only DASHSCOPE_API_KEY set, say).
_AUTO_PROVIDER_ORDER = (
    "qwen", "qwen-cn", "deepseek", "openai", "anthropic", "google",
    "glm", "glm-cn", "kimi", "minimax", "minimax-cn", "xai",
    "mistral", "groq", "nvidia", "openrouter",
)


# -- defaults ---------------------------------------------------------------


def _key_present(provider: str, env_path: Path) -> bool:
    try:
        return bool(status(provider, env_path)["present"])
    except Exception:
        return False


def _provider_ready(provider: str, env_path: Path) -> bool:
    if provider in ("ollama", "openai_compatible"):
        return True
    if base_provider(provider) == "chatgpt":
        try:
            from tradingagents.llm_clients import chatgpt_auth

            return chatgpt_auth.signed_in_as() is not None
        except Exception:
            return False
    return requires_key(provider) and _key_present(provider, env_path)


def _initial_provider(env_path: Path) -> str:
    """The provider the page starts on: the configured one when usable."""
    configured = (DEFAULT_CONFIG.get("llm_provider") or "openai").lower()
    if os.environ.get("TRADINGAGENTS_LLM_PROVIDER"):
        return configured
    if _provider_ready(configured, env_path):
        return configured
    for key in _AUTO_PROVIDER_ORDER:
        if _provider_ready(key, env_path):
            return key
    return configured


def _default_models(provider: str) -> tuple[str, str]:
    quick = default_model(provider, "quick")
    deep = default_model(provider, "deep")
    if provider == (DEFAULT_CONFIG.get("llm_provider") or "").lower():
        quick = DEFAULT_CONFIG.get("quick_think_llm") or quick
        deep = DEFAULT_CONFIG.get("deep_think_llm") or deep
    return quick, deep


def _provider_entries(env_path: Path) -> list[dict]:
    keys: list[str] = []
    for _label, key in provider_choices():
        if key not in keys:
            keys.append(key)
        if key in ("qwen", "glm", "minimax") and f"{key}-cn" not in keys:
            keys.append(f"{key}-cn")

    entries = []
    for key in keys:
        entries.append({
            "key": key,
            "label": display_name(key),
            "default_url": default_url(key) or "",
            "key_var": get_api_key_env(key),
            "key_present": _key_present(key, env_path),
            "requires_key": bool(requires_key(key)),
            "requires_endpoint": bool(requires_endpoint(key)),
            "models": {
                mode: [
                    {"label": label, "value": value}
                    for label, value in models_for(key, mode)
                    if value != "custom"
                ]
                for mode in ("quick", "deep")
            },
        })
    return entries


# -- replies ----------------------------------------------------------------


def _reply(text: str) -> dict:
    return {"reply": text, "reply_html": render_markdown(text)}


def _guidance() -> dict:
    return _reply(
        "我还没有在消息里识别到标的代码。可以这样开始：\n\n"
        "- 「分析 NVDA」\n"
        "- 「分析 0700.HK 2026-11-28」\n"
        "- 「看看 BTC-USD」\n\n"
        "右侧「设置」中的「信息因子」决定 Agent 团队会收集哪些维度的数据。"
    )


def _last_run_digest(manager: RunManager) -> dict | None:
    run = manager.last_decided()
    if run is None:
        return None
    snippet = run.final_decision.strip()
    if len(snippet) > 700:
        snippet = snippet[:700].rstrip() + "…"
    rating = run.rating or "—"
    return _reply(
        f"上一轮 **{run.ticker}**（{run.trade_date}）的最终评级是 **{rating}**。"
        f"组合经理的结论摘录：\n\n{snippet}\n\n---\n"
        "想开始新一轮分析，直接输入标的，例如「分析 AAPL」。"
    )


# -- application ------------------------------------------------------------


def _with_conversation(payload: dict, conversation: dict) -> dict:
    payload["conversation"] = {
        "id": conversation["id"],
        "title": conversation.get("title") or "新对话",
    }
    return payload


def _conversation_summary(conversation: dict) -> dict:
    return {
        "id": conversation["id"],
        "title": conversation.get("title") or "新对话",
        "updated": conversation.get("updated") or "",
        "ticker": conversation.get("ticker") or "",
    }


_PROFILE_TEXT_LIMIT = 500
_PROFILE_JSON_LIMIT = 8000


def _public_user(user: dict) -> dict:
    """The user fields the page may see (never the password hash)."""
    return {
        "id": user.get("id"),
        "username": user.get("username") or "",
        "profile": user.get("profile") or {},
        "created_at": user.get("created_at") or "",
        "last_login_at": user.get("last_login_at") or "",
    }


def _clean_profile(profile: dict) -> dict:
    """Keep only plain values, trimmed and bounded, before storing the profile."""
    cleaned: dict = {}
    for key, value in profile.items():
        if not isinstance(key, str):
            continue
        key = key.strip()[:40]
        if not key:
            continue
        if isinstance(value, (bool, int, float)):
            cleaned[key] = value
        elif isinstance(value, str):
            cleaned[key] = value.strip()[:_PROFILE_TEXT_LIMIT]
    return cleaned


# Pages and routes that stay reachable without signing in.
_PUBLIC_ENDPOINTS = {"static", "login_page", "api_auth_login", "api_auth_register"}


def create_app(
    env_path: Path | None = None,
    conversation_dir: Path | None = None,
    trace_dir: Path | None = None,
    db_path: Path | None = None,
) -> Flask:
    app = Flask(__name__)
    app.json.ensure_ascii = False
    env_path = Path(env_path) if env_path is not None else ENV_PATH
    database = Database(
        Path(db_path) if db_path is not None else app_home() / "tradingagents.db"
    )
    app.config.update(
        SECRET_KEY=database.secret_key(),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        PERMANENT_SESSION_LIFETIME=timedelta(days=30),
    )
    store = ConversationStore(database)
    legacy_dir = (
        Path(conversation_dir) if conversation_dir is not None
        else app_home() / "web_conversations"
    )
    store.import_legacy(legacy_dir)
    traces = Path(trace_dir) if trace_dir is not None else app_home() / "web_traces"
    traces.mkdir(parents=True, exist_ok=True)

    def _trace_path(run_id: str) -> Path | None:
        if not _RUN_ID_RE.fullmatch(run_id or ""):
            return None
        return traces / f"{run_id}.json"

    def _save_trace(run, payload: dict) -> None:
        """Write the finished run's event trail, so the page can replay it later."""
        path = _trace_path(run.id)
        if path is None:
            return
        record = {
            "id": run.id,
            "ticker": run.ticker,
            "trade_date": run.trade_date,
            "status": run.status,
            "rating": payload.get("rating") or "",
            "elapsed": payload.get("elapsed"),
            "report_url": payload.get("report_url") or "",
            "report_dir": payload.get("report_dir") or "",
            "html_path": payload.get("html_path") or "",
            "markdown_path": payload.get("markdown_path") or "",
            "language": run.settings.output_language,
            "saved": datetime.now().isoformat(timespec="seconds"),
            "events": run.events(),
        }
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(record, ensure_ascii=False, default=str), encoding="utf-8")
        os.replace(tmp, path)

    def _record_finish(run, payload: dict) -> None:
        """Persist a run's trace and mirror its outcome into its conversation."""
        try:
            _save_trace(run, payload)
        except Exception:   # a broken trace file must not lose the conversation record
            log.exception("saving the run trace failed")
        if not run.conversation_id:
            return
        final_text = ""
        if run.status == "done":
            final_text = localize_decision(
                run.final_decision.strip(), run.settings.output_language
            )
        store.update_run(
            run.conversation_id,
            run.id,
            status=run.status,
            rating=payload.get("rating") or "",
            elapsed=payload.get("elapsed"),
            report_url=payload.get("report_url") or "",
            report_dir=payload.get("report_dir") or "",
            html_path=payload.get("html_path") or "",
            markdown_path=payload.get("markdown_path") or "",
            error=payload.get("error") or "",
            final_text=final_text,
            final_html=render_markdown(final_text) if final_text else "",
        )
        if run.status != "failed":
            return
        error = payload.get("error") or "未知错误"
        if re.search(r"api.?key|401|unauthor", error, re.IGNORECASE):
            hint = (
                "请检查密钥是否有效；Qwen / GLM / MiniMax 的区域账号还需在"
                "「模型服务」中选择对应区域（如「Qwen · 中国」）。"
            )
        else:
            hint = "可以检查右侧「设置」中「模型服务」的配置后重试。"
        text = f"这次运行失败了：{error}。{hint}"
        store.add_message(run.conversation_id, {
            "role": "assistant",
            "text": text,
            "html": render_markdown(text),
        })

    manager = RunManager(env_path, on_finish=_record_finish)
    app.extensions["run_manager"] = manager
    app.extensions["conversation_store"] = store
    app.extensions["database"] = database

    def _owned(conversation: dict | None) -> bool:
        """The conversation must belong to the signed-in user."""
        return conversation is not None and conversation.get("owner") == g.user["id"]

    @app.before_request
    def _require_login():
        g.user = None
        if request.endpoint in _PUBLIC_ENDPOINTS:
            return None
        user_id = signed_in_user_id()
        user = database.get(user_id) if user_id is not None else None
        if user is None:
            if user_id is not None:
                sign_out()
            if request.path.startswith("/api/"):
                return jsonify({"ok": False, "error": "未登录"}), 401
            return redirect(url_for("login_page"))
        g.user = user
        return None

    # -- accounts -----------------------------------------------------------

    @app.get("/login")
    def login_page():
        if database.get(signed_in_user_id()) is not None:
            return redirect(url_for("index"))
        return render_template("auth.html", version=tradingagents.__version__)

    @app.post("/api/auth/register")
    def api_auth_register():
        body = request.get_json(silent=True) or {}
        if not isinstance(body, dict):
            body = {}
        try:
            user = database.create_user(
                str(body.get("username") or ""), str(body.get("password") or "")
            )
        except ValueError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400
        store.import_legacy(legacy_dir)
        sign_in(user)
        return jsonify({"ok": True, "user": _public_user(user)})

    @app.post("/api/auth/login")
    def api_auth_login():
        body = request.get_json(silent=True) or {}
        if not isinstance(body, dict):
            body = {}
        user = database.authenticate(
            str(body.get("username") or ""), str(body.get("password") or "")
        )
        if user is None:
            return jsonify({"ok": False, "error": "用户名或密码不正确"}), 401
        sign_in(user)
        return jsonify({"ok": True, "user": _public_user(user)})

    @app.post("/api/auth/logout")
    def api_auth_logout():
        sign_out()
        return jsonify({"ok": True})

    @app.get("/api/me")
    def api_me():
        return jsonify({"user": _public_user(g.user)})

    @app.post("/api/profile")
    def api_profile():
        body = request.get_json(silent=True) or {}
        profile = body.get("profile") if isinstance(body, dict) else None
        if not isinstance(profile, dict):
            return jsonify({"ok": False, "error": "用户画像格式无效"}), 400
        cleaned = _clean_profile(profile)
        if len(json.dumps(cleaned, ensure_ascii=False)) > _PROFILE_JSON_LIMIT:
            return jsonify({"ok": False, "error": "用户画像内容过长"}), 400
        user = database.update_profile(g.user["id"], cleaned)
        if user is None:
            abort(404)
        return jsonify({"ok": True, "user": _public_user(user)})

    @app.get("/")
    def index():
        return render_template("index.html", version=tradingagents.__version__)

    @app.get("/api/meta")
    def api_meta():
        provider = _initial_provider(env_path)
        quick, deep = _default_models(provider)
        presets = [{"value": value, "label": label} for value, label in DATA_PRESET_CHOICES]
        preset_values = {item["value"] for item in presets}
        preset = DEFAULT_CONFIG.get("data_preset") or ""
        if preset not in preset_values:
            preset = ""
        language = DEFAULT_CONFIG.get("output_language") if os.environ.get(
            "TRADINGAGENTS_OUTPUT_LANGUAGE") else "Chinese"
        if language not in LANGUAGES:
            language = "Chinese"
        depth = DEFAULT_CONFIG.get("max_debate_rounds")
        if depth not in DEPTHS:
            depth = 1
        today = date.today().isoformat()
        return jsonify({
            "version": tradingagents.__version__,
            "factors": list(FACTORS),
            "presets": presets,
            "depths": [{"value": value, "label": DEPTH_LABELS[value]} for value in DEPTHS],
            "languages": list(LANGUAGES),
            "defaults": {
                "analysts": list(DEFAULT_ANALYSTS),
                "date": today,
                "depth": depth,
                "language": language,
                "preset": preset,
                "provider": provider,
                "quick_model": quick,
                "deep_model": deep,
                "backend_url": "",
            },
            "providers": _provider_entries(env_path),
            "max_date": today,
        })

    # -- conversations ------------------------------------------------------

    @app.get("/api/conversations")
    def api_conversations():
        return jsonify({"conversations": store.list(owner=g.user["id"])})

    @app.post("/api/conversations")
    def api_conversation_create():
        body = request.get_json(silent=True) or {}
        title = str(body.get("title") or "").strip() if isinstance(body, dict) else ""
        conversation = store.create(title, owner=g.user["id"]) if title \
            else store.create(owner=g.user["id"])
        return jsonify({"conversation": _conversation_summary(conversation)})

    @app.get("/api/conversations/<conversation_id>")
    def api_conversation(conversation_id: str):
        conversation = store.get(conversation_id)
        if not _owned(conversation):
            abort(404)
        messages = []
        for raw in conversation.get("messages") or []:
            message = dict(raw)
            run = message.get("run")
            if isinstance(run, dict):
                run = dict(run)
                run_id = str(run.get("id") or "")
                live = manager.get(run_id)
                trace_file = _trace_path(run_id)
                run["trace"] = live is not None or (
                    trace_file is not None and trace_file.is_file()
                )
                if live is not None:
                    run["live"] = True
                    run["status"] = live.status
                    if live.rating:
                        run["rating"] = live.rating
                    if live.summary.get("report_url"):
                        run["report_url"] = live.summary["report_url"]
                    if live.summary.get("elapsed") is not None:
                        run["elapsed"] = live.summary["elapsed"]
                message["run"] = run
            messages.append(message)
        return jsonify({
            "id": conversation["id"],
            "title": conversation.get("title") or "新对话",
            "updated": conversation.get("updated") or "",
            "ticker": conversation.get("ticker") or "",
            "messages": messages,
        })

    @app.delete("/api/conversations/<conversation_id>")
    def api_conversation_delete(conversation_id: str):
        if not _owned(store.get(conversation_id)):
            abort(404)
        if not store.delete(conversation_id):
            abort(404)
        return jsonify({"ok": True})

    # -- chat ---------------------------------------------------------------

    @app.post("/api/chat")
    def api_chat():
        body = request.get_json(silent=True) or {}
        if not isinstance(body, dict):
            body = {}
        message = str(body.get("message") or "").strip()
        options = body.get("options") if isinstance(body.get("options"), dict) else {}

        if not message:
            return jsonify(_reply("请先输入内容，例如：分析 NVDA"))

        conversation = store.get(str(body.get("conversation_id") or "").strip())
        if not _owned(conversation):
            conversation = store.create(owner=g.user["id"])

        conversation = store.add_message(
            conversation["id"], {"role": "user", "text": message}
        ) or conversation

        def reply(text: str, run: dict | None = None, ticker: str = "") -> dict:
            record = {
                "role": "assistant",
                "text": text,
                "html": render_markdown(text),
            }
            if run is not None:
                record["run"] = run
            store.add_message(conversation["id"], record, ticker=ticker)
            payload = {"reply": text, "reply_html": record["html"]}
            return _with_conversation(payload, conversation)

        active = manager.active()
        if active is not None:
            return jsonify(reply(
                f"当前还有一次分析正在进行（**{active.ticker}** · {active.trade_date}）。"
                "等它结束，或在卡片上点击「停止」后再试。"
            ))

        ticker = find_ticker(message)
        if ticker is None:
            digest = _last_run_digest(manager)
            return jsonify(reply(digest["reply"] if digest else _guidance()["reply"]))

        trade_date = (
            find_date(message)
            or str(options.get("date") or "").strip()
            or date.today().isoformat()
        )
        try:
            trade_date = parse_analysis_date(trade_date)
        except ValueError:
            return jsonify(reply(
                f"分析日期 **{trade_date}** 无效：请使用 YYYY-MM-DD 格式，且不能晚于今天。"
            ))

        chosen = {str(key) for key in (options.get("analysts") or [])}
        analysts = [key for key in ANALYST_KEYS if key in chosen]
        notes: list[str] = []
        try:
            asset = detect_asset_type(ticker).value
        except Exception:
            asset = "stock"
        if asset == "crypto" and "fundamentals" in analysts:
            analysts = [key for key in analysts if key != "fundamentals"]
            notes.append("加密货币标的没有基本面数据，已自动取消「基本面」因子。")
        if not analysts:
            return jsonify(reply("右侧「设置」中至少选择一个信息因子，我才能开始收集数据。"))

        try:
            depth = int(options.get("depth") or 1)
        except (TypeError, ValueError):
            depth = 0
        if depth not in DEPTHS:
            depth = 1
        language = str(options.get("language") or "").strip() or "Chinese"
        preset = str(options.get("preset") or "").strip().lower()
        provider = str(options.get("provider") or "").strip().lower() or _initial_provider(env_path)
        quick = str(options.get("quick_model") or "").strip() or default_model(provider, "quick")
        deep = str(options.get("deep_model") or "").strip() or default_model(provider, "deep")
        backend_url = str(options.get("backend_url") or "").strip()

        settings = RunSettings(
            ticker=ticker,
            trade_date=trade_date,
            analysts=analysts,
            llm_provider=provider,
            quick_think_llm=quick,
            deep_think_llm=deep,
            backend_url=backend_url,
            output_language=language,
            research_depth=depth,
            save_report=True,
            html_report=True,
            advanced={"data_preset": preset} if preset else {},
        )
        problems = settings.validate(env_path=env_path)
        if problems:
            items = "\n".join(f"- {problem}" for problem in problems)
            return jsonify(reply(
                f"还不能开始这次分析：\n\n{items}\n\n"
                "调整右侧「设置」中的「模型服务」后重新发送即可。"
            ))

        try:
            probe_config = settings.build_config()
        except Exception:
            log.exception("building the probe config failed")
            probe_config = None
        probe_failure = (
            probe_price_data(settings.canonical_ticker(), trade_date, probe_config)
            if probe_config is not None else None
        )
        if probe_failure:
            return jsonify(reply(
                "**数据源检测未通过，本次分析没有开始。**\n\n"
                f"- 标的：**{ticker}**（{trade_date}）\n"
                f"- 原因：{probe_failure}\n\n"
                "行情数据是各分析师工作的基础；数据源恢复前开始，只会得到一份"
                "「数据不可用」的报告。请稍后重试，或在「设置 → 数据来源」中"
                "切换数据源预设。"
            ))

        try:
            run = manager.start(settings, conversation_id=conversation["id"])
        except RuntimeError:
            return jsonify(reply("当前还有一次分析正在进行，请稍后再试。"))

        reply_text = (
            "已收到，分析师团队出发。\n\n"
            f"- 标的：**{ticker}**\n"
            f"- 分析日期：{trade_date}\n"
            f"- 信息因子：{'、'.join(FACTOR_LABELS[key] for key in analysts)}\n"
            f"- 研究深度：{DEPTH_LABELS.get(depth, depth)}\n"
            + (("\n" + "\n".join(notes)) if notes else "")
            + "\n\n研究过程会实时显示在下方；完成后在对话中给出研究结果，"
            "执行细节可切换到右上角「轨迹」回看。"
        )
        run_info = {
            "id": run.id,
            "ticker": ticker,
            "trade_date": trade_date,
            "status": "running",
        }
        payload = reply(reply_text, run_info, ticker=ticker)
        payload["run_id"] = run.id
        payload["run"] = run_info
        return jsonify(payload)

    # -- settings -----------------------------------------------------------

    @app.post("/api/settings/key")
    def api_settings_key():
        body = request.get_json(silent=True) or {}
        if not isinstance(body, dict):
            body = {}
        provider = str(body.get("provider") or "").strip().lower()
        value = str(body.get("key") or "").strip()
        if not provider:
            return jsonify({"ok": False, "error": "缺少服务商参数"})
        if not value:
            return jsonify({"ok": False, "error": "请先粘贴 API Key"})
        if len(value) > 4096 or any(ch in value for ch in "\r\n"):
            return jsonify({"ok": False, "error": "密钥格式无效"})

        try:
            var = save_key(provider, value, env_path)
        except ValueError as exc:
            return jsonify({"ok": False, "error": str(exc)})
        return jsonify({"ok": True, "var": var})

    @app.post("/api/settings/test")
    def api_settings_test():
        """Ask both model tiers to answer a tiny prompt; never raises."""
        body = request.get_json(silent=True) or {}
        if not isinstance(body, dict):
            body = {}
        provider = str(body.get("provider") or "").strip().lower()
        quick = str(body.get("quick_model") or "").strip()
        deep = str(body.get("deep_model") or "").strip()
        backend_url = str(body.get("backend_url") or "").strip()

        if base_provider(provider) not in provider_keys():
            return jsonify({
                "ok": False,
                "error": f"未知的模型服务商：{provider or '（空）'}",
            })
        if not quick or not deep:
            return jsonify({"ok": False, "error": "快速模型与深度模型都必须填写。"})
        if backend_url and not backend_url.lower().startswith(("http://", "https://")):
            return jsonify({"ok": False, "error": "接口地址必须以 http:// 或 https:// 开头。"})
        if requires_endpoint(provider) and not backend_url:
            return jsonify({
                "ok": False,
                "error": f"{display_name(provider)}需要填写接口地址。",
            })
        from tradingagents.llm_clients.openai_client import check_endpoint

        try:
            check_endpoint(provider, backend_url or None)
        except ValueError as exc:
            return jsonify({"ok": False, "error": str(exc)})

        config = DEFAULT_CONFIG.copy()
        config["llm_provider"] = provider
        config["quick_think_llm"] = quick
        config["deep_think_llm"] = deep
        config["backend_url"] = backend_url or default_url(provider)
        models = test_models(config)
        return jsonify({
            "ok": all(item["ok"] for item in models),
            "models": models,
        })

    # -- runs ---------------------------------------------------------------

    @app.get("/api/runs/<run_id>/events")
    def api_run_events(run_id: str):
        run = manager.get(run_id)
        if run is None:
            abort(404)

        def generate():
            index = 0
            while True:
                events, finished = run.wait(index, timeout=15.0)
                if not events:
                    if finished:
                        break
                    yield ": ping\n\n"
                    continue
                for event in events:
                    index = event["seq"] + 1
                    yield f"data: {json.dumps(event, ensure_ascii=False, default=str)}\n\n"

        return Response(generate(), mimetype="text/event-stream", headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        })

    @app.post("/api/runs/<run_id>/stop")
    def api_run_stop(run_id: str):
        run = manager.get(run_id)
        if run is None:
            abort(404)
        run.stop_event.set()
        return jsonify({"ok": True})

    @app.get("/api/runs/<run_id>/trace")
    def api_run_trace(run_id: str):
        path = _trace_path(run_id)
        if path is not None and path.is_file():
            try:
                return jsonify(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                pass
        run = manager.get(run_id)
        if run is None:
            abort(404)
        summary = run.summary or {}
        return jsonify({
            "id": run.id,
            "ticker": run.ticker,
            "trade_date": run.trade_date,
            "status": run.status,
            "rating": run.rating or summary.get("rating") or "",
            "elapsed": summary.get("elapsed"),
            "report_url": summary.get("report_url") or "",
            "saved": "",
            "events": run.events(),
        })

    def _report_from_record(record: dict) -> Path | None:
        """The report file a stored run points at: exact path, dir, or newest match."""
        candidates = []
        html_path = str(record.get("html_path") or "").strip()
        if html_path:
            candidates.append(Path(html_path).expanduser())
        report_dir = str(record.get("report_dir") or "").strip()
        if report_dir:
            candidates.append(Path(report_dir).expanduser() / "complete_report.html")
        for candidate in candidates:
            if candidate.is_file():
                return candidate
        ticker = str(record.get("ticker") or "").strip()
        if ticker:
            pattern = f"{safe_ticker_component(ticker)}_*"
            reports = Path(DEFAULT_CONFIG["results_dir"]) / "reports"
            matches = sorted(
                reports.glob(f"{pattern}/complete_report.html"),
                key=lambda item: item.stat().st_mtime,
                reverse=True,
            )
            if matches:
                return matches[0]
        return None

    @app.get("/api/runs/<run_id>/report")
    def api_run_report(run_id: str):
        run = manager.get(run_id)
        if run is not None and run.html:
            return Response(run.html, content_type="text/html; charset=utf-8")
        record = store.find_run(run_id, owner=g.user["id"])
        if record is not None:
            path = _report_from_record(record)
            if path is not None:
                return send_file(path, mimetype="text/html")
        run = manager.get(run_id)
        if run is not None:
            return Response("报告尚未生成。", status=404,
                            content_type="text/plain; charset=utf-8")
        return Response(
            "找不到这次运行的报告：它可能已被移动或删除。",
            status=404, content_type="text/plain; charset=utf-8",
        )

    @app.get("/api/runs/<run_id>")
    def api_run(run_id: str):
        run = manager.get(run_id)
        if run is None:
            abort(404)
        return jsonify({
            "id": run.id,
            "status": run.status,
            "ticker": run.ticker,
            "trade_date": run.trade_date,
            "rating": run.rating,
            "summary": run.summary,
        })

    return app
