"""The Letterboxd sync state machine: states, transitions, claims and queues (#208)."""

import sqlite3
from datetime import datetime, timedelta
from enum import StrEnum

CLAIM_TIMEOUT = timedelta(minutes=10)


class SyncState(StrEnum):
    PENDING = "pending"
    SYNCING = "syncing"
    SYNCED = "synced"
    FAILED = "failed"
    DIRTY = "dirty"
    DELETED = "deleted"


EDITABLE_COLUMNS = ("watched_date", "rating", "liked", "rewatch", "review_text", "tags")
_SYNC_ROW_SELECT = (
    "SELECT d.*, f.letterboxd_slug, f.tmdb_id, f.title "
    "FROM diary_entry d JOIN film f ON f.id = d.film_id"
)


def stale_before(now: str) -> str:
    return (datetime.fromisoformat(now) - CLAIM_TIMEOUT).isoformat()


def current_state(conn: sqlite3.Connection, entry_id: int) -> str:
    return conn.execute("SELECT lb_sync_state FROM diary_entry WHERE id = ?", (entry_id,)).fetchone()[0]


def pending(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        f"{_SYNC_ROW_SELECT} WHERE d.lb_sync_state IN ('pending', 'failed') ORDER BY d.id"
    ).fetchall()


def changes(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        f"{_SYNC_ROW_SELECT} WHERE d.lb_sync_state IN ('dirty', 'deleted') ORDER BY d.id"
    ).fetchall()


def missing_ids(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        """SELECT d.*, f.letterboxd_slug FROM diary_entry d JOIN film f ON f.id = d.film_id
           WHERE d.lb_sync_state IN ('synced', 'dirty', 'deleted') AND d.lb_synced_at IS NOT NULL
             AND (d.lb_entry_id IS NULL OR TRIM(d.lb_entry_id) = '')"""
    ).fetchall()


def counts(conn: sqlite3.Connection) -> dict[str, int]:
    rows = conn.execute("SELECT lb_sync_state, COUNT(*) AS n FROM diary_entry GROUP BY lb_sync_state").fetchall()
    result = {state.value: 0 for state in SyncState}
    result.update({r["lb_sync_state"]: r["n"] for r in rows})
    return result


def entry(conn: sqlite3.Connection, entry_id: int) -> sqlite3.Row | None:
    return conn.execute(f"{_SYNC_ROW_SELECT} WHERE d.id = ?", (entry_id,)).fetchone()


def set_entry_id(conn: sqlite3.Connection, entry_id: int, lb_entry_id: str) -> bool:
    cur = conn.execute(
        """UPDATE diary_entry SET lb_entry_id = ?
           WHERE id = ? AND lb_sync_state IN ('synced', 'dirty', 'deleted')
             AND (lb_entry_id IS NULL OR TRIM(lb_entry_id) = '')""",
        (lb_entry_id, entry_id),
    )
    return cur.rowcount == 1


def claim_post(conn: sqlite3.Connection, entry_id: int, now: str) -> sqlite3.Row | None:
    cur = conn.execute(
        """UPDATE diary_entry SET lb_sync_state = 'syncing', lb_claimed_at = ?
           WHERE id = ? AND lb_sync_state IN ('pending', 'failed')""",
        (now, entry_id),
    )
    return entry(conn, entry_id) if cur.rowcount == 1 else None


def claim_change(conn: sqlite3.Connection, entry_id: int, now: str) -> sqlite3.Row | None:
    cur = conn.execute(
        """UPDATE diary_entry SET lb_claimed_at = ?
           WHERE id = ? AND lb_sync_state IN ('dirty', 'deleted')
             AND (lb_claimed_at IS NULL OR lb_claimed_at < ?)""",
        (now, entry_id, stale_before(now)),
    )
    return entry(conn, entry_id) if cur.rowcount == 1 else None


def release(conn: sqlite3.Connection, entry_id: int) -> None:
    conn.execute(
        "UPDATE diary_entry SET lb_sync_state = 'pending', lb_claimed_at = NULL "
        "WHERE id = ? AND lb_sync_state = 'syncing'",
        (entry_id,),
    )


def release_stale(conn: sqlite3.Connection, now: str) -> int:
    cur = conn.execute(
        """UPDATE diary_entry SET lb_sync_state = 'pending', lb_claimed_at = NULL
           WHERE lb_sync_state = 'syncing' AND lb_claimed_at < ?""",
        (stale_before(now),),
    )
    return cur.rowcount


def posted(conn: sqlite3.Connection, entry_id: int, now: str, lb_entry_id: str | None = None) -> None:
    conn.execute(
        """UPDATE diary_entry SET lb_sync_state = CASE lb_sync_state WHEN 'syncing' THEN 'synced'
             WHEN 'pending' THEN 'synced' WHEN 'failed' THEN 'synced' ELSE lb_sync_state END,
             lb_synced_at = ?, lb_entry_id = COALESCE(?, lb_entry_id), lb_error = NULL, lb_claimed_at = NULL
           WHERE id = ?""",
        (now, lb_entry_id, entry_id),
    )


def failed(conn: sqlite3.Connection, entry_id: int, error: str | None) -> None:
    conn.execute(
        """UPDATE diary_entry SET lb_sync_state = CASE lb_sync_state WHEN 'syncing' THEN 'failed' ELSE lb_sync_state END,
             lb_error = ?, lb_claimed_at = NULL WHERE id = ?""",
        (error, entry_id),
    )


def edit_applied(conn: sqlite3.Connection, row: sqlite3.Row, now: str) -> bool:
    unchanged = " AND ".join(f"{col} IS ?" for col in EDITABLE_COLUMNS)
    cur = conn.execute(
        f"""UPDATE diary_entry SET lb_sync_state = 'synced', lb_synced_at = ?, lb_error = NULL, lb_claimed_at = NULL
            WHERE id = ? AND lb_sync_state = 'dirty' AND {unchanged}""",
        (now, row["id"], *(row[col] for col in EDITABLE_COLUMNS)),
    )
    if cur.rowcount == 1:
        return True
    failed(conn, row["id"], None)  # edited again meanwhile: next run sends it
    return False


def purged(conn: sqlite3.Connection, entry_id: int) -> None:
    conn.execute("UPDATE play_session SET diary_entry_id = NULL WHERE diary_entry_id = ?", (entry_id,))
    conn.execute("DELETE FROM diary_entry WHERE id = ? AND lb_sync_state = 'deleted'", (entry_id,))


def edited(conn: sqlite3.Connection, entry_id: int) -> None:
    conn.execute(
        "UPDATE diary_entry SET lb_sync_state = 'dirty' "
        "WHERE id = ? AND lb_sync_state IN ('synced', 'syncing')",
        (entry_id,),
    )


def deleted(conn: sqlite3.Connection, entry_id: int) -> bool:
    cur = conn.execute(
        "UPDATE diary_entry SET lb_sync_state = 'deleted' WHERE id = ? AND lb_sync_state != 'deleted'",
        (entry_id,),
    )
    return cur.rowcount == 1
