"""The conversation store and the routes that persist chat history."""

from __future__ import annotations

import json
import time
from contextlib import closing
from pathlib import Path

import pytest
from dotenv import dotenv_values

from web.conversations import ConversationStore
from web.db import Database


@pytest.fixture()
def account(tmp_path: Path):
    database = Database(tmp_path / "tradingagents.db")
    user = database.create_user("tester", "secret123")
    return ConversationStore(database), user["id"], database


def test_create_and_get(account):
    store, owner, _ = account
    conversation = store.create(owner=owner)
    assert conversation["title"] == "新对话"
    assert conversation["owner"] == owner
    assert len(conversation["id"]) == 12
    loaded = store.get(conversation["id"])
    assert loaded is not None
    assert loaded["messages"] == []


def test_create_requires_an_owner(account):
    store, _, _ = account
    with pytest.raises(ValueError):
        store.create()


def test_invalid_id_is_rejected(account):
    store, _, _ = account
    assert store.get("../anything") is None
    assert store.delete("not-an-id") is False


def test_first_user_message_names_the_conversation(account):
    store, owner, _ = account
    conversation = store.create(owner=owner)
    store.add_message(conversation["id"], {"role": "user", "text": "  分析   NVDA  "})
    assert store.get(conversation["id"])["title"] == "分析 NVDA"


def test_long_titles_are_trimmed(account):
    store, owner, _ = account
    conversation = store.create(owner=owner)
    store.add_message(
        conversation["id"],
        {"role": "user", "text": "请帮我认真分析一下这家公司的所有业务情况" * 2},
    )
    title = store.get(conversation["id"])["title"]
    assert title.endswith("…")
    assert len(title) <= 27


def test_titles_stay_once_set(account):
    store, owner, _ = account
    conversation = store.create("自定义标题", owner=owner)
    store.add_message(conversation["id"], {"role": "user", "text": "分析 AAPL"})
    assert store.get(conversation["id"])["title"] == "自定义标题"


def test_assistant_messages_do_not_rename(account):
    store, owner, _ = account
    conversation = store.create(owner=owner)
    store.add_message(conversation["id"], {"role": "assistant", "text": "你好"})
    assert store.get(conversation["id"])["title"] == "新对话"


def test_ticker_is_stored(account):
    store, owner, _ = account
    conversation = store.create(owner=owner)
    store.add_message(
        conversation["id"], {"role": "user", "text": "分析 NVDA"}, ticker="NVDA"
    )
    assert store.get(conversation["id"])["ticker"] == "NVDA"


def test_run_fields_are_merged(account):
    store, owner, _ = account
    conversation = store.create(owner=owner)
    store.add_message(conversation["id"], {
        "role": "assistant",
        "text": "已开始",
        "run": {"id": "abc123", "status": "running"},
    })
    store.update_run(conversation["id"], "abc123", status="done", rating="Buy")
    run = store.get(conversation["id"])["messages"][0]["run"]
    assert run == {"id": "abc123", "status": "done", "rating": "Buy"}


def test_find_run_locates_the_message_carrying_it(account):
    store, owner, _ = account
    conversation = store.create(owner=owner)
    store.add_message(conversation["id"], {
        "role": "assistant",
        "text": "已开始",
        "run": {"id": "0123456789ab", "status": "running"},
    }, ticker="NVDA")
    record = store.find_run("0123456789ab", owner=owner)
    assert record is not None
    assert record["status"] == "running"
    assert record["ticker"] == "NVDA"
    assert store.find_run("ffffffffffff", owner=owner) is None
    assert store.find_run("../not-a-run", owner=owner) is None


def test_list_is_newest_first(account):
    store, owner, _ = account
    first = store.create(owner=owner)
    time.sleep(1.05)
    second = store.create(owner=owner)
    ids = [item["id"] for item in store.list(owner)]
    assert ids == [second["id"], first["id"]]


def test_list_reports_the_run_ticker(account):
    store, owner, _ = account
    conversation = store.create(owner=owner)
    store.add_message(conversation["id"], {
        "role": "assistant",
        "text": "已开始",
        "run": {"id": "abc123", "ticker": "NVDA", "status": "running"},
    })
    assert store.list(owner)[0]["ticker"] == "NVDA"


def test_list_filters_by_owner(account):
    store, owner, database = account
    other = database.create_user("other", "secret123")["id"]
    mine = store.create(owner=owner)
    theirs = store.create(owner=other)
    assert [item["id"] for item in store.list(owner)] == [mine["id"]]
    assert [item["id"] for item in store.list(other)] == [theirs["id"]]
    assert {item["id"] for item in store.list()} == {mine["id"], theirs["id"]}


def test_conversation_rows_are_tied_to_the_user(account):
    store, owner, database = account
    conversation = store.create(owner=owner)
    store.add_message(conversation["id"], {"role": "user", "text": "分析 NVDA"})
    with closing(database.connect()) as connection:
        row = connection.execute(
            "SELECT user_id, title FROM conversations WHERE id = ?",
            (conversation["id"],),
        ).fetchone()
    assert row["user_id"] == owner
    assert row["title"] == "分析 NVDA"


def test_delete_removes_the_conversation_and_its_messages(account):
    store, owner, database = account
    conversation = store.create(owner=owner)
    store.add_message(conversation["id"], {"role": "user", "text": "你好"})
    assert store.delete(conversation["id"]) is True
    assert store.get(conversation["id"]) is None
    assert store.list(owner) == []
    with closing(database.connect()) as connection:
        remaining = connection.execute(
            "SELECT COUNT(*) AS total FROM messages WHERE conversation_id = ?",
            (conversation["id"],),
        ).fetchone()["total"]
    assert remaining == 0


def test_legacy_json_conversations_are_imported(tmp_path: Path):
    database = Database(tmp_path / "tradingagents.db")
    user = database.create_user("tester", "secret123")
    store = ConversationStore(database)
    legacy = tmp_path / "web_conversations"
    legacy.mkdir()
    (legacy / "0123456789ab.json").write_text(json.dumps({
        "id": "0123456789ab",
        "title": "看看 BTC-USD",
        "ticker": "BTC-USD",
        "created": "2026-12-09T16:41:24",
        "updated": "2026-12-09T16:58:41",
        "messages": [
            {"role": "user", "text": "看看 BTC-USD"},
            {"role": "assistant", "text": "已收到", "html": "<p>已收到</p>"},
        ],
    }, ensure_ascii=False), encoding="utf-8")

    assert store.import_legacy(legacy) == 1
    loaded = store.get("0123456789ab")
    assert loaded["owner"] == user["id"]
    assert loaded["ticker"] == "BTC-USD"
    assert [message["role"] for message in loaded["messages"]] == ["user", "assistant"]
    assert not (legacy / "0123456789ab.json").exists()
    assert (legacy / "imported" / "0123456789ab.json").is_file()
    assert store.import_legacy(legacy) == 0


def test_legacy_import_waits_for_the_first_account(tmp_path: Path):
    database = Database(tmp_path / "tradingagents.db")
    store = ConversationStore(database)
    legacy = tmp_path / "web_conversations"
    legacy.mkdir()
    (legacy / "0123456789ac.json").write_text(
        json.dumps({"id": "0123456789ac", "title": "旧对话", "messages": []}),
        encoding="utf-8",
    )
    assert store.import_legacy(legacy) == 0
    assert (legacy / "0123456789ac.json").is_file()
    database.create_user("tester", "secret123")
    assert store.import_legacy(legacy) == 1


# -- the Flask routes --------------------------------------------------------


@pytest.fixture()
def client(tmp_path: Path):
    from web.app import create_app

    app = create_app(
        env_path=tmp_path / ".env",
        conversation_dir=tmp_path / "conversations",
        trace_dir=tmp_path / "traces",
        db_path=tmp_path / "tradingagents.db",
    )
    app.testing = True
    with app.test_client() as test_client:
        test_client.post(
            "/api/auth/register",
            json={"username": "tester", "password": "secret123"},
        )
        yield test_client


def test_conversation_routes_round_trip(client):
    created = client.post("/api/conversations", json={}).get_json()
    conversation_id = created["conversation"]["id"]

    listed = client.get("/api/conversations").get_json()["conversations"]
    assert [item["id"] for item in listed] == [conversation_id]

    loaded = client.get(f"/api/conversations/{conversation_id}").get_json()
    assert loaded["id"] == conversation_id
    assert loaded["messages"] == []

    assert client.delete(f"/api/conversations/{conversation_id}").status_code == 200
    assert client.get(f"/api/conversations/{conversation_id}").status_code == 404


def test_chat_persists_both_sides_of_a_turn(client):
    first = client.post("/api/chat", json={"message": "你好"}).get_json()
    conversation_id = first["conversation"]["id"]
    assert first["reply"]

    loaded = client.get(f"/api/conversations/{conversation_id}").get_json()
    assert [message["role"] for message in loaded["messages"]] == ["user", "assistant"]
    assert loaded["messages"][0]["text"] == "你好"
    assert loaded["title"] == "你好"

    second = client.post(
        "/api/chat", json={"message": "你好", "conversation_id": conversation_id}
    ).get_json()
    assert second["conversation"]["id"] == conversation_id

    loaded = client.get(f"/api/conversations/{conversation_id}").get_json()
    assert len(loaded["messages"]) == 4


def test_chat_falls_back_to_a_new_conversation(client):
    payload = client.post(
        "/api/chat", json={"message": "你好", "conversation_id": "ffffffffffff"}
    ).get_json()
    assert payload["conversation"]["id"] != "ffffffffffff"
    assert client.get("/api/conversations").get_json()["conversations"]


def test_settings_key_is_written_to_env(client, tmp_path, monkeypatch):
    from web.env_store import key_var

    var = key_var("qwen")
    monkeypatch.delenv(var, raising=False)

    response = client.post(
        "/api/settings/key", json={"provider": "qwen", "key": "sk-test-1234"}
    )
    assert response.get_json() == {"ok": True, "var": var}
    assert dotenv_values(tmp_path / ".env")[var] == "sk-test-1234"


def test_settings_key_rejects_bad_input(client):
    empty = client.post("/api/settings/key", json={"provider": "qwen", "key": ""})
    assert empty.status_code == 200
    assert empty.get_json()["ok"] is False

    unknown = client.post(
        "/api/settings/key", json={"provider": "ollama", "key": "anything"}
    ).get_json()
    assert unknown["ok"] is False


# -- traces and the report fallback -----------------------------------------


@pytest.fixture()
def app_with_dirs(tmp_path: Path):
    from web.app import create_app

    app = create_app(
        env_path=tmp_path / ".env",
        conversation_dir=tmp_path / "conversations",
        trace_dir=tmp_path / "traces",
        db_path=tmp_path / "tradingagents.db",
    )
    app.testing = True
    client = app.test_client()
    client.post(
        "/api/auth/register", json={"username": "tester", "password": "secret123"}
    )
    return app, tmp_path, client


def _save_conversation_run(app, run_id: str, **fields) -> None:
    store = app.extensions["conversation_store"]
    owner = app.extensions["database"].oldest_user_id()
    conversation = store.create(f"分析 {fields.get('ticker', 'NVDA')}", owner=owner)
    store.add_message(conversation["id"], {
        "role": "assistant",
        "text": "已开始",
        "run": {"id": run_id, "ticker": fields.get("ticker", "NVDA"),
                "trade_date": "2026-12-05", "status": "running"},
    })
    store.update_run(conversation["id"], run_id, **fields)


def test_trace_route_replays_a_saved_file(app_with_dirs):
    app, tmp_path, client = app_with_dirs
    run_id = "0123456789ab"
    record = {
        "id": run_id,
        "ticker": "NVDA",
        "status": "done",
        "events": [
            {"seq": 0, "kind": "phase", "time": "10:00:00", "data": {"text": "分析完成。"}},
        ],
    }
    (tmp_path / "traces" / f"{run_id}.json").write_text(
        json.dumps(record, ensure_ascii=False), encoding="utf-8"
    )
    payload = client.get(f"/api/runs/{run_id}/trace").get_json()
    assert payload["ticker"] == "NVDA"
    assert payload["events"][0]["kind"] == "phase"


def test_trace_route_serves_a_finished_in_memory_run(app_with_dirs):
    from web.runs import Run
    from web.settings import RunSettings

    app, _, client = app_with_dirs
    manager = app.extensions["run_manager"]
    run = Run("0123456789ac", RunSettings(ticker="NVDA", trade_date="2026-12-05"))
    run.emit("phase", "分析进行中…")
    run.finish("done", {"ok": True, "rating": "Hold"})
    manager._runs[run.id] = run
    manager._order.append(run.id)

    payload = client.get(f"/api/runs/{run.id}/trace").get_json()
    assert payload["status"] == "done"
    assert payload["rating"] == "Hold"
    assert payload["events"][0]["kind"] == "phase"


def test_trace_route_rejects_unknown_and_malformed_ids(app_with_dirs):
    app, _, client = app_with_dirs
    assert client.get("/api/runs/ffffffffffff/trace").status_code == 404
    assert client.get("/api/runs/not-a-run/trace").status_code == 404


def test_conversation_marks_runs_with_saved_traces(app_with_dirs):
    app, tmp_path, client = app_with_dirs
    run_id = "0123456789ad"
    (tmp_path / "traces" / f"{run_id}.json").write_text("{}", encoding="utf-8")
    _save_conversation_run(app, run_id, status="done")

    store = app.extensions["conversation_store"]
    listed = store.list()
    loaded = client.get(f"/api/conversations/{listed[0]['id']}").get_json()
    assert loaded["messages"][0]["run"]["trace"] is True


def test_conversation_leaves_runs_without_traces_unmarked(app_with_dirs):
    app, _, client = app_with_dirs
    _save_conversation_run(app, "0123456789ae", status="done")
    store = app.extensions["conversation_store"]
    listed = store.list()
    loaded = client.get(f"/api/conversations/{listed[0]['id']}").get_json()
    assert loaded["messages"][0]["run"]["trace"] is False


def test_report_falls_back_to_the_saved_html_file(app_with_dirs):
    app, tmp_path, client = app_with_dirs
    report = tmp_path / "out" / "complete_report.html"
    report.parent.mkdir(parents=True)
    report.write_text("<html><body>完整报告</body></html>", encoding="utf-8")
    _save_conversation_run(app, "0123456789af", status="done", html_path=str(report))

    response = client.get("/api/runs/0123456789af/report")
    assert response.status_code == 200
    assert "完整报告" in response.get_data(as_text=True)


def test_report_scan_finds_the_newest_file_for_the_ticker(app_with_dirs, monkeypatch):
    import os

    from web import app as app_module

    app, tmp_path, client = app_with_dirs
    monkeypatch.setitem(app_module.DEFAULT_CONFIG, "results_dir", str(tmp_path / "logs"))
    reports = tmp_path / "logs" / "reports"
    old = reports / "NVDA_20261201_090000" / "complete_report.html"
    new = reports / "NVDA_20261205_101500" / "complete_report.html"
    for path, text in ((old, "旧报告"), (new, "新报告")):
        path.parent.mkdir(parents=True)
        path.write_text(f"<html><body>{text}</body></html>", encoding="utf-8")
    os.utime(old, (1_000_000_000, 1_000_000_000))
    os.utime(new, (1_700_000_000, 1_700_000_000))
    _save_conversation_run(app, "0123456789b0", status="done")

    response = client.get("/api/runs/0123456789b0/report")
    assert response.status_code == 200
    assert "新报告" in response.get_data(as_text=True)


def test_report_is_404_when_nothing_is_left(app_with_dirs, monkeypatch):
    from web import app as app_module

    app, tmp_path, client = app_with_dirs
    monkeypatch.setitem(app_module.DEFAULT_CONFIG, "results_dir", str(tmp_path / "empty-logs"))
    _save_conversation_run(app, "0123456789b1", status="done")
    assert client.get("/api/runs/0123456789b1/report").status_code == 404
    assert client.get("/api/runs/ffffffffffff/report").status_code == 404


# -- the pre-run data probe ---------------------------------------------------


def _chat_options() -> dict:
    return {
        "analysts": ["market"],
        "date": "2026-12-04",
        "depth": 1,
        "language": "Chinese",
        "preset": "",
        "provider": "qwen-cn",
        "quick_model": "qwen3.8-flash",
        "deep_model": "qwen3.8-max",
        "backend_url": "",
    }


def _assume_key_present(monkeypatch) -> None:
    import web.settings as run_settings

    monkeypatch.setattr(
        run_settings, "status",
        lambda provider, env_path: {"var": "TEST_KEY", "present": True,
                                    "source": ".env", "masked": "***"},
    )


def test_chat_refuses_to_start_when_the_data_probe_fails(app_with_dirs, monkeypatch):
    from web import app as app_module

    app, _, client = app_with_dirs
    _assume_key_present(monkeypatch)
    seen = {}

    def fake_probe(ticker, trade_date, config):
        seen["args"] = (ticker, trade_date, config)
        return "行情数据源暂时不可用（网络不可达或请求被限流）。"

    monkeypatch.setattr(app_module, "probe_price_data", fake_probe)

    payload = client.post("/api/chat", json={
        "message": "分析 NVDA 2026-12-04",
        "options": _chat_options(),
    }).get_json()

    assert "数据源检测未通过" in payload["reply"]
    assert "run_id" not in payload
    assert seen["args"][:2] == ("NVDA", "2026-12-04")
    assert seen["args"][2]["llm_provider"] == "qwen-cn"
    assert app.extensions["run_manager"].active() is None


def test_chat_starts_the_run_when_the_data_probe_passes(app_with_dirs, monkeypatch):
    from types import SimpleNamespace

    from web import app as app_module

    app, _, client = app_with_dirs
    _assume_key_present(monkeypatch)
    monkeypatch.setattr(app_module, "probe_price_data", lambda *args: None)

    manager = app.extensions["run_manager"]
    monkeypatch.setattr(
        manager, "start",
        lambda settings, conversation_id="": SimpleNamespace(id="a1b2c3d4e5f6"),
    )

    payload = client.post("/api/chat", json={
        "message": "分析 NVDA 2026-12-04",
        "options": _chat_options(),
    }).get_json()

    assert payload["run_id"] == "a1b2c3d4e5f6"
    assert "已收到" in payload["reply"]
    assert payload["run"]["ticker"] == "NVDA"
