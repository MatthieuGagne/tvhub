"""SQLite queries. No business rules; callers own transactions (`with conn:`)."""

import json
import logging
import sqlite3
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Literal, NamedTuple

from .models import Link, LogRequest, ServiceState, TouTvKind, TouTvTitle
from .reco.labels import is_hit
from .resolver import ServiceRule
from .text import plain

log = logging.getLogger(__name__)

STUB_FETCHED_AT = "1970-01-01T00:00:00+00:00"


def fresh_after(now: str, days: int | timedelta) -> str:
    delta = days if isinstance(days, timedelta) else timedelta(days=days)
    return (datetime.fromisoformat(now) - delta).isoformat(timespec="seconds")


WATCHLIST = "Watchlist"

_TOUTV_COLUMNS = "kind, slug, key, title, info, tier, image_url, tmdb_id, year, poster_url"

_SESSION_SELECT = (
    "SELECT s.*, f.title, f.year, f.runtime, f.poster_url, NULLIF(f.backdrop_url, '') AS backdrop_url,"
    " f.letterboxd_slug FROM play_session s JOIN film f ON f.id = s.film_id"
)


def get_film(conn: sqlite3.Connection, film_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM film WHERE id = ?", (film_id,)).fetchone()


def get_film_by_tmdb(conn: sqlite3.Connection, tmdb_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM film WHERE tmdb_id = ?", (tmdb_id,)).fetchone()


_REF_COLUMNS = ("tmdb_id", "letterboxd_slug", "justwatch_id")


def _fill_refs(conn: sqlite3.Connection, film_id: int, refs: dict[str, object]) -> None:
    for column, value in refs.items():
        if value is None:
            continue
        owner = conn.execute(
            f"SELECT id FROM film WHERE {column} = ? AND id != ?", (value, film_id)
        ).fetchone()
        if owner is not None:
            log.warning(
                "film %d: keeping existing %s; %r is already on film %d",
                film_id, column, value, owner["id"],
            )
            continue
        conn.execute(
            f"""UPDATE film SET {column} = ? WHERE id = ? AND {column} IS NULL
                AND NOT EXISTS (SELECT 1 FROM film WHERE {column} = ?)""",
            (value, film_id, value),
        )


def find_or_create_film(
    conn: sqlite3.Connection, *, title: str, year: int | None, tmdb_id: int | None = None,
    letterboxd_slug: str | None = None, justwatch_id: str | None = None, poster_url: str | None = None,
) -> int:
    """The only way film rows are created: reuse a row that shares any external id."""
    refs = {"tmdb_id": tmdb_id, "letterboxd_slug": letterboxd_slug, "justwatch_id": justwatch_id}
    for column in _REF_COLUMNS:
        if refs[column] is None:
            continue
        row = conn.execute(f"SELECT id FROM film WHERE {column} = ?", (refs[column],)).fetchone()
        if row is not None:
            _fill_refs(conn, row["id"], refs)
            return row["id"]
    try:
        cur = conn.execute(
            """INSERT INTO film (title, year, poster_url, tmdb_id, letterboxd_slug, justwatch_id, fetched_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (title, year, poster_url, tmdb_id, letterboxd_slug, justwatch_id, STUB_FETCHED_AT),
        )
    except sqlite3.IntegrityError:
        for column in _REF_COLUMNS:
            if refs[column] is None:
                continue
            row = conn.execute(f"SELECT id FROM film WHERE {column} = ?", (refs[column],)).fetchone()
            if row is not None:
                _fill_refs(conn, row["id"], refs)
                return row["id"]
        raise
    return cur.lastrowid


def update_film_details(conn: sqlite3.Connection, film_id: int, details: "TmdbDetails", now: str) -> None:
    conn.execute(
        "UPDATE film SET title = ?, year = ?, runtime = ?, director = ?, poster_url = ?, backdrop_url = ?,"
        " fetched_at = ? WHERE id = ?",
        (details.title, details.year, details.runtime, details.director, details.poster_url,
         details.backdrop_url or "", now, film_id),
    )


@dataclass(frozen=True)
class FilmMeta:
    tmdb_id: int
    directors: tuple[tuple[int, str], ...]
    cast: tuple[tuple[int, str], ...]
    keywords: tuple[tuple[int, str], ...]
    genres: tuple[str, ...]
    release_date: str | None
    vote_average: float
    vote_count: int
    overview: str | None = None

    @classmethod
    def from_details(cls, d: "TmdbDetails") -> "FilmMeta":
        return cls(
            d.tmdb_id, d.directors, d.cast, d.keywords, d.genres, d.release_date, d.vote_average, d.vote_count,
            d.overview,
        )


_TMDB_META_CHUNK_ROWS = 100

_UPSERT_TMDB_META = """INSERT INTO tmdb_meta (tmdb_id, directors, cast_members, keywords, genres, release_date,
                         vote_average, vote_count, fetched_at, overview) VALUES {rows}
    ON CONFLICT(tmdb_id) DO UPDATE SET directors=excluded.directors, cast_members=excluded.cast_members,
      keywords=excluded.keywords, genres=excluded.genres, release_date=excluded.release_date,
      vote_average=excluded.vote_average, vote_count=excluded.vote_count, fetched_at=excluded.fetched_at,
      overview=excluded.overview"""


def put_tmdb_meta(conn: sqlite3.Connection, metas: Sequence[FilmMeta], now: str) -> None:
    """Upsert cached metadata in chunked multi-row statements (one round trip per chunk on Turso)."""
    rows = [
        (
            m.tmdb_id,
            json.dumps(m.directors),
            json.dumps(m.cast),
            json.dumps(m.keywords),
            json.dumps(m.genres),
            m.release_date,
            m.vote_average,
            m.vote_count,
            now,
            m.overview,
        )
        for m in metas
    ]
    for start in range(0, len(rows), _TMDB_META_CHUNK_ROWS):
        chunk = rows[start : start + _TMDB_META_CHUNK_ROWS]
        placeholders = ", ".join(["(" + ", ".join(["?"] * 10) + ")"] * len(chunk))
        conn.execute(
            _UPSERT_TMDB_META.format(rows=placeholders),
            [value for row in chunk for value in row],
        )


def _json_pairs(value: str) -> tuple[tuple[int, str], ...]:
    return tuple((int(i), str(n)) for i, n in json.loads(value))


def get_tmdb_meta(
    conn: sqlite3.Connection, ids: Iterable[int], fresh_after: str | None = None
) -> dict[int, FilmMeta]:
    ids = list(ids)
    out: dict[int, FilmMeta] = {}
    for start in range(0, len(ids), 500):
        chunk = ids[start:start + 500]
        placeholders = ",".join("?" * len(chunk))
        if fresh_after is None:
            sql, params = f"SELECT * FROM tmdb_meta WHERE tmdb_id IN ({placeholders})", chunk
        else:
            sql = f"SELECT * FROM tmdb_meta WHERE fetched_at > ? AND tmdb_id IN ({placeholders})"
            params = [fresh_after, *chunk]
        rows = conn.execute(sql, params).fetchall()
        for r in rows:
            out[r["tmdb_id"]] = FilmMeta(
                r["tmdb_id"],
                _json_pairs(r["directors"]),
                _json_pairs(r["cast_members"]),
                _json_pairs(r["keywords"]),
                tuple(json.loads(r["genres"])),
                r["release_date"],
                r["vote_average"],
                r["vote_count"],
                r["overview"],
            )
    return out


def latest_diary_entry(conn: sqlite3.Connection, film_id: int) -> sqlite3.Row | None:
    return conn.execute(
        """SELECT id, watched_date, rating, liked, review_text FROM diary_entry
           WHERE film_id = ? AND lb_sync_state != 'deleted'
           ORDER BY watched_date DESC, id DESC LIMIT 1""",
        (film_id,),
    ).fetchone()


def film_playlist_names(conn: sqlite3.Connection, film_id: int) -> list[str]:
    return [
        r["name"]
        for r in conn.execute(
            """SELECT p.name FROM playlist_entry e JOIN playlist p ON p.id = e.playlist_id
               WHERE e.film_id = ? ORDER BY p.id""",
            (film_id,),
        )
    ]


def films_with_tmdb(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT id, title, tmdb_id, poster_url FROM film WHERE tmdb_id IS NOT NULL ORDER BY id"
    ).fetchall()


def posters_by_tmdb(conn: sqlite3.Connection, tmdb_ids: Iterable[int]) -> dict[int, str]:
    ids = list(tmdb_ids)
    if not ids:
        return {}
    rows = conn.execute(
        f"SELECT tmdb_id, poster_url FROM film WHERE poster_url IS NOT NULL AND tmdb_id IN ({','.join('?' * len(ids))})",
        ids,
    ).fetchall()
    return {r["tmdb_id"]: r["poster_url"] for r in rows}


def films_missing_tmdb(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT id, title, year FROM film WHERE tmdb_id IS NULL ORDER BY id").fetchall()


def film_id_for_tmdb(conn: sqlite3.Connection, tmdb_id: int) -> int | None:
    row = conn.execute("SELECT id FROM film WHERE tmdb_id = ?", (tmdb_id,)).fetchone()
    return row["id"] if row else None


def films_by_tmdb(conn: sqlite3.Connection, tmdb_ids: Iterable[int]) -> dict[int, sqlite3.Row]:
    ids = list(tmdb_ids)
    if not ids:
        return {}
    rows = conn.execute(
        f"SELECT * FROM film WHERE tmdb_id IN ({','.join('?' * len(ids))})", ids
    ).fetchall()
    return {r["tmdb_id"]: r for r in rows}


def set_film_tmdb_id(conn: sqlite3.Connection, film_id: int, tmdb_id: int) -> None:
    conn.execute("UPDATE film SET tmdb_id = ? WHERE id = ?", (tmdb_id, film_id))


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


PlaylistSort = Literal["position", "title", "year", "added"]
_PLAYLIST_ORDER: dict[PlaylistSort, str] = {
    "position": "e.position, e.rowid",
    "title": "f.title COLLATE NOCASE, f.year",
    "year": "f.year IS NULL, f.year DESC, f.title COLLATE NOCASE",
    "added": "e.added_at DESC, e.position",
}


def playlist_entries(
    conn: sqlite3.Connection,
    playlist_id: int,
    offset: int = 0,
    limit: int | None = None,
    sort: PlaylistSort = "position",
) -> list[sqlite3.Row]:
    sql = (
        "SELECT e.position, e.note, f.* FROM playlist_entry e JOIN film f ON f.id = e.film_id"
        f" WHERE e.playlist_id = ? ORDER BY {_PLAYLIST_ORDER[sort]}"
    )
    args: list[object] = [playlist_id]
    if limit is not None:
        sql += " LIMIT ? OFFSET ?"
        args += [limit, offset]
    return conn.execute(sql, args).fetchall()


def count_playlist_entries(conn: sqlite3.Connection, playlist_id: int) -> int:
    return conn.execute("SELECT COUNT(*) FROM playlist_entry WHERE playlist_id = ?", (playlist_id,)).fetchone()[0]


def local_playlist_id(conn: sqlite3.Connection, name: str) -> int:
    """The id of the local playlist called `name`, creating it on first use."""
    row = conn.execute(
        "SELECT id FROM playlist WHERE source = 'local' AND name = ?", (name,)
    ).fetchone()
    if row is not None:
        return row["id"]
    cur = conn.execute("INSERT INTO playlist (name, source) VALUES (?, 'local')", (name,))
    return cur.lastrowid


def add_playlist_entry(
    conn: sqlite3.Connection, playlist_id: int, film_id: int, now: str, note: str | None = None
) -> bool:
    """Append the film to the playlist; False, and nothing changes, when it is already there."""
    cur = conn.execute(
        """INSERT OR IGNORE INTO playlist_entry (playlist_id, film_id, position, added_at, note)
           SELECT ?, ?, COALESCE(MAX(position) + 1, 0), ?, ? FROM playlist_entry WHERE playlist_id = ?""",
        (playlist_id, film_id, now, note, playlist_id),
    )
    return cur.rowcount == 1


def set_playlist_entry_note(conn: sqlite3.Connection, playlist_id: int, film_id: int, note: str | None) -> bool:
    cur = conn.execute(
        "UPDATE playlist_entry SET note = ? WHERE playlist_id = ? AND film_id = ?", (note, playlist_id, film_id)
    )
    return cur.rowcount == 1


def remove_playlist_entry(conn: sqlite3.Connection, playlist_id: int, film_id: int) -> bool:
    """Remove the film and close the gap in positions; False when it was not in the playlist."""
    row = conn.execute(
        "SELECT position FROM playlist_entry WHERE playlist_id = ? AND film_id = ?",
        (playlist_id, film_id),
    ).fetchone()
    if row is None:
        return False
    conn.execute("DELETE FROM playlist_entry WHERE playlist_id = ? AND film_id = ?", (playlist_id, film_id))
    conn.execute(
        "UPDATE playlist_entry SET position = position - 1 WHERE playlist_id = ? AND position > ?",
        (playlist_id, row["position"]),
    )
    return True


def remove_watched_from_playlists(conn: sqlite3.Connection, film_id: int) -> int:
    """Take a watched film out of every playlist it is on."""
    ids = [r["id"] for r in conn.execute(
        "SELECT playlist_id AS id FROM playlist_entry WHERE film_id = ?", (film_id,))]
    return sum(remove_playlist_entry(conn, pid, film_id) for pid in ids)


def create_playlist(
    conn: sqlite3.Connection, name: str, description: str | None, remove_when_watched: bool = False
) -> int:
    """Create a local playlist; returns its id."""
    cur = conn.execute(
        "INSERT INTO playlist (name, description, source, remove_when_watched) VALUES (?, ?, 'local', ?)",
        (name, description, int(remove_when_watched)),
    )
    return cur.lastrowid


def rename_playlist(conn: sqlite3.Connection, playlist_id: int, name: str) -> bool:
    cur = conn.execute("UPDATE playlist SET name = ? WHERE id = ?", (name, playlist_id))
    return cur.rowcount == 1


def delete_playlist(conn: sqlite3.Connection, playlist_id: int) -> bool:
    """Delete the playlist and its entries; True when the playlist existed."""
    conn.execute("DELETE FROM playlist_entry WHERE playlist_id = ?", (playlist_id,))
    cur = conn.execute("DELETE FROM playlist WHERE id = ?", (playlist_id,))
    return cur.rowcount == 1


def move_playlist_entry(conn: sqlite3.Connection, playlist_id: int, film_id: int, new_position: int) -> bool:
    """Move `film_id` to `new_position`, renumbering the others; False when it is absent."""
    row = conn.execute(
        "SELECT position FROM playlist_entry WHERE playlist_id = ? AND film_id = ?",
        (playlist_id, film_id),
    ).fetchone()
    if row is None:
        return False
    old = row["position"]
    count = conn.execute(
        "SELECT COUNT(*) FROM playlist_entry WHERE playlist_id = ?", (playlist_id,)
    ).fetchone()[0]
    new_position = max(0, min(new_position, count - 1))
    if new_position == old:
        return True
    if new_position < old:
        conn.execute(
            "UPDATE playlist_entry SET position = position + 1 "
            "WHERE playlist_id = ? AND position >= ? AND position < ?",
            (playlist_id, new_position, old),
        )
    else:
        conn.execute(
            "UPDATE playlist_entry SET position = position - 1 "
            "WHERE playlist_id = ? AND position > ? AND position <= ?",
            (playlist_id, old, new_position),
        )
    conn.execute(
        "UPDATE playlist_entry SET position = ? WHERE playlist_id = ? AND film_id = ?",
        (new_position, playlist_id, film_id),
    )
    return True


def list_diary(conn: sqlite3.Connection, offset: int = 0, limit: int | None = None) -> list[sqlite3.Row]:
    sql = (
        "SELECT d.*, f.title, f.year, f.letterboxd_slug, f.poster_url"
        " FROM diary_entry d JOIN film f ON f.id = d.film_id"
        " WHERE d.lb_sync_state != 'deleted'"
        " ORDER BY d.watched_date DESC, d.id DESC"
    )
    args: list[object] = []
    if limit is not None:
        sql += " LIMIT ? OFFSET ?"
        args += [limit, offset]
    return conn.execute(sql, args).fetchall()


def get_diary_entry(conn: sqlite3.Connection, entry_id: int) -> sqlite3.Row | None:
    return conn.execute(
        """SELECT d.*, f.title, f.year, f.letterboxd_slug FROM diary_entry d JOIN film f ON f.id = d.film_id
           WHERE d.id = ? AND d.lb_sync_state != 'deleted'""",
        (entry_id,),
    ).fetchone()


def count_diary(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COUNT(*) FROM diary_entry WHERE lb_sync_state != 'deleted'").fetchone()[0]


def rated_history(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Diary films with a tmdb_id: latest non-null rating, liked, abandoned."""
    return [r for r in watched_films(conn) if r["tmdb_id"] is not None]


def watched_films(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """One row per diary film: tmdb_id, title, year, latest non-null rating, liked if any entry is."""
    return conn.execute(
        """SELECT f.tmdb_id, f.title, f.year,
                  (SELECT d2.rating FROM diary_entry d2
                    WHERE d2.film_id = f.id AND d2.rating IS NOT NULL
                      AND d2.lb_sync_state != 'deleted'
                    ORDER BY d2.watched_date DESC, d2.id DESC LIMIT 1) AS rating,
                  MAX(d.liked) AS liked,
                  MAX(CASE WHEN ',' || COALESCE(d.tags, '') || ',' LIKE '%,abandoned,%' THEN 1 ELSE 0 END)
                    AS abandoned
           FROM diary_entry d JOIN film f ON f.id = d.film_id
           WHERE d.lb_sync_state != 'deleted'
           GROUP BY f.id"""
    ).fetchall()


def seed_films(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """All 5★ diary films, liked first then most recently watched."""
    return conn.execute(
        """SELECT f.id AS film_id, f.tmdb_id, f.title, f.year, MAX(d.rating) AS rating, MAX(d.liked) AS liked,
                  MAX(d.watched_date) AS last_watched
           FROM diary_entry d JOIN film f ON f.id = d.film_id
           WHERE d.lb_sync_state != 'deleted' AND f.tmdb_id IS NOT NULL
           GROUP BY f.id HAVING MAX(d.rating) >= 5
           ORDER BY MAX(d.liked) DESC, last_watched DESC"""
    ).fetchall()


def positive_tmdb_ids(conn: sqlite3.Connection) -> list[int]:
    """Diary films the labels call positive: the seeds neighbour retrieval rotates over."""
    return [
        r["tmdb_id"]
        for r in rated_history(conn)
        if not r["abandoned"] and (r["liked"] or is_hit(r["rating"]))
    ]


_SEEN_FILM_IDS = (
    "SELECT film_id FROM diary_entry WHERE lb_sync_state != 'deleted' UNION SELECT film_id FROM seen_film"
)


def excluded_film_ids(
    conn: sqlite3.Connection,
    *,
    include_want: bool = False,
    include_session_answers: bool = False,
    include_recommendation_exclusions_after: str | None = None,
) -> tuple[set[int], set[str]]:
    """tmdb_ids and normalized titles to exclude from discovery.

    The diary (non-deleted) and seen_film sources are always included. Each flag adds one
    feature-specific source:
    - include_want: the watchlist playlist
    - include_session_answers: seen-session answers
    - include_recommendation_exclusions_after: the recommender's TTL exclusions, cutoff `now`
    """
    sources = [_SEEN_FILM_IDS]
    params: list[object] = []
    if include_want:
        sources.append(
            "SELECT e.film_id FROM playlist_entry e JOIN playlist p ON p.id = e.playlist_id "
            "WHERE p.source = 'local' AND p.name = ?"
        )
        params.append(WATCHLIST)
    if include_session_answers:
        sources.append("SELECT film_id FROM seen_session_answer")
    if include_recommendation_exclusions_after is not None:
        sources.append(
            "SELECT film_id FROM recommendation_exclusion "
            "WHERE kind IN ('seen', 'dismissed') OR expires_at IS NULL OR expires_at > ?"
        )
        params.append(include_recommendation_exclusions_after)
    sql = "SELECT f.tmdb_id, f.title FROM film f WHERE f.id IN (" + " UNION ".join(sources) + ")"
    rows = conn.execute(sql, params).fetchall()
    return ({r["tmdb_id"] for r in rows if r["tmdb_id"] is not None}, {plain(r["title"]) for r in rows})


def is_seen_film(conn: sqlite3.Connection, film_id: int) -> bool:
    row = conn.execute(
        f"SELECT 1 FROM ({_SEEN_FILM_IDS}) WHERE film_id = ? LIMIT 1", (film_id,)
    ).fetchone()
    return row is not None


def set_justwatch_match(conn: sqlite3.Connection, film_id: int, justwatch_id: str) -> None:
    owner = conn.execute(
        "SELECT id FROM film WHERE justwatch_id = ? AND id != ?", (justwatch_id, film_id)
    ).fetchone()
    if owner is not None:
        log.warning(
            "film %d: keeping existing justwatch_id; %r is already on film %d",
            film_id, justwatch_id, owner["id"],
        )
    conn.execute(
        """UPDATE film SET justwatch_id = CASE WHEN EXISTS(
             SELECT 1 FROM film WHERE justwatch_id = ? AND id != ?) THEN justwatch_id ELSE ? END
           WHERE id = ?""",
        (justwatch_id, film_id, justwatch_id, film_id),
    )


def set_film_poster(conn: sqlite3.Connection, film_id: int, poster_url: str | None) -> None:
    conn.execute("UPDATE film SET poster_url = ? WHERE id = ?", (poster_url, film_id))


def set_film_backdrop(conn: sqlite3.Connection, film_id: int, backdrop_url: str | None) -> None:
    conn.execute("UPDATE film SET backdrop_url = ? WHERE id = ?", (backdrop_url, film_id))


def set_film_youtube_rental(conn: sqlite3.Connection, film_id: int, video_id: str | None, checked_at: str) -> None:
    """A miss is stored as '' so the next check waits for the TTL."""
    conn.execute(
        "UPDATE film SET youtube_video_id = ?, youtube_checked_at = ? WHERE id = ?",
        (video_id or "", checked_at, film_id),
    )


def sync_services(conn: sqlite3.Connection, rules: Sequence[ServiceRule], seed: Sequence[str]) -> None:
    known = {r.id for r in rules}
    unknown = [s for s in seed if s not in known]
    if unknown:
        raise ValueError(f"unknown service(s) in seed: {', '.join(unknown)}; known: {', '.join(sorted(known))}")
    empty = conn.execute("SELECT 1 FROM service LIMIT 1").fetchone() is None
    for rule in rules:
        conn.execute(
            """INSERT INTO service (id, name, roku_channel_id, subscribed, priority) VALUES (?, ?, ?, 0, 1000)
               ON CONFLICT(id) DO UPDATE SET
                 name = excluded.name,
                 roku_channel_id = COALESCE(excluded.roku_channel_id, service.roku_channel_id)""",
            (rule.id, rule.name, rule.channel_id),
        )
    if empty:
        set_subscribed(conn, seed)


def subscribed_ids(conn: sqlite3.Connection) -> list[str]:
    return [r["id"] for r in conn.execute(
        "SELECT id FROM service WHERE subscribed = 1 ORDER BY priority, id"
    )]


def set_subscribed(conn: sqlite3.Connection, ids: Sequence[str]) -> None:
    conn.execute("UPDATE service SET subscribed = 0, priority = 1000")
    for i, service_id in enumerate(ids):
        conn.execute("UPDATE service SET subscribed = 1, priority = ? WHERE id = ?", (i, service_id))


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


def list_devices(conn: sqlite3.Connection) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT mac, name, location, model, updated_at FROM device ORDER BY mac"
    )]


def upsert_device(
    conn: sqlite3.Connection,
    mac: str,
    *,
    name: str | None = None,
    location: str | None = None,
    model: str | None = None,
    now: str,
) -> None:
    conn.execute(
        """INSERT INTO device (mac, name, location, model, updated_at) VALUES (?, ?, ?, ?, ?)
           ON CONFLICT(mac) DO UPDATE SET
             name = COALESCE(excluded.name, device.name),
             location = COALESCE(excluded.location, device.location),
             model = COALESCE(excluded.model, device.model),
             updated_at = excluded.updated_at""",
        (mac, name, location, model, now),
    )


def delete_device(conn: sqlite3.Connection, mac: str) -> None:
    conn.execute("DELETE FROM device WHERE mac = ?", (mac,))


def upsert_auto_link(
    conn: sqlite3.Connection, film_id: int, service_id: str, content_id: str, media_type: str
) -> None:
    conn.execute(
        """INSERT INTO content_link (film_id, service_id, content_id, media_type, source)
           VALUES (?, ?, ?, ?, 'auto')
           ON CONFLICT(film_id, service_id, source) DO UPDATE SET
             content_id = excluded.content_id, media_type = excluded.media_type""",
        (film_id, service_id, content_id, media_type),
    )


def list_links(conn: sqlite3.Connection, film_id: int) -> list[Link]:
    return [
        Link(r["service_id"], r["content_id"], r["media_type"], r["source"])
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
            Link(r["service_id"], r["content_id"], r["media_type"], r["source"])
        )
    return out



def create_session(
    conn: sqlite3.Connection,
    film_id: int,
    service_id: str | None,
    plan_kind: str,
    now: str,
    manual: bool = False,
    channel_id: str | None = None,
) -> int:
    cur = conn.execute(
        """INSERT INTO play_session (film_id, service_id, plan, status, started_at, launch_check, manual, channel_id)
           VALUES (?, ?, ?, 'playing', ?, 'pending', ?, ?)""",
        (film_id, service_id, plan_kind, now, int(manual), channel_id),
    )
    return cur.lastrowid


def get_session(conn: sqlite3.Connection, session_id: int) -> sqlite3.Row | None:
    return conn.execute(f"{_SESSION_SELECT} WHERE s.id = ?", (session_id,)).fetchone()


def latest_open_session(conn: sqlite3.Connection) -> sqlite3.Row | None:
    return conn.execute(
        f"{_SESSION_SELECT} WHERE s.status = 'playing' ORDER BY s.started_at DESC, s.id DESC LIMIT 1"
    ).fetchone()


def unfinished_sessions(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """One row per film whose latest session is unfinished, most recent first."""
    return conn.execute(
        f"{_SESSION_SELECT} WHERE s.status = 'unfinished' AND s.id = ("
        "SELECT s2.id FROM play_session s2 WHERE s2.film_id = s.film_id "
        "ORDER BY s2.started_at DESC, s2.id DESC LIMIT 1) "
        "ORDER BY s.started_at DESC, s.id DESC"
    ).fetchall()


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


def close_open_sessions(conn: sqlite3.Connection, status: str, now: str) -> None:
    conn.execute("UPDATE play_session SET status = ?, ended_at = ? WHERE status = 'playing'", (status, now))


def close_unfinished_sessions(
    conn: sqlite3.Connection, film_id: int, now: str, except_id: int | None = None
) -> int:
    """Close every unfinished session of the film except `except_id`; they are finished now."""
    cur = conn.execute(
        "UPDATE play_session SET status = 'finished', ended_at = ? "
        "WHERE film_id = ? AND status = 'unfinished' AND id IS NOT ?",
        (now, film_id, except_id),
    )
    return cur.rowcount


def finish_film_sessions(conn: sqlite3.Connection, film_id: int, now: str) -> int:
    """Finish the film's open and unfinished sessions: it was just logged as watched."""
    cur = conn.execute(
        "UPDATE play_session SET status = 'finished', ended_at = ? "
        "WHERE film_id = ? AND status IN ('playing', 'unfinished')",
        (now, film_id),
    )
    return cur.rowcount


def delete_unfinished_sessions(conn: sqlite3.Connection, film_ids: Sequence[int]) -> int:
    """Delete every unfinished session of the given films; returns how many were removed."""
    if not film_ids:
        return 0
    placeholders = ",".join("?" * len(film_ids))
    cur = conn.execute(
        f"DELETE FROM play_session WHERE status = 'unfinished' AND film_id IN ({placeholders})",
        tuple(film_ids),
    )
    return cur.rowcount


def add_diary_entry(conn: sqlite3.Connection, film_id: int, req: LogRequest, origin: str) -> int:
    """Log a watch. A rewatch of a film already in the diary overwrites its latest entry instead of adding
    a second one, so Letterboxd gets an edit rather than a duplicate log (#138); `origin` applies to new rows only."""
    previous = latest_diary_entry(conn, film_id) if req.rewatch else None
    if previous is not None:
        entry_id = previous["id"]
        update_diary_entry(conn, entry_id, req)
    else:
        cur = conn.execute(
            """INSERT INTO diary_entry (film_id, watched_date, rating, liked, rewatch, review_text, tags, origin)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                film_id, req.watched_date.isoformat(), req.rating, int(req.liked), int(req.rewatch),
                req.review, ",".join(req.tags) or None, origin,
            ),
        )
        entry_id = cur.lastrowid
    if "abandoned" not in req.tags:
        remove_watched_from_playlists(conn, film_id)
    return entry_id


def insert_diary_entry(conn: sqlite3.Connection, film_id: int, req: LogRequest, origin: str) -> int:
    """Insert a new diary entry row; the caller applies the rewatch and playlist rules."""
    cur = conn.execute(
        """INSERT INTO diary_entry (film_id, watched_date, rating, liked, rewatch, review_text, tags, origin)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            film_id, req.watched_date.isoformat(), req.rating, int(req.liked), int(req.rewatch),
            req.review, ",".join(req.tags) or None, origin,
        ),
    )
    return cur.lastrowid


def log_result(conn: sqlite3.Connection, entry_id: int) -> dict:
    """What a log endpoint returns: the entry and its sync state ('pending', or 'dirty' for an overwritten one)."""
    state = conn.execute("SELECT lb_sync_state FROM diary_entry WHERE id = ?", (entry_id,)).fetchone()[0]
    return {"diary_entry_id": entry_id, "lb_sync_state": state}


def mark_synced(conn: sqlite3.Connection, entry_id: int, now: str, lb_entry_id: str | None = None) -> None:
    conn.execute(
        """UPDATE diary_entry SET lb_sync_state = CASE lb_sync_state WHEN 'syncing' THEN 'synced'
             WHEN 'pending' THEN 'synced' WHEN 'failed' THEN 'synced' ELSE lb_sync_state END,
             lb_synced_at = ?, lb_entry_id = COALESCE(?, lb_entry_id), lb_error = NULL, lb_claimed_at = NULL
           WHERE id = ?""",
        (now, lb_entry_id, entry_id),
    )


_SYNC_ROW_SELECT = "SELECT d.*, f.letterboxd_slug, f.tmdb_id, f.title FROM diary_entry d JOIN film f ON f.id = d.film_id"


def sync_queue(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        f"{_SYNC_ROW_SELECT} WHERE d.lb_sync_state IN ('pending', 'failed') ORDER BY d.id"
    ).fetchall()


def change_queue(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Edited ('dirty') and deleted entries waiting to be applied to Letterboxd."""
    return conn.execute(
        f"{_SYNC_ROW_SELECT} WHERE d.lb_sync_state IN ('dirty', 'deleted') ORDER BY d.id"
    ).fetchall()


def missing_entry_ids(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Entries that are on Letterboxd (synced at some point) but have no entry id."""
    return conn.execute(
        """SELECT d.*, f.letterboxd_slug FROM diary_entry d JOIN film f ON f.id = d.film_id
           WHERE d.lb_sync_state IN ('synced', 'dirty', 'deleted') AND d.lb_synced_at IS NOT NULL
             AND (d.lb_entry_id IS NULL OR TRIM(d.lb_entry_id) = '')"""
    ).fetchall()


def set_entry_id(conn: sqlite3.Connection, entry_id: int, lb_entry_id: str) -> bool:
    cur = conn.execute(
        """UPDATE diary_entry SET lb_entry_id = ?
           WHERE id = ? AND lb_sync_state IN ('synced', 'dirty', 'deleted')
             AND (lb_entry_id IS NULL OR TRIM(lb_entry_id) = '')""",
        (lb_entry_id, entry_id),
    )
    return cur.rowcount == 1


def claim_change(conn: sqlite3.Connection, entry_id: int, now: str, stale_before: str) -> bool:
    """Claim an edit/delete without changing its state; an in-flight create's claim also blocks it."""
    cur = conn.execute(
        """UPDATE diary_entry SET lb_claimed_at = ?
           WHERE id = ? AND lb_sync_state IN ('dirty', 'deleted')
             AND (lb_claimed_at IS NULL OR lb_claimed_at < ?)""",
        (now, entry_id, stale_before),
    )
    return cur.rowcount == 1


# The diary fields a user can edit: update_diary_entry writes them, mark_edit_synced checks them.
_EDITABLE_COLUMNS = ("watched_date", "rating", "liked", "rewatch", "review_text", "tags")


def mark_edit_synced(conn: sqlite3.Connection, row: sqlite3.Row, now: str) -> bool:
    """Mark an edited entry synced only if it still holds the values that were sent."""
    unchanged = " AND ".join(f"{col} IS ?" for col in _EDITABLE_COLUMNS)
    cur = conn.execute(
        f"""UPDATE diary_entry SET lb_sync_state = 'synced', lb_synced_at = ?, lb_error = NULL, lb_claimed_at = NULL
            WHERE id = ? AND lb_sync_state = 'dirty' AND {unchanged}""",
        (now, row["id"], *(row[col] for col in _EDITABLE_COLUMNS)),
    )
    return cur.rowcount == 1


def purge_diary_entry(conn: sqlite3.Connection, entry_id: int) -> None:
    """Remove a deleted entry for good, once Letterboxd no longer has it."""
    conn.execute("UPDATE play_session SET diary_entry_id = NULL WHERE diary_entry_id = ?", (entry_id,))
    conn.execute("DELETE FROM diary_entry WHERE id = ? AND lb_sync_state = 'deleted'", (entry_id,))


def sync_entry(conn: sqlite3.Connection, entry_id: int) -> sqlite3.Row | None:
    return conn.execute(f"{_SYNC_ROW_SELECT} WHERE d.id = ?", (entry_id,)).fetchone()


def claim_diary_entry(conn: sqlite3.Connection, entry_id: int, now: str) -> bool:
    cur = conn.execute(
        """UPDATE diary_entry SET lb_sync_state = 'syncing', lb_claimed_at = ?
           WHERE id = ? AND lb_sync_state IN ('pending', 'failed')""",
        (now, entry_id),
    )
    return cur.rowcount == 1


def release_claim(conn: sqlite3.Connection, entry_id: int) -> None:
    conn.execute(
        "UPDATE diary_entry SET lb_sync_state = 'pending', lb_claimed_at = NULL WHERE id = ? AND lb_sync_state = 'syncing'",
        (entry_id,),
    )


def release_stale_claims(conn: sqlite3.Connection, before: str) -> int:
    cur = conn.execute(
        """UPDATE diary_entry SET lb_sync_state = 'pending', lb_claimed_at = NULL
           WHERE lb_sync_state = 'syncing' AND lb_claimed_at < ?""",
        (before,),
    )
    return cur.rowcount


def mark_sync_failed(conn: sqlite3.Connection, entry_id: int, error: str | None) -> None:
    """Record the error and drop the claim; a create becomes 'failed', an edit/delete keeps its state."""
    conn.execute(
        """UPDATE diary_entry SET lb_sync_state = CASE lb_sync_state WHEN 'syncing' THEN 'failed' ELSE lb_sync_state END,
             lb_error = ?, lb_claimed_at = NULL WHERE id = ?""",
        (error, entry_id),
    )


def sync_counts(conn: sqlite3.Connection) -> dict[str, int]:
    rows = conn.execute("SELECT lb_sync_state, COUNT(*) AS n FROM diary_entry GROUP BY lb_sync_state").fetchall()
    counts = {s: 0 for s in ("pending", "syncing", "synced", "failed", "dirty", "deleted")}
    counts.update({r["lb_sync_state"]: r["n"] for r in rows})
    return counts


def set_film_slug(conn: sqlite3.Connection, film_id: int, slug: str) -> bool:
    cur = conn.execute(
        """UPDATE film SET letterboxd_slug = ? WHERE id = ?
           AND NOT EXISTS (SELECT 1 FROM film WHERE letterboxd_slug = ? AND id != ?)""",
        (slug, film_id, slug, film_id),
    )
    return cur.rowcount == 1


def update_diary_entry(conn: sqlite3.Connection, entry_id: int, req: LogRequest) -> bool:
    cur = conn.execute(
        f"""UPDATE diary_entry SET {", ".join(f"{col} = ?" for col in _EDITABLE_COLUMNS)},
             lb_sync_state = CASE WHEN lb_sync_state IN ('synced', 'syncing') THEN 'dirty' ELSE lb_sync_state END
           WHERE id = ? AND lb_sync_state != 'deleted'""",
        (req.watched_date.isoformat(), req.rating, int(req.liked), int(req.rewatch), req.review,
         ",".join(req.tags) or None, entry_id),
    )
    return cur.rowcount == 1


def diary_log_request(row: sqlite3.Row) -> LogRequest:
    """The editable fields of a diary_entry row, as update_diary_entry takes them."""
    return LogRequest(
        watched_date=date.fromisoformat(row["watched_date"]),
        rating=row["rating"],
        review=row["review_text"],
        liked=bool(row["liked"]),
        rewatch=bool(row["rewatch"]),
        tags=tuple(row["tags"].split(",")) if row["tags"] else (),
    )


def delete_diary_entry(conn: sqlite3.Connection, entry_id: int) -> bool:
    cur = conn.execute(
        "UPDATE diary_entry SET lb_sync_state = 'deleted' WHERE id = ? AND lb_sync_state != 'deleted'", (entry_id,)
    )
    return cur.rowcount == 1


def list_toutv_titles(
    conn: sqlite3.Connection, kind: TouTvKind, offset: int = 0, limit: int | None = None
) -> list[sqlite3.Row]:
    sql = f"SELECT {_TOUTV_COLUMNS} FROM toutv_title WHERE kind = ? ORDER BY rowid"
    args: list[object] = [kind]
    if limit is not None:
        sql += " LIMIT ? OFFSET ?"
        args += [limit, offset]
    return conn.execute(sql, args).fetchall()


def count_toutv_titles(conn: sqlite3.Connection, kind: TouTvKind) -> int:
    return conn.execute("SELECT COUNT(*) FROM toutv_title WHERE kind = ?", (kind,)).fetchone()[0]


def get_toutv_title(conn: sqlite3.Connection, kind: TouTvKind, slug: str) -> sqlite3.Row | None:
    return conn.execute(
        f"SELECT {_TOUTV_COLUMNS} FROM toutv_title WHERE kind = ? AND slug = ?", (kind, slug)
    ).fetchone()


def toutv_matches(conn: sqlite3.Connection) -> dict[tuple[str, str], tuple[int | None, int | None, str | None]]:
    """{(kind, slug): (tmdb_id, year, poster_url)} for every already-matched TOU.TV title."""
    rows = conn.execute(
        "SELECT kind, slug, tmdb_id, year, poster_url FROM toutv_title WHERE tmdb_id IS NOT NULL"
    ).fetchall()
    return {(r["kind"], r["slug"]): (r["tmdb_id"], r["year"], r["poster_url"]) for r in rows}


def toutv_slug_for_tmdb(conn: sqlite3.Connection, tmdb_id: int) -> str | None:
    """The film catalog slug whose tmdb_id matches, else None."""
    row = conn.execute(
        "SELECT slug FROM toutv_title WHERE kind = 'film' AND tmdb_id = ?", (tmdb_id,)
    ).fetchone()
    return row["slug"] if row else None


_TOUTV_CHUNK_ROWS = 100


def replace_toutv_titles(conn: sqlite3.Connection, titles: Sequence[TouTvTitle], now: str) -> None:
    """Rewrite the TOU.TV cache only when the catalog changed, in few batched statements.

    On the Turso embedded replica every statement is a round trip to the primary while the
    write transaction blocks local readers, so a per-row executemany stalls the whole app.
    """
    rows = [
        (t.kind, t.slug, t.key, t.title, t.info, t.tier, t.image_url, t.tmdb_id, t.year, t.poster_url)
        for t in titles
    ]
    existing = [
        (r["kind"], r["slug"], r["key"], r["title"], r["info"], r["tier"], r["image_url"],
         r["tmdb_id"], r["year"], r["poster_url"])
        for r in conn.execute(f"SELECT {_TOUTV_COLUMNS} FROM toutv_title ORDER BY rowid").fetchall()
    ]
    if existing == rows:
        return
    conn.execute("DELETE FROM toutv_title")
    for start in range(0, len(rows), _TOUTV_CHUNK_ROWS):
        chunk = rows[start : start + _TOUTV_CHUNK_ROWS]
        placeholders = ", ".join(["(" + ", ".join(["?"] * 11) + ")"] * len(chunk))
        params = [value for row in chunk for value in (*row, now)]
        conn.execute(
            "INSERT INTO toutv_title (kind, slug, key, title, info, tier, image_url, tmdb_id, year, "
            "poster_url, fetched_at) VALUES " + placeholders,
            params,
        )


def create_recommendation_batch(conn: sqlite3.Connection, now: str, model: str | None) -> int:
    cur = conn.execute(
        "INSERT INTO recommendation_batch (created_at, status, model) VALUES (?, 'running', ?)",
        (now, model),
    )
    return cur.lastrowid


def finish_recommendation_batch(
    conn: sqlite3.Connection,
    batch_id: int,
    status: str,
    error: str | None = None,
    note: str | None = None,
    stats: str | None = None,
) -> None:
    conn.execute(
        "UPDATE recommendation_batch SET status = ?, error = ?, note = ?, stats = ? WHERE id = ?",
        (status, error, note, stats, batch_id),
    )


def fail_stale_recommendation_batches(conn: sqlite3.Connection, before: str) -> int:
    """Fail batches still 'running' that started before `before`: their refresh was interrupted."""
    cur = conn.execute(
        """UPDATE recommendation_batch SET status = 'failed', error = 'refresh interrupted (server stopped)'
           WHERE status = 'running' AND created_at < ?""",
        (before,),
    )
    return cur.rowcount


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


class ItemRow(NamedTuple):
    position: int
    film_id: int
    title: str
    year: int | None
    poster_url: str | None
    available: str | None
    source: str
    score: float
    pool_score: float | None
    llm_confidence: float | None
    reason: str
    slot: str | None
    taste_score: float | None
    director_boost: float | None
    llm_rank_score: float | None
    vote_average: float | None
    vote_count: int | None


_RECOMMENDATION_ITEM_CHUNK_ROWS = 100

_INSERT_RECOMMENDATION_ITEM = """INSERT INTO recommendation_item
    (batch_id, position, film_id, title, year, poster_url, available,
     source, score, pool_score, llm_confidence, reason,
     slot, taste_score, director_boost, llm_rank_score, vote_average, vote_count)
    VALUES {rows}"""


def add_recommendation_items(
    conn: sqlite3.Connection, batch_id: int, rows: Sequence[ItemRow]
) -> None:
    """Insert a batch's items in chunked multi-row statements (one round trip per chunk on Turso)."""
    for start in range(0, len(rows), _RECOMMENDATION_ITEM_CHUNK_ROWS):
        chunk = rows[start : start + _RECOMMENDATION_ITEM_CHUNK_ROWS]
        placeholders = ", ".join(["(" + ", ".join(["?"] * 18) + ")"] * len(chunk))
        conn.execute(
            _INSERT_RECOMMENDATION_ITEM.format(rows=placeholders),
            [value for row in chunk for value in (batch_id, *row)],
        )


def recommendation_items(conn: sqlite3.Connection, batch_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM recommendation_item WHERE batch_id = ? AND feedback IS NULL ORDER BY position, id",
        (batch_id,),
    ).fetchall()


def get_recommendation_item(conn: sqlite3.Connection, item_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM recommendation_item WHERE id = ?",
        (item_id,),
    ).fetchone()


def set_recommendation_feedback(
    conn: sqlite3.Connection, item_id: int, status: str, now: str
) -> None:
    """Record feedback; a *changed* answer clears an earlier reason, a re-post of the
    same status keeps it (fixes the concurrent-refresh reason race, #126 R8)."""
    conn.execute(
        "UPDATE recommendation_item SET feedback = ?, feedback_at = ?, "
        "feedback_reason = CASE WHEN feedback = ? THEN feedback_reason ELSE NULL END "
        "WHERE id = ?",
        (status, now, status, item_id),
    )


def set_feedback_reason(conn: sqlite3.Connection, item_id: int, reason: str) -> int:
    cur = conn.execute(
        "UPDATE recommendation_item SET feedback_reason = ? WHERE id = ? AND feedback = 'dismissed'",
        (reason, item_id),
    )
    return cur.rowcount


def want_films(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Films answered "Not seen, want it" in a seen session, then films on any playlist.

    One row per TMDB id; `source` is NULL for a seen-session answer, else the (first) playlist name.
    """
    rows = conn.execute(
        """SELECT f.tmdb_id, f.title, f.year, NULL AS source, 0 AS rank, '' AS list, a.answered_at AS ord
           FROM seen_session_answer a JOIN film f ON f.id = a.film_id
           WHERE a.status = 'want' AND f.tmdb_id IS NOT NULL
           UNION ALL
           SELECT f.tmdb_id, f.title, f.year, p.name, 1, p.name, e.position
           FROM playlist_entry e JOIN playlist p ON p.id = e.playlist_id JOIN film f ON f.id = e.film_id
           WHERE f.tmdb_id IS NOT NULL
           ORDER BY rank, list, ord"""
    ).fetchall()
    seen: set[int] = set()
    out: list[sqlite3.Row] = []
    for row in rows:
        if row["tmdb_id"] not in seen:
            seen.add(row["tmdb_id"])
            out.append(row)
    return out


_RECOMMENDATION_EXCLUSION_CHUNK_ROWS = 100

_UPSERT_RECOMMENDATION_EXCLUSION = """INSERT INTO recommendation_exclusion (film_id, kind, created_at, expires_at)
    VALUES {rows}
    ON CONFLICT(film_id) DO UPDATE SET
      kind = excluded.kind, created_at = excluded.created_at, expires_at = excluded.expires_at
    WHERE excluded.kind != 'shown'
       OR recommendation_exclusion.kind NOT IN ('seen', 'dismissed', 'not_seen')
       OR (recommendation_exclusion.kind = 'not_seen'
           AND recommendation_exclusion.expires_at IS NOT NULL
           AND recommendation_exclusion.expires_at <= excluded.created_at)"""


def upsert_recommendation_exclusions(
    conn: sqlite3.Connection,
    film_ids: Iterable[int],
    kind: str,
    now: str,
    expires_at: str | None = None,
) -> None:
    """Upsert exclusions in chunked multi-row statements.

    A 'shown' refresh entry never overwrites an existing seen/dismissed row, or an active
    (unexpired) not_seen row; it may replace an expired not_seen row. Explicit feedback kinds
    always overwrite.
    """
    ids = list(dict.fromkeys(film_ids))
    for start in range(0, len(ids), _RECOMMENDATION_EXCLUSION_CHUNK_ROWS):
        chunk = ids[start : start + _RECOMMENDATION_EXCLUSION_CHUNK_ROWS]
        placeholders = ", ".join(["(" + ", ".join(["?"] * 4) + ")"] * len(chunk))
        conn.execute(
            _UPSERT_RECOMMENDATION_EXCLUSION.format(rows=placeholders),
            [value for film_id in chunk for value in (film_id, kind, now, expires_at)],
        )


def upsert_recommendation_exclusion(
    conn: sqlite3.Connection,
    film_id: int,
    kind: str,
    now: str,
    expires_at: str | None = None,
) -> None:
    upsert_recommendation_exclusions(conn, (film_id,), kind, now, expires_at)


_UPSERT_SEEN_FILM = """INSERT INTO seen_film (film_id, source, added_at) VALUES (?, ?, ?)
           ON CONFLICT(film_id) DO UPDATE SET
             source = excluded.source, added_at = excluded.added_at"""


def add_seen_film(conn: sqlite3.Connection, film_id: int, source: str, now: str) -> None:
    conn.execute(_UPSERT_SEEN_FILM, (film_id, source, now))


def remove_seen_film(conn: sqlite3.Connection, film_id: int) -> bool:
    return conn.execute("DELETE FROM seen_film WHERE film_id = ?", (film_id,)).rowcount == 1


def record_session_answer(conn: sqlite3.Connection, film_id: int, status: str, now: str) -> None:
    conn.execute(
        """INSERT INTO seen_session_answer (film_id, status, answered_at) VALUES (?, ?, ?)
           ON CONFLICT(film_id) DO UPDATE SET status = excluded.status, answered_at = excluded.answered_at""",
        (film_id, status, now),
    )


def list_seen_films(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        """SELECT s.*, f.title, f.year, f.tmdb_id, f.letterboxd_slug AS slug
           FROM seen_film s JOIN film f ON f.id = s.film_id"""
    ).fetchall()


def maybe_later_items(conn: sqlite3.Connection, now: str) -> list[sqlite3.Row]:
    return conn.execute(
        """SELECT i.*, b.created_at AS batch_created_at
           FROM recommendation_item i
           JOIN recommendation_batch b ON b.id = i.batch_id
           JOIN recommendation_exclusion e ON e.film_id = i.film_id
           WHERE i.feedback = 'not_seen' AND (e.expires_at IS NULL OR e.expires_at > ?)
           ORDER BY i.feedback_at DESC, i.id DESC""",
        (now,),
    ).fetchall()


class PoolRow(NamedTuple):
    film_id: int
    tmdb_id: int | None
    title: str
    year: int | None
    slot: str
    source: str
    taste_score: float | None
    director_boost: float | None
    code_score: float
    llm_rank_score: float | None
    reason: str | None
    available: str | None
    gathered_at: str


_POOL_CHUNK_ROWS = 100

_UPSERT_POOL = """INSERT INTO recommendation_pool
    (film_id, tmdb_id, title, year, slot, source, taste_score, director_boost,
     code_score, llm_rank_score, reason, available, gathered_at)
    VALUES {rows}
    ON CONFLICT(film_id) DO UPDATE SET
      tmdb_id=excluded.tmdb_id, title=excluded.title, year=excluded.year,
      slot=excluded.slot, source=excluded.source, taste_score=excluded.taste_score,
      director_boost=excluded.director_boost,
      code_score=excluded.code_score, llm_rank_score=excluded.llm_rank_score,
      reason=excluded.reason, available=excluded.available, gathered_at=excluded.gathered_at"""


def bank_pool_films(conn: sqlite3.Connection, rows: Sequence[PoolRow]) -> None:
    for start in range(0, len(rows), _POOL_CHUNK_ROWS):
        chunk = rows[start : start + _POOL_CHUNK_ROWS]
        placeholders = ", ".join(["(" + ", ".join(["?"] * 13) + ")"] * len(chunk))
        conn.execute(
            _UPSERT_POOL.format(rows=placeholders),
            [value for row in chunk for value in row],
        )


def pool_films(conn: sqlite3.Connection, before: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM recommendation_pool WHERE gathered_at > ? ORDER BY code_score DESC, tmdb_id",
        (before,),
    ).fetchall()


def pool_count(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COUNT(*) AS n FROM recommendation_pool").fetchone()["n"]


def delete_pool_films(conn: sqlite3.Connection, film_ids: Iterable[int]) -> None:
    ids = list(dict.fromkeys(film_ids))
    for start in range(0, len(ids), _POOL_CHUNK_ROWS):
        chunk = ids[start : start + _POOL_CHUNK_ROWS]
        conn.execute(
            f"DELETE FROM recommendation_pool WHERE film_id IN ({','.join('?' * len(chunk))})",
            chunk,
        )


def drop_stale_pool(conn: sqlite3.Connection, before: str) -> int:
    return conn.execute(
        "DELETE FROM recommendation_pool WHERE gathered_at < ?", (before,)
    ).rowcount


def refill_count(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COUNT(*) FROM recommendation_refill").fetchone()[0]


def log_refill(conn: sqlite3.Connection, now: str, tmdb_ids: Iterable[int]) -> None:
    """Record every candidate a refill gathered, exclusions included, for `tvhub reco eval`."""
    conn.execute(
        "INSERT INTO recommendation_refill (created_at, candidates) VALUES (?, ?)",
        (now, json.dumps(sorted(tmdb_ids))),
    )


def refill_candidates(conn: sqlite3.Connection, limit: int = 10) -> list[list[int]]:
    """The last `limit` refills' gathered TMDB ids, oldest first."""
    rows = conn.execute(
        "SELECT candidates FROM recommendation_refill ORDER BY id DESC LIMIT ?", (limit,)
    ).fetchall()
    return [json.loads(r["candidates"]) for r in reversed(rows)]


def pool_film_ids(conn: sqlite3.Connection) -> set[int]:
    return {r["film_id"] for r in conn.execute("SELECT film_id FROM recommendation_pool")}


def put_film_offer(
    conn: sqlite3.Connection,
    justwatch_id: str,
    offers: str,
    now: str,
    details: str | None = None,
    rentals: str | None = None,
) -> None:
    conn.execute(
        "INSERT INTO film_offer (justwatch_id, offers, details, rentals, fetched_at) VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT(justwatch_id) DO UPDATE SET "
        "offers=excluded.offers, details=COALESCE(excluded.details, film_offer.details), "
        "rentals=COALESCE(excluded.rentals, film_offer.rentals), fetched_at=excluded.fetched_at",
        (justwatch_id, offers, details, rentals, now),
    )


def get_film_offer(conn: sqlite3.Connection, justwatch_id: str, fresh_after: str) -> str | None:
    row = conn.execute(
        "SELECT offers FROM film_offer WHERE justwatch_id = ? AND fetched_at > ?",
        (justwatch_id, fresh_after),
    ).fetchone()
    return row["offers"] if row else None


def get_film_offers(
    conn: sqlite3.Connection, justwatch_ids: Iterable[str], fresh_after: str
) -> dict[str, str]:
    ids = list(dict.fromkeys(justwatch_ids))
    if not ids:
        return {}
    rows = conn.execute(
        f"SELECT justwatch_id, offers FROM film_offer "
        f"WHERE fetched_at > ? AND justwatch_id IN ({','.join('?' * len(ids))})",
        (fresh_after, *ids),
    ).fetchall()
    return {r["justwatch_id"]: r["offers"] for r in rows}


def get_film_offer_row(conn: sqlite3.Connection, justwatch_id: str, fresh_after: str) -> sqlite3.Row | None:
    """The fresh cached row: `offers`, `details` and `rentals` (the last two NULL until written)."""
    return conn.execute(
        "SELECT offers, details, rentals FROM film_offer WHERE justwatch_id = ? AND fetched_at > ?",
        (justwatch_id, fresh_after),
    ).fetchone()


def put_tmdb_miss(conn: sqlite3.Connection, key: str, now: str) -> None:
    conn.execute(
        "INSERT INTO tmdb_miss (key, fetched_at) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET fetched_at=excluded.fetched_at",
        (key, now),
    )


def tmdb_details_checked_since(conn: sqlite3.Connection, since: str) -> set[int]:
    """Films whose details TMDB recently returned without an overview, or did not have at all."""
    rows = conn.execute(
        "SELECT tmdb_id FROM tmdb_meta WHERE overview IS NULL AND fetched_at > ? "
        "UNION SELECT CAST(substr(key, 9) AS INTEGER) FROM tmdb_miss WHERE key LIKE 'details:%' AND fetched_at > ?",
        (since, since),
    ).fetchall()
    return {r[0] for r in rows}


def get_tmdb_miss(conn: sqlite3.Connection, key: str, fresh_after: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM tmdb_miss WHERE key = ? AND fetched_at > ?", (key, fresh_after)
    ).fetchone()
    return row is not None


