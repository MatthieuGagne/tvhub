"""Play sessions: at most one is playing, and Continue watching keeps the newest unfinished films.

Callers ask for a transition (start, close, finish for a watch); the single-open and retention rules
live here with the `play_session` SQL (ADR 0005). Reads never write (ADR 0006).
"""

import sqlite3

CONTINUE_WATCHING_LIMIT = 2

_SELECT = (
    "SELECT s.*, f.title, f.year, f.runtime, f.poster_url, NULLIF(f.backdrop_url, '') AS backdrop_url,"
    " f.letterboxd_slug FROM play_session s JOIN film f ON f.id = s.film_id"
)

# Films whose latest session is unfinished, most recent first: Continue watching before its limit.
_UNFINISHED = (
    " WHERE s.status = 'unfinished' AND s.id = ("
    "SELECT s2.id FROM play_session s2 WHERE s2.film_id = s.film_id "
    "ORDER BY s2.started_at DESC, s2.id DESC LIMIT 1) "
    "ORDER BY s.started_at DESC, s.id DESC"
)


def start(
    conn: sqlite3.Connection,
    film_id: int,
    service_id: str | None,
    plan_kind: str,
    now: str,
    *,
    manual: bool = False,
    channel_id: str | None = None,
) -> int:
    """Start a session for `film_id`; the one still playing is left unfinished.

    A manual session records what the TV already shows: nothing was launched, so its launch check is ok.
    """
    conn.execute("UPDATE play_session SET status = 'unfinished', ended_at = ? WHERE status = 'playing'", (now,))
    cur = conn.execute(
        """INSERT INTO play_session (film_id, service_id, plan, status, started_at, launch_check, manual, channel_id)
           VALUES (?, ?, ?, 'playing', ?, ?, ?, ?)""",
        (film_id, service_id, plan_kind, now, "ok" if manual else "pending", int(manual), channel_id),
    )
    _trim(conn)  # after the insert: the started film's old unfinished session no longer counts
    return cur.lastrowid


def get(conn: sqlite3.Connection, session_id: int) -> sqlite3.Row | None:
    return conn.execute(f"{_SELECT} WHERE s.id = ?", (session_id,)).fetchone()


def current(conn: sqlite3.Connection) -> sqlite3.Row | None:
    """The session playing now, if any."""
    return conn.execute(f"{_SELECT} WHERE s.status = 'playing' ORDER BY s.started_at DESC, s.id DESC LIMIT 1").fetchone()


def continue_watching(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(f"{_SELECT}{_UNFINISHED} LIMIT ?", (CONTINUE_WATCHING_LIMIT,)).fetchall()


def record_launch_check(conn: sqlite3.Connection, session_id: int, result: str) -> None:
    conn.execute("UPDATE play_session SET launch_check = ? WHERE id = ?", (result, session_id))


def record_progress(conn: sqlite3.Connection, session_id: int, position_s: int | None, duration_s: int | None) -> None:
    conn.execute(
        "UPDATE play_session SET last_position_s = ?, duration_s = ? WHERE id = ?",
        (position_s, duration_s, session_id),
    )


def close(
    conn: sqlite3.Connection, session_id: int, status: str, now: str, diary_entry_id: int | None = None
) -> None:
    conn.execute(
        "UPDATE play_session SET status = ?, ended_at = ?, diary_entry_id = ? WHERE id = ?",
        (status, now, diary_entry_id, session_id),
    )
    if status == "unfinished":
        _trim(conn)


def finish_for_watch(
    conn: sqlite3.Connection, film_id: int, now: str, *, entry_id: int | None, session_id: int | None
) -> None:
    """The film was logged as watched: its open and unfinished sessions finish, `session_id` linked to the entry."""
    if session_id is not None:
        close(conn, session_id, "finished", now, entry_id)
    conn.execute(
        "UPDATE play_session SET status = 'finished', ended_at = ? "
        "WHERE film_id = ? AND status IN ('playing', 'unfinished')",
        (now, film_id),
    )


def unlink_diary_entry(conn: sqlite3.Connection, entry_id: int) -> None:
    conn.execute("UPDATE play_session SET diary_entry_id = NULL WHERE diary_entry_id = ?", (entry_id,))


def _trim(conn: sqlite3.Connection) -> None:
    """Delete the unfinished sessions of films beyond Continue watching's limit."""
    conn.execute(
        "DELETE FROM play_session WHERE status = 'unfinished' AND film_id IN ("
        f"SELECT s.film_id FROM play_session s{_UNFINISHED} LIMIT -1 OFFSET ?)",
        (CONTINUE_WATCHING_LIMIT,),
    )
