"""本机 SQLite 数据库：用户账号与用户画像。

整个 Web 端只用一个本机文件（``~/.tradingagents/tradingagents.db``），
不需要额外的数据库服务。两张表就够了：

``users``
    账号、密码哈希与画像 JSON。
``app_meta``
    键值对，目前只存 Flask 的 session 密钥，保证重启后登录态不失效。
"""

from __future__ import annotations

import json
import secrets
import sqlite3
import threading
from contextlib import closing
from datetime import datetime
from pathlib import Path

from werkzeug.security import check_password_hash, generate_password_hash

_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    profile       TEXT NOT NULL DEFAULT '{}',
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    last_login_at TEXT
);

CREATE TABLE IF NOT EXISTS app_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS conversations (
    id         TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title      TEXT NOT NULL,
    ticker     TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_conversations_user
    ON conversations (user_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS messages (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role            TEXT NOT NULL,
    text            TEXT NOT NULL DEFAULT '',
    html            TEXT NOT NULL DEFAULT '',
    run             TEXT,
    created_at      TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_messages_conversation
    ON messages (conversation_id, id);
"""

_USERNAME_MIN = 3
_USERNAME_MAX = 32
_PASSWORD_MIN = 6


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class Database:
    """用户表的读写；每次操作短暂打开连接，线程安全。"""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_schema()

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA foreign_keys=ON")
        return connection

    def _init_schema(self) -> None:
        with closing(self.connect()) as connection, connection:
            connection.executescript(_SCHEMA)

    # -- app settings ------------------------------------------------------

    def secret_key(self) -> str:
        """session 签名密钥：首次运行时生成，之后一直复用。"""
        with self._lock, closing(self.connect()) as connection, connection:
            row = connection.execute(
                "SELECT value FROM app_meta WHERE key = 'secret_key'"
            ).fetchone()
            if row is not None:
                return row["value"]
            value = secrets.token_hex(32)
            connection.execute(
                "INSERT INTO app_meta (key, value) VALUES ('secret_key', ?)", (value,)
            )
            return value

    # -- users -------------------------------------------------------------

    @staticmethod
    def _to_user(row: sqlite3.Row) -> dict:
        try:
            profile = json.loads(row["profile"] or "{}")
        except ValueError:
            profile = {}
        if not isinstance(profile, dict):
            profile = {}
        return {
            "id": row["id"],
            "username": row["username"],
            "profile": profile,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "last_login_at": row["last_login_at"] or "",
        }

    @staticmethod
    def _validate(username: str, password: str) -> None:
        if not _USERNAME_MIN <= len(username) <= _USERNAME_MAX:
            raise ValueError(f"用户名需为 {_USERNAME_MIN}-{_USERNAME_MAX} 个字符")
        if any(ch.isspace() or ord(ch) < 32 for ch in username):
            raise ValueError("用户名不能包含空白或控制字符")
        if len(password) < _PASSWORD_MIN:
            raise ValueError(f"密码至少需要 {_PASSWORD_MIN} 个字符")

    def create_user(self, username: str, password: str) -> dict:
        username = (username or "").strip()
        password = password or ""
        self._validate(username, password)
        now = _now()
        try:
            with self._lock, closing(self.connect()) as connection, connection:
                cursor = connection.execute(
                    "INSERT INTO users (username, password_hash, profile, created_at,"
                    " updated_at, last_login_at) VALUES (?, ?, '{}', ?, ?, ?)",
                    (username, generate_password_hash(password), now, now, now),
                )
                user_id = cursor.lastrowid
        except sqlite3.IntegrityError as exc:
            raise ValueError("用户名已被注册") from exc
        return self.get(user_id) or {}

    def authenticate(self, username: str, password: str) -> dict | None:
        username = (username or "").strip()
        if not username or not password:
            return None
        with closing(self.connect()) as connection:
            row = connection.execute(
                "SELECT * FROM users WHERE username = ?", (username,)
            ).fetchone()
        if row is None:
            return None
        try:
            matched = check_password_hash(row["password_hash"], password)
        except ValueError:
            return None
        if not matched:
            return None
        now = _now()
        with self._lock, closing(self.connect()) as connection, connection:
            connection.execute(
                "UPDATE users SET last_login_at = ? WHERE id = ?", (now, row["id"])
            )
        return self.get(row["id"])

    def get(self, user_id: int | None) -> dict | None:
        if user_id is None:
            return None
        with closing(self.connect()) as connection:
            row = connection.execute(
                "SELECT * FROM users WHERE id = ?", (int(user_id),)
            ).fetchone()
        return self._to_user(row) if row is not None else None

    def count(self) -> int:
        with closing(self.connect()) as connection:
            row = connection.execute("SELECT COUNT(*) AS total FROM users").fetchone()
        return int(row["total"])

    def oldest_user_id(self) -> int | None:
        with closing(self.connect()) as connection:
            row = connection.execute("SELECT id FROM users ORDER BY id LIMIT 1").fetchone()
        return int(row["id"]) if row is not None else None

    def update_profile(self, user_id: int, profile: dict) -> dict | None:
        if self.get(user_id) is None:
            return None
        payload = json.dumps(profile or {}, ensure_ascii=False)
        with self._lock, closing(self.connect()) as connection, connection:
            connection.execute(
                "UPDATE users SET profile = ?, updated_at = ? WHERE id = ?",
                (payload, _now(), int(user_id)),
            )
        return self.get(user_id)
