"""Idempotency keys: a retried request returns its first result instead of applying twice (#285).

The app sends one key per action and keeps it across retries. A key is claimed (pending) before the
request runs, completed with its response, or released when the request fails so a retry can run.
"""

import sqlite3
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import timedelta

from pydantic import BaseModel

from .errors import Conflict
from .library import fresh_after

KEEP = timedelta(days=7)
# A pending key older than this is from a request that died before storing its result; a retry may run.
STALE = timedelta(minutes=10)


def once[M: BaseModel](
    db: Callable[[], AbstractContextManager[sqlite3.Connection]],
    key: str,
    scope: str,
    now: str,
    run: Callable[[], M],
    model: type[M],
) -> M:
    """Run `run` once per `key`; a repeat key returns the first result."""
    with db() as conn:
        stored = claim(conn, key, scope, now)
    if stored is not None:
        return model.model_validate_json(stored)
    try:
        result = run()
    except BaseException:
        with db() as conn:
            conn.execute("DELETE FROM idempotent_request WHERE key = ?", (key,))
        raise
    with db() as conn:
        conn.execute(
            "UPDATE idempotent_request SET response_json = ? WHERE key = ?", (result.model_dump_json(), key)
        )
    return result


def claim(conn: sqlite3.Connection, key: str, scope: str, now: str) -> str | None:
    """Claim `key` for `scope`; the stored response when it already completed, else None.

    Raises Conflict when the key is still running or was used for another scope.
    """
    conn.execute(
        "DELETE FROM idempotent_request WHERE created_at < ? OR (response_json IS NULL AND created_at < ?)",
        (fresh_after(now, KEEP), fresh_after(now, STALE)),
    )
    # INSERT OR IGNORE, not SELECT then INSERT: two concurrent claims of one key must not both insert.
    inserted = conn.execute(
        "INSERT OR IGNORE INTO idempotent_request (key, route, created_at) VALUES (?, ?, ?)", (key, scope, now)
    ).rowcount
    if inserted == 1:
        return None
    row = conn.execute(
        "SELECT route, response_json FROM idempotent_request WHERE key = ?", (key,)
    ).fetchone()
    if row["route"] != scope:
        raise Conflict(f"idempotency key {key} was used for another request")
    if row["response_json"] is None:
        raise Conflict(f"request {key} is still in progress")
    return row["response_json"]
