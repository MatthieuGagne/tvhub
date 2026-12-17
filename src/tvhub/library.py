"""SQLite queries. No business rules; callers own transactions (`with conn:`)."""

import sqlite3
from collections.abc import Sequence
from datetime import date

from .importer import ImportPlan
from .models import FilmInfo, Link, LogRequest, ServiceState, TouTvKind, TouTvTitle
from .resolver import ServiceRule

STUB_FETCHED_AT = "1970-01-01T00:00:00+00:00"

_TOUTV_COLUMNS = "kind, slug, key, title, info, tier"

_SESSION_SELECT = (
    "SELECT s.*, f.title, f.poster_url, f.letterboxd_slug FROM play_session s JOIN film f ON f.id = s.film_id"
)


def upsert_film(conn: sqlite3.Connection, info: FilmInfo, now: str) -> int:
    conn.execute(
        """INSERT INTO film (letterboxd_slug, title, year, poster_url, runtime, director, tmdb_id, fetched_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(letterboxd_slug) DO UPDATE SET
             title = excluded.title, year = excluded.year,
             runtime = excluded.runtime, director = excluded.director, tmdb_id = excluded.tmdb_id,
             fetched_at = excluded.fetched_at""",
        (info.slug, info.title, info.year, info.poster_url, info.runtime, info.director, info.tmdb_id, now),
    )
    return conn.execute("SELECT id FROM film WHERE letterboxd_slug = ?", (info.slug,)).fetchone()["id"]


def get_film(conn: sqlite3.Connection, film_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM film WHERE id = ?", (film_id,)).fetchone()


def get_film_by_slug(conn: sqlite3.Connection, slug: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM film WHERE letterboxd_slug = ?", (slug,)).fetchone()


def ensure_film(conn: sqlite3.Connection, slug: str, title: str, year: int | None) -> int:
    conn.execute(
        """INSERT INTO film (letterboxd_slug, title, year, fetched_at) VALUES (?, ?, ?, ?)
           ON CONFLICT(letterboxd_slug) DO NOTHING""",
        (slug, title, year, STUB_FETCHED_AT),
    )
    return conn.execute("SELECT id FROM film WHERE letterboxd_slug = ?", (slug,)).fetchone()["id"]


def import_status(conn: sqlite3.Connection) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM import_run WHERE id = 1").fetchone()


def write_import(conn: sqlite3.Connection, plan: ImportPlan, filename: str, now: str) -> None:
    film_ids = {stub.slug: ensure_film(conn, stub.slug, stub.title, stub.year) for stub in plan.films}
    for playlist in plan.playlists:
        cur = conn.execute(
            """INSERT INTO playlist (name, description, source, source_url, imported_at)
               VALUES (?, ?, 'letterboxd', ?, ?)""",
            (playlist.name, playlist.description, playlist.source_url, now),
        )
        for position, slug in enumerate(playlist.slugs):
            conn.execute(
                "INSERT INTO playlist_entry (playlist_id, film_id, position, added_at) VALUES (?, ?, ?, ?)",
                (cur.lastrowid, film_ids[slug], position, now),
            )
    for entry in plan.diary:
        conn.execute(
            """INSERT INTO diary_entry
               (film_id, watched_date, rating, liked, rewatch, review_text, tags, letterboxd_url,
                origin, post_state, synced_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'letterboxd', 'posted', ?)""",
            (
                film_ids[entry.slug], entry.watched_date, entry.rating, int(entry.liked),
                int(entry.rewatch), entry.review_text, entry.tags, entry.letterboxd_url, now,
            ),
        )
    conn.execute("INSERT INTO import_run (id, imported_at, filename) VALUES (1, ?, ?)", (now, filename))


def list_playlists(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        """SELECT p.*,
             (SELECT COUNT(*) FROM playlist_entry e WHERE e.playlist_id = p.id) AS film_count,
             (SELECT f.poster_url FROM playlist_entry e JOIN film f ON f.id = e.film_id
              WHERE e.playlist_id = p.id AND f.poster_url IS NOT NULL
              ORDER BY e.position LIMIT 1) AS poster_url
           FROM playlist p ORDER BY p.id"""
    ).fetchall()


def get_playlist(conn: sqlite3.Connection, playlist_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM playlist WHERE id = ?", (playlist_id,)).fetchone()


def playlist_entries(conn: sqlite3.Connection, playlist_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        """SELECT e.position, f.* FROM playlist_entry e JOIN film f ON f.id = e.film_id
           WHERE e.playlist_id = ? ORDER BY e.position, e.rowid""",
        (playlist_id,),
    ).fetchall()


def list_diary(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        """SELECT d.*, f.title, f.year, f.letterboxd_slug, f.poster_url
           FROM diary_entry d JOIN film f ON f.id = d.film_id
           ORDER BY d.watched_date DESC, d.id DESC"""
    ).fetchall()


def set_justwatch_match(
    conn: sqlite3.Connection, film_id: int, justwatch_id: str, poster_url: str | None
) -> None:
    conn.execute(
        "UPDATE film SET justwatch_id = ?, poster_url = ? WHERE id = ?",
        (justwatch_id, poster_url, film_id),
    )


def set_film_poster(conn: sqlite3.Connection, film_id: int, poster_url: str | None) -> None:
    conn.execute("UPDATE film SET poster_url = ? WHERE id = ?", (poster_url, film_id))


def sync_services(conn: sqlite3.Connection, rules: Sequence[ServiceRule], subscribed: Sequence[str]) -> None:
    known = {r.id for r in rules}
    unknown = [s for s in subscribed if s not in known]
    if unknown:
        raise ValueError(f"unknown service(s) in config: {', '.join(unknown)}; known: {', '.join(sorted(known))}")
    order = list(subscribed)
    for rule in rules:
        is_sub = rule.id in order
        conn.execute(
            """INSERT INTO service (id, name, roku_channel_id, subscribed, priority) VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET
                 name = excluded.name,
                 roku_channel_id = COALESCE(excluded.roku_channel_id, service.roku_channel_id),
                 subscribed = excluded.subscribed, priority = excluded.priority""",
            (rule.id, rule.name, rule.channel_id, int(is_sub), order.index(rule.id) if is_sub else 1000),
        )


def _service(row: sqlite3.Row) -> ServiceState:
    return ServiceState(
        id=row["id"], name=row["name"], channel_id=row["roku_channel_id"],
        subscribed=bool(row["subscribed"]), priority=row["priority"],
    )


def list_services(conn: sqlite3.Connection, subscribed_only: bool = False) -> list[ServiceState]:
    where = "WHERE subscribed = 1" if subscribed_only else ""
    return [_service(r) for r in conn.execute(f"SELECT * FROM service {where} ORDER BY priority, id")]


def get_service(conn: sqlite3.Connection, service_id: str) -> ServiceState | None:
    row = conn.execute("SELECT * FROM service WHERE id = ?", (service_id,)).fetchone()
    return _service(row) if row else None


def set_channel_id(conn: sqlite3.Connection, service_id: str, channel_id: str) -> None:
    conn.execute("UPDATE service SET roku_channel_id = ? WHERE id = ?", (channel_id, service_id))


def upsert_auto_link(
    conn: sqlite3.Connection, film_id: int, service_id: str, content_id: str, media_type: str
) -> None:
    conn.execute(
        """INSERT INTO content_link (film_id, service_id, content_id, media_type, source, verified_at)
           VALUES (?, ?, ?, ?, 'auto', NULL)
           ON CONFLICT(film_id, service_id, source) DO UPDATE SET
             verified_at = CASE WHEN content_link.content_id = excluded.content_id
                                THEN content_link.verified_at ELSE NULL END,
             content_id = excluded.content_id, media_type = excluded.media_type""",
        (film_id, service_id, content_id, media_type),
    )


def list_links(conn: sqlite3.Connection, film_id: int) -> list[Link]:
    return [
        Link(r["service_id"], r["content_id"], r["media_type"], r["source"], r["verified_at"] is not None)
        for r in conn.execute(
            "SELECT * FROM content_link WHERE film_id = ? ORDER BY service_id, source", (film_id,)
        )
    ]


def mark_verified(conn: sqlite3.Connection, film_id: int, service_id: str, source: str, now: str) -> None:
    conn.execute(
        "UPDATE content_link SET verified_at = ? WHERE film_id = ? AND service_id = ? AND source = ?",
        (now, film_id, service_id, source),
    )


def create_session(conn: sqlite3.Connection, film_id: int, service_id: str, plan_kind: str, now: str) -> int:
    cur = conn.execute(
        """INSERT INTO play_session (film_id, service_id, plan, status, started_at, launch_check)
           VALUES (?, ?, ?, 'playing', ?, 'pending')""",
        (film_id, service_id, plan_kind, now),
    )
    return cur.lastrowid


def get_session(conn: sqlite3.Connection, session_id: int) -> sqlite3.Row | None:
    return conn.execute(f"{_SESSION_SELECT} WHERE s.id = ?", (session_id,)).fetchone()


def latest_open_session(conn: sqlite3.Connection) -> sqlite3.Row | None:
    return conn.execute(
        f"{_SESSION_SELECT} WHERE s.status = 'playing' ORDER BY s.started_at DESC, s.id DESC LIMIT 1"
    ).fetchone()


def set_launch_check(conn: sqlite3.Connection, session_id: int, result: str) -> None:
    conn.execute("UPDATE play_session SET launch_check = ? WHERE id = ?", (result, session_id))


def update_session_progress(
    conn: sqlite3.Connection, session_id: int, position_s: int | None, duration_s: int | None
) -> None:
    conn.execute(
        "UPDATE play_session SET last_position_s = ?, duration_s = ? WHERE id = ?",
        (position_s, duration_s, session_id),
    )


def close_session(
    conn: sqlite3.Connection, session_id: int, status: str, now: str, diary_entry_id: int | None = None
) -> None:
    conn.execute(
        "UPDATE play_session SET status = ?, ended_at = ?, diary_entry_id = ? WHERE id = ?",
        (status, now, diary_entry_id, session_id),
    )


def add_diary_entry(
    conn: sqlite3.Connection, film_id: int, req: LogRequest, origin: str, post_state: str
) -> int:
    cur = conn.execute(
        """INSERT INTO diary_entry (film_id, watched_date, rating, liked, rewatch, review_text, tags, origin, post_state)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            film_id, req.watched_date.isoformat(), req.rating, int(req.liked), int(req.rewatch),
            req.review, ",".join(req.tags) or None, origin, post_state,
        ),
    )
    return cur.lastrowid


def set_diary_post_state(conn: sqlite3.Connection, entry_id: int, state: str, now: str) -> None:
    conn.execute("UPDATE diary_entry SET post_state = ?, synced_at = ? WHERE id = ?", (state, now, entry_id))


def list_toutv_titles(conn: sqlite3.Connection, kind: TouTvKind) -> list[sqlite3.Row]:
    return conn.execute(
        f"SELECT {_TOUTV_COLUMNS} FROM toutv_title WHERE kind = ? ORDER BY rowid", (kind,)
    ).fetchall()


def get_toutv_title(conn: sqlite3.Connection, kind: TouTvKind, slug: str) -> sqlite3.Row | None:
    return conn.execute(
        f"SELECT {_TOUTV_COLUMNS} FROM toutv_title WHERE kind = ? AND slug = ?", (kind, slug)
    ).fetchone()


def replace_toutv_titles(conn: sqlite3.Connection, titles: Sequence[TouTvTitle], now: str) -> None:
    conn.execute("DELETE FROM toutv_title")
    conn.executemany(
        "INSERT INTO toutv_title (kind, slug, key, title, info, tier, fetched_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        [(t.kind, t.slug, t.key, t.title, t.info, t.tier, now) for t in titles],
    )


def pending_diary_entries(conn: sqlite3.Connection) -> list[tuple[int, str, LogRequest]]:
    rows = conn.execute(
        """SELECT d.*, f.letterboxd_slug FROM diary_entry d JOIN film f ON f.id = d.film_id
           WHERE d.post_state = 'pending' ORDER BY d.id"""
    )
    return [
        (
            r["id"],
            r["letterboxd_slug"],
            LogRequest(
                watched_date=date.fromisoformat(r["watched_date"]),
                rating=r["rating"],
                review=r["review_text"],
                liked=bool(r["liked"]),
                rewatch=bool(r["rewatch"]),
                tags=tuple(r["tags"].split(",")) if r["tags"] else (),
            ),
        )
        for r in rows
    ]
