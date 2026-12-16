"""本机数据库里的用户、登录态与用户画像。"""

from __future__ import annotations

from pathlib import Path

import pytest

from web.db import Database


@pytest.fixture()
def database(tmp_path: Path) -> Database:
    return Database(tmp_path / "tradingagents.db")


def test_create_and_authenticate(database):
    user = database.create_user("alice", "secret123")
    assert user["id"] == 1
    assert user["username"] == "alice"
    assert user["profile"] == {}
    assert user["last_login_at"]
    assert database.count() == 1

    signed_in = database.authenticate("alice", "secret123")
    assert signed_in is not None and signed_in["id"] == user["id"]
    assert database.authenticate("alice", "wrong-password") is None
    assert database.authenticate("nobody", "secret123") is None
    assert database.authenticate("", "") is None


def test_usernames_are_unique_ignoring_case(database):
    database.create_user("Alice", "secret123")
    with pytest.raises(ValueError, match="已被注册"):
        database.create_user("alice", "another123")


@pytest.mark.parametrize("username,password", [("ab", "secret123"), ("alice", "123")])
def test_invalid_accounts_are_rejected(database, username, password):
    with pytest.raises(ValueError):
        database.create_user(username, password)
    with pytest.raises(ValueError):
        database.create_user("  ", "secret123")
    assert database.count() == 0


def test_profile_round_trip(database):
    user = database.create_user("alice", "secret123")
    updated = database.update_profile(
        user["id"], {"display_name": "小明", "risk_level": "balanced", "horizon": "long"}
    )
    assert updated["profile"]["display_name"] == "小明"
    assert database.get(user["id"])["profile"] == {
        "display_name": "小明",
        "risk_level": "balanced",
        "horizon": "long",
    }
    assert database.update_profile(999, {"a": "b"}) is None


def test_secret_key_persists_across_opens(tmp_path: Path):
    path = tmp_path / "tradingagents.db"
    first = Database(path).secret_key()
    assert len(first) == 64
    assert Database(path).secret_key() == first


def test_password_is_not_stored_in_plain_text(database):
    import sqlite3

    database.create_user("alice", "secret123")
    with sqlite3.connect(database.path) as connection:
        stored = connection.execute("SELECT password_hash FROM users").fetchone()[0]
    assert "secret123" not in stored


# -- 路由 ---------------------------------------------------------------------


@pytest.fixture()
def app(tmp_path: Path):
    from web.app import create_app

    app = create_app(
        env_path=tmp_path / ".env",
        conversation_dir=tmp_path / "conversations",
        trace_dir=tmp_path / "traces",
        db_path=tmp_path / "tradingagents.db",
    )
    app.testing = True
    return app


@pytest.fixture()
def client(app):
    return app.test_client()


def register(client, username="alice", password="secret123"):
    return client.post(
        "/api/auth/register", json={"username": username, "password": password}
    )


def test_pages_and_api_require_login(client):
    assert client.get("/api/meta").status_code == 401
    assert client.get("/api/conversations").status_code == 401
    response = client.get("/")
    assert response.status_code == 302
    assert "/login" in response.headers["Location"]
    assert client.get("/login").status_code == 200


def test_register_signs_in_and_returns_the_user(client):
    response = register(client)
    assert response.status_code == 200
    data = response.get_json()
    assert data["ok"] is True
    assert data["user"]["id"] == 1
    assert data["user"]["username"] == "alice"
    assert "password_hash" not in data["user"]

    assert client.get("/").status_code == 200
    assert client.get("/api/meta").status_code == 200
    assert client.get("/api/me").get_json()["user"]["username"] == "alice"


def test_register_rejects_a_duplicate_username(client):
    register(client)
    client.post("/api/auth/logout")
    again = register(client)
    assert again.status_code == 400
    assert "已被注册" in again.get_json()["error"]


def test_login_wrong_password_then_right_one(client):
    register(client)
    client.post("/api/auth/logout")
    assert client.get("/api/me").status_code == 401

    wrong = client.post(
        "/api/auth/login", json={"username": "alice", "password": "nope-nope"}
    )
    assert wrong.status_code == 401
    assert wrong.get_json()["ok"] is False

    good = client.post(
        "/api/auth/login", json={"username": "alice", "password": "secret123"}
    )
    assert good.status_code == 200
    assert client.get("/api/me").status_code == 200


def test_profile_is_saved_and_bounded(client):
    register(client)
    response = client.post("/api/profile", json={"profile": {
        "display_name": "小明",
        "risk_level": "aggressive",
        "notes": "长" * 900,
        "bad": {"nested": True},
    }})
    assert response.status_code == 200
    profile = client.get("/api/me").get_json()["user"]["profile"]
    assert profile["display_name"] == "小明"
    assert profile["risk_level"] == "aggressive"
    assert len(profile["notes"]) == 500
    assert "bad" not in profile

    invalid = client.post("/api/profile", json={"profile": "not-a-dict"})
    assert invalid.status_code == 400


def test_conversations_are_isolated_between_users(app):
    alice = app.test_client()
    register(alice, "alice")
    created = alice.post("/api/conversations", json={}).get_json()["conversation"]

    bob = app.test_client()
    register(bob, "bob")
    assert bob.get("/api/conversations").get_json()["conversations"] == []
    assert bob.get(f"/api/conversations/{created['id']}").status_code == 404
    assert bob.delete(f"/api/conversations/{created['id']}").status_code == 404

    listed = alice.get("/api/conversations").get_json()["conversations"]
    assert [item["id"] for item in listed] == [created["id"]]
