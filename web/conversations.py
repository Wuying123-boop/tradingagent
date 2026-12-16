"""Saved chat conversations, kept in the local SQLite database.

A conversation is what the left rail lists: the user's messages, the
assistant's replies, and the outcome of any analysis started from them. Every
row in ``conversations`` carries the ``user_id`` of its owner (a foreign key
with ``ON DELETE CASCADE``), and its turns live in ``messages``, so the history
is tied to the account that produced it. The live run's event feed stays in
memory; ``GET /api/conversations/<id>`` says whether a stored run can still be
replayed.
"""

from __future__ import annotations

import json
import re
import threading
import uuid
from contextlib import closing, suppress
from datetime import datetime
from pathlib import Path
from typing import Any

from web.db import Database

_ID_RE = re.compile(r"[0-9a-f]{12}")
_DEFAULT_TITLE = "新对话"
_TITLE_LIMIT = 26


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _auto_title(text: str) -> str:
    line = " ".join((text or "").split())
    if not line:
        return _DEFAULT_TITLE
    if len(line) <= _TITLE_LIMIT:
        return line
    return line[:_TITLE_LIMIT].rstrip() + "…"


class ConversationStore:
    """Create, list, load, append to and delete conversations in the database."""

    def __init__(self, database: Database):
        self.database = database
        self._lock = threading.Lock()

    def _connect(self):
        return self.database.connect()

    # -- helpers -----------------------------------------------------------

    @staticmethod
    def _message(row) -> dict[str, Any]:
        message: dict[str, Any] = {"role": row["role"], "text": row["text"]}
        if row["html"]:
            message["html"] = row["html"]
        if row["run"]:
            try:
                run = json.loads(row["run"])
            except ValueError:
                run = None
            if isinstance(run, dict):
                message["run"] = run
        return message

    @staticmethod
    def _run_ticker(connection, conversation_id: str) -> str:
        for row in connection.execute(
            "SELECT run FROM messages WHERE conversation_id = ? AND run IS NOT NULL"
            " ORDER BY id",
            (conversation_id,),
        ):
            try:
                run = json.loads(row["run"])
            except ValueError:
                continue
            if isinstance(run, dict) and run.get("ticker"):
                return str(run["ticker"])
        return ""

    # -- operations --------------------------------------------------------

    def list(self, owner: int | None = None) -> list[dict[str, Any]]:
        """Conversation summaries, most recently updated first."""
        query = "SELECT id, title, updated_at, ticker FROM conversations"
        params: tuple = ()
        if owner is not None:
            query += " WHERE user_id = ?"
            params = (int(owner),)
        query += " ORDER BY updated_at DESC, rowid DESC"
        with closing(self._connect()) as connection:
            rows = connection.execute(query, params).fetchall()
            items = []
            for row in rows:
                ticker = row["ticker"] or self._run_ticker(connection, row["id"])
                items.append({
                    "id": row["id"],
                    "title": row["title"] or _DEFAULT_TITLE,
                    "updated": row["updated_at"] or "",
                    "ticker": ticker,
                })
        return items

    def create(
        self, title: str = _DEFAULT_TITLE, owner: int | None = None
    ) -> dict[str, Any]:
        if owner is None:
            raise ValueError("conversation needs an owner")
        conversation_id = uuid.uuid4().hex[:12]
        now = _now()
        title = (title or _DEFAULT_TITLE).strip() or _DEFAULT_TITLE
        with self._lock, closing(self._connect()) as connection, connection:
            connection.execute(
                "INSERT INTO conversations (id, user_id, title, ticker, created_at,"
                " updated_at) VALUES (?, ?, ?, '', ?, ?)",
                (conversation_id, int(owner), title, now, now),
            )
        return {
            "id": conversation_id,
            "owner": int(owner),
            "title": title,
            "created": now,
            "updated": now,
            "ticker": "",
            "messages": [],
        }

    def get(self, conversation_id: str) -> dict[str, Any] | None:
        if not _ID_RE.fullmatch(conversation_id or ""):
            return None
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT * FROM conversations WHERE id = ?", (conversation_id,)
            ).fetchone()
            if row is None:
                return None
            messages = connection.execute(
                "SELECT role, text, html, run FROM messages WHERE conversation_id = ?"
                " ORDER BY id",
                (conversation_id,),
            ).fetchall()
        return {
            "id": row["id"],
            "owner": row["user_id"],
            "title": row["title"] or _DEFAULT_TITLE,
            "created": row["created_at"] or "",
            "updated": row["updated_at"] or "",
            "ticker": row["ticker"] or "",
            "messages": [self._message(message) for message in messages],
        }

    def add_message(
        self,
        conversation_id: str,
        message: dict[str, Any],
        ticker: str = "",
    ) -> dict[str, Any] | None:
        """Append one message; an untitled conversation takes its title from
        the first user message. Returns the updated conversation."""
        if not _ID_RE.fullmatch(conversation_id or ""):
            return None
        role = str(message.get("role") or "user")
        text = str(message.get("text") or "")
        run = message.get("run")
        run_json = json.dumps(run, ensure_ascii=False) if isinstance(run, dict) else None
        now = _now()
        with self._lock, closing(self._connect()) as connection, connection:
            row = connection.execute(
                "SELECT title FROM conversations WHERE id = ?", (conversation_id,)
            ).fetchone()
            if row is None:
                return None
            connection.execute(
                "INSERT INTO messages (conversation_id, role, text, html, run,"
                " created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    conversation_id,
                    role,
                    text,
                    str(message.get("html") or ""),
                    run_json,
                    now,
                ),
            )
            title = row["title"]
            if role == "user" and title in ("", _DEFAULT_TITLE):
                title = _auto_title(text)
            if ticker:
                connection.execute(
                    "UPDATE conversations SET title = ?, ticker = ?, updated_at = ?"
                    " WHERE id = ?",
                    (title, ticker, now, conversation_id),
                )
            else:
                connection.execute(
                    "UPDATE conversations SET title = ?, updated_at = ? WHERE id = ?",
                    (title, now, conversation_id),
                )
        return self.get(conversation_id)

    def update_run(
        self,
        conversation_id: str,
        run_id: str,
        **fields: Any,
    ) -> dict[str, Any] | None:
        """Merge terminal fields into the message carrying ``run_id``."""
        if not _ID_RE.fullmatch(conversation_id or ""):
            return None
        with self._lock, closing(self._connect()) as connection, connection:
            if connection.execute(
                "SELECT 1 FROM conversations WHERE id = ?", (conversation_id,)
            ).fetchone() is None:
                return None
            rows = connection.execute(
                "SELECT id, run FROM messages WHERE conversation_id = ?"
                " AND run IS NOT NULL ORDER BY id",
                (conversation_id,),
            ).fetchall()
            for row in rows:
                try:
                    run = json.loads(row["run"])
                except ValueError:
                    continue
                if not isinstance(run, dict) or run.get("id") != run_id:
                    continue
                run.update(fields)
                connection.execute(
                    "UPDATE messages SET run = ? WHERE id = ?",
                    (json.dumps(run, ensure_ascii=False), row["id"]),
                )
                connection.execute(
                    "UPDATE conversations SET updated_at = ? WHERE id = ?",
                    (_now(), conversation_id),
                )
                break
        return self.get(conversation_id)

    def find_run(self, run_id: str, owner: int | None = None) -> dict[str, Any] | None:
        """The stored run record with this id, from its conversation's messages."""
        if not run_id:
            return None
        query = (
            "SELECT c.ticker AS ticker, m.run AS run FROM messages m"
            " JOIN conversations c ON c.id = m.conversation_id"
            " WHERE m.run IS NOT NULL"
        )
        params: list = []
        if owner is not None:
            query += " AND c.user_id = ?"
            params.append(int(owner))
        query += " ORDER BY m.id"
        with closing(self._connect()) as connection:
            for row in connection.execute(query, params):
                try:
                    run = json.loads(row["run"])
                except ValueError:
                    continue
                if not isinstance(run, dict) or run.get("id") != run_id:
                    continue
                record = dict(run)
                if not record.get("ticker"):
                    record["ticker"] = row["ticker"] or ""
                return record
        return None

    def delete(self, conversation_id: str) -> bool:
        if not _ID_RE.fullmatch(conversation_id or ""):
            return False
        with self._lock, closing(self._connect()) as connection, connection:
            cursor = connection.execute(
                "DELETE FROM conversations WHERE id = ?", (conversation_id,)
            )
            return cursor.rowcount > 0

    # -- upgrade -----------------------------------------------------------

    def import_legacy(self, directory: Path) -> int:
        """Import conversations saved as JSON before the database existed.

        They are attached to the oldest account and the files are moved into
        an ``imported`` subfolder, so this runs once and no history is lost.
        """
        directory = Path(directory)
        if not directory.is_dir():
            return 0
        files = sorted(directory.glob("*.json"))
        if not files:
            return 0
        owner = self.database.oldest_user_id()
        if owner is None:
            return 0
        archive = directory / "imported"
        imported = 0
        with self._lock, closing(self._connect()) as connection, connection:
            for path in files:
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if not isinstance(data, dict) or not _ID_RE.fullmatch(
                    str(data.get("id") or "")
                ):
                    continue
                exists = connection.execute(
                    "SELECT 1 FROM conversations WHERE id = ?", (data["id"],)
                ).fetchone()
                if exists is None:
                    now = _now()
                    connection.execute(
                        "INSERT INTO conversations (id, user_id, title, ticker,"
                        " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                        (
                            data["id"],
                            owner,
                            str(data.get("title") or _DEFAULT_TITLE),
                            str(data.get("ticker") or ""),
                            str(data.get("created") or now),
                            str(data.get("updated") or now),
                        ),
                    )
                    for message in data.get("messages") or []:
                        if not isinstance(message, dict):
                            continue
                        run = message.get("run")
                        connection.execute(
                            "INSERT INTO messages (conversation_id, role, text, html,"
                            " run, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                            (
                                data["id"],
                                str(message.get("role") or "user"),
                                str(message.get("text") or ""),
                                str(message.get("html") or ""),
                                json.dumps(run, ensure_ascii=False)
                                if isinstance(run, dict) else None,
                                str(message.get("created") or now),
                            ),
                        )
                    imported += 1
                archive.mkdir(parents=True, exist_ok=True)
                with suppress(OSError):
                    path.replace(archive / path.name)
        return imported
