"""SQLite queries. No business rules; callers own transactions (`with conn:`)."""

import sqlite3
from collections.abc import Iterable, Sequence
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


def films_missing_tmdb(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT id, title, year FROM film WHERE tmdb_id IS NULL ORDER BY id").fetchall()


def film_id_for_tmdb(conn: sqlite3.Connection, tmdb_id: int) -> int | None:
    row = conn.execute("SELECT id FROM film WHERE tmdb_id = ?", (tmdb_id,)).fetchone()
    return row["id"] if row else None


def set_film_tmdb_id(conn: sqlite3.Connection, film_id: int, tmdb_id: int) -> None:
    conn.execute("UPDATE film SET tmdb_id = ? WHERE id = ?", (tmdb_id, film_id))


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


def add_playlist_entry(conn: sqlite3.Connection, playlist_id: int, film_id: int, now: str) -> bool:
    """Append the film to the playlist; False, and nothing changes, when it is already there."""
    cur = conn.execute(
        """INSERT OR IGNORE INTO playlist_entry (playlist_id, film_id, position, added_at)
           SELECT ?, ?, COALESCE(MAX(position) + 1, 0), ? FROM playlist_entry WHERE playlist_id = ?""",
        (playlist_id, film_id, now, playlist_id),
    )
    return cur.rowcount == 1


def list_diary(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        """SELECT d.*, f.title, f.year, f.letterboxd_slug, f.poster_url
           FROM diary_entry d JOIN film f ON f.id = d.film_id
           ORDER BY d.watched_date DESC, d.id DESC"""
    ).fetchall()


def watched_films(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """One row per diary film: tmdb_id, title, year, latest non-null rating, liked if any entry is."""
    return conn.execute(
        """SELECT f.tmdb_id, f.title, f.year,
                  (SELECT d2.rating FROM diary_entry d2
                    WHERE d2.film_id = f.id AND d2.rating IS NOT NULL
                    ORDER BY d2.watched_date DESC, d2.id DESC LIMIT 1) AS rating,
                  MAX(d.liked) AS liked
           FROM diary_entry d JOIN film f ON f.id = d.film_id
           GROUP BY f.id"""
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


def links_by_tmdb(conn: sqlite3.Connection, tmdb_ids: Iterable[int]) -> dict[int, list[Link]]:
    ids = list(tmdb_ids)
    if not ids:
        return {}
    out: dict[int, list[Link]] = {}
    rows = conn.execute(
        f"""SELECT f.tmdb_id, l.* FROM content_link l JOIN film f ON f.id = l.film_id
            WHERE f.tmdb_id IN ({','.join('?' * len(ids))}) ORDER BY l.service_id, l.source""",
        ids,
    )
    for r in rows:
        out.setdefault(r["tmdb_id"], []).append(
            Link(r["service_id"], r["content_id"], r["media_type"], r["source"], r["verified_at"] is not None)
        )
    return out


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


def create_recommendation_batch(conn: sqlite3.Connection, now: str, model: str | None) -> int:
    cur = conn.execute(
        "INSERT INTO recommendation_batch (created_at, status, model) VALUES (?, 'running', ?)",
        (now, model),
    )
    return cur.lastrowid


def finish_recommendation_batch(
    conn: sqlite3.Connection, batch_id: int, status: str, error: str | None = None
) -> None:
    conn.execute(
        "UPDATE recommendation_batch SET status = ?, error = ? WHERE id = ?",
        (status, error, batch_id),
    )


def latest_recommendation_batch(
    conn: sqlite3.Connection, status: str | None = None
) -> sqlite3.Row | None:
    if status is None:
        return conn.execute(
            "SELECT * FROM recommendation_batch ORDER BY id DESC LIMIT 1"
        ).fetchone()
    return conn.execute(
        "SELECT * FROM recommendation_batch WHERE status = ? ORDER BY id DESC LIMIT 1",
        (status,),
    ).fetchone()


def add_recommendation_item(
    conn: sqlite3.Connection,
    batch_id: int,
    position: int,
    film_id: int | None,
    letterboxd_slug: str,
    title: str,
    year: int | None,
    poster_url: str | None,
    available: str | None,
    source: str,
    score: float,
    lbd_score: float | None,
    llm_confidence: float | None,
    reason: str,
) -> int:
    cur = conn.execute(
        """INSERT INTO recommendation_item
           (batch_id, position, film_id, letterboxd_slug, title, year, poster_url, available,
            source, score, lbd_score, llm_confidence, reason)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            batch_id, position, film_id, letterboxd_slug, title, year, poster_url, available,
            source, score, lbd_score, llm_confidence, reason,
        ),
    )
    return cur.lastrowid


def recommendation_items(conn: sqlite3.Connection, batch_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM recommendation_item WHERE batch_id = ? ORDER BY position, id",
        (batch_id,),
    ).fetchall()


def get_recommendation_item(conn: sqlite3.Connection, item_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM recommendation_item WHERE id = ?", (item_id,)).fetchone()


def set_recommendation_feedback(
    conn: sqlite3.Connection, item_id: int, status: str, now: str
) -> None:
    conn.execute(
        "UPDATE recommendation_item SET feedback = ?, feedback_at = ? WHERE id = ?",
        (status, now, item_id),
    )


def upsert_recommendation_exclusion(
    conn: sqlite3.Connection,
    slug: str,
    title: str,
    year: int | None,
    kind: str,
    now: str,
    expires_at: str | None = None,
) -> None:
    conn.execute(
        """INSERT INTO recommendation_exclusion (slug, title, year, kind, created_at, expires_at)
           VALUES (?, ?, ?, ?, ?, ?)
           ON CONFLICT(slug) DO UPDATE SET
             title = excluded.title, year = excluded.year, kind = excluded.kind,
             created_at = excluded.created_at, expires_at = excluded.expires_at""",
        (slug, title, year, kind, now, expires_at),
    )


def list_recommendation_exclusions(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM recommendation_exclusion").fetchall()


_UPSERT_SEEN_FILM = """INSERT INTO seen_film (slug, title, year, source, added_at) VALUES (?, ?, ?, ?, ?)
           ON CONFLICT(slug) DO UPDATE SET
             title = excluded.title, year = excluded.year, source = excluded.source, added_at = excluded.added_at"""


def add_seen_film(
    conn: sqlite3.Connection, slug: str, title: str, year: int | None, source: str, now: str
) -> None:
    conn.execute(_UPSERT_SEEN_FILM, (slug, title, year, source, now))


def add_seen_films(
    conn: sqlite3.Connection, films: Sequence[tuple[str, str, int | None]], source: str, now: str
) -> None:
    conn.executemany(_UPSERT_SEEN_FILM, [(slug, title, year, source, now) for slug, title, year in films])


def list_seen_films(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM seen_film").fetchall()


def diary_slugs(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute(
        "SELECT DISTINCT f.letterboxd_slug FROM diary_entry d JOIN film f ON f.id = d.film_id"
    ).fetchall()
    return [r["letterboxd_slug"] for r in rows]


def maybe_later_items(conn: sqlite3.Connection, now: str) -> list[sqlite3.Row]:
    return conn.execute(
        """SELECT i.*, b.created_at AS batch_created_at
           FROM recommendation_item i
           JOIN recommendation_batch b ON b.id = i.batch_id
           JOIN recommendation_exclusion e ON e.slug = i.letterboxd_slug
           WHERE i.feedback = 'not_seen' AND (e.expires_at IS NULL OR e.expires_at > ?)
           ORDER BY i.feedback_at DESC, i.id DESC""",
        (now,),
    ).fetchall()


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
