"""登录态的读写：只往 Flask session 里放用户 id。"""

from __future__ import annotations

from flask import session

USER_KEY = "user_id"


def sign_in(user: dict) -> None:
    session.clear()
    session[USER_KEY] = int(user["id"])
    session.permanent = True


def sign_out() -> None:
    session.clear()


def signed_in_user_id() -> int | None:
    value = session.get(USER_KEY)
    return value if isinstance(value, int) else None
