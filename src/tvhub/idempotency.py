"""Idempotency keys: a retried request returns its first result instead of applying twice (#285).

The app sends one key per action and keeps it across retries. A key is claimed (pending) before the
request runs, completed with its response, or released when the request fails so a retry can run.
"""

import sqlite3
from datetime import datetime, timedelta

from .errors import Conflict

KEEP = timedelta(days=7)


def claim(conn: sqlite3.Connection, key: str, route: str, now: str) -> str | None:
    """Claim `key` for `route`; the stored response when it already completed, else None.

    Raises Conflict when the key is still running or was used for another route.
    """
    conn.execute(
        "DELETE FROM idempotent_request WHERE created_at < ?",
        ((datetime.fromisoformat(now) - KEEP).isoformat(),),
    )
    row = conn.execute(
        "SELECT route, response_json FROM idempotent_request WHERE key = ?", (key,)
    ).fetchone()
    if row is None:
        conn.execute(
            "INSERT INTO idempotent_request (key, route, created_at) VALUES (?, ?, ?)", (key, route, now)
        )
        return None
    if row["route"] != route:
        raise Conflict(f"idempotency key {key} was used for another request")
    if row["response_json"] is None:
        raise Conflict(f"request {key} is still in progress")
    return row["response_json"]


def complete(conn: sqlite3.Connection, key: str, response_json: str) -> None:
    conn.execute("UPDATE idempotent_request SET response_json = ? WHERE key = ?", (response_json, key))


def release(conn: sqlite3.Connection, key: str) -> None:
    conn.execute("DELETE FROM idempotent_request WHERE key = ? AND response_json IS NULL", (key,))
