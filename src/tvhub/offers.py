"""Stored Offers: the film_offer cache, its encoding and its expiry (#214, ADR 0005)."""

import json
import sqlite3
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta

from .justwatch import JustWatchDetails
from .models import RentalOffer, StreamOffer, dump_offers, load_offers

OFFER_TTL = timedelta(days=7)
OFFER_REFRESH_TIMEOUT = timedelta(minutes=10)
OFFER_REFRESH_LIMIT = 100


@dataclass(frozen=True)
class StoredOffers:
    offers: list[StreamOffer]
    details: JustWatchDetails | None  # None until the film screen fetched them
    rentals: list[RentalOffer] | None


@dataclass(frozen=True)
class DueFilm:
    film_id: int
    title: str
    year: int | None
    tmdb_id: int | None
    justwatch_id: str | None


_DUE = """
WITH wanted AS (
    SELECT film_id, 0 AS tier FROM playlist_entry
    UNION ALL SELECT film_id, 1 FROM recommendation_pool
), ranked AS (SELECT film_id, MIN(tier) AS tier FROM wanted GROUP BY film_id)
SELECT f.id, f.title, f.year, f.tmdb_id, f.justwatch_id, o.fetched_at
FROM ranked r JOIN film f ON f.id = r.film_id
LEFT JOIN film_offer o ON o.justwatch_id = f.justwatch_id
LEFT JOIN offer_miss m ON m.film_id = f.id
WHERE (o.fetched_at IS NULL OR o.fetched_at <= :cutoff)
  AND (m.fetched_at IS NULL OR m.fetched_at <= :cutoff)
ORDER BY r.tier, o.fetched_at IS NOT NULL, o.fetched_at, f.id
LIMIT :limit
"""


def _dump_rentals(rows: Sequence[RentalOffer]) -> str:
    return json.dumps([asdict(row) for row in rows])


def _load_rentals(raw: str) -> list[RentalOffer]:
    return [RentalOffer(**{**item, "qualities": tuple(item["qualities"])}) for item in json.loads(raw)]


def _dump_details(details: JustWatchDetails) -> str:
    return json.dumps(asdict(details))


def _load_details(raw: str) -> JustWatchDetails:
    data = json.loads(raw)
    return JustWatchDetails(
        genres=tuple(data.get("genres", ())),
        countries=tuple(data.get("countries", ())),
        imdb_score=data.get("imdb_score"),
        imdb_votes=data.get("imdb_votes"),
        tmdb_score=data.get("tmdb_score"),
        jw_score=data.get("jw_score"),
    )


def _cutoff(now: str) -> str:
    return (datetime.fromisoformat(now) - OFFER_TTL).isoformat()


def store(
    conn: sqlite3.Connection,
    justwatch_id: str,
    offers: Sequence[StreamOffer],
    now: str,
    *,
    details: JustWatchDetails | None = None,
    rentals: Sequence[RentalOffer] | None = None,
) -> None:
    conn.execute(
        "INSERT INTO film_offer (justwatch_id, offers, details, rentals, fetched_at) VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT(justwatch_id) DO UPDATE SET "
        "offers=excluded.offers, details=COALESCE(excluded.details, film_offer.details), "
        "rentals=COALESCE(excluded.rentals, film_offer.rentals), fetched_at=excluded.fetched_at",
        (
            justwatch_id,
            dump_offers(offers),
            None if details is None else _dump_details(details),
            None if rentals is None else _dump_rentals(rentals),
            now,
        ),
    )


def fresh(conn: sqlite3.Connection, justwatch_id: str, now: str) -> StoredOffers | None:
    row = conn.execute(
        "SELECT offers, details, rentals FROM film_offer WHERE justwatch_id = ? AND fetched_at > ?",
        (justwatch_id, _cutoff(now)),
    ).fetchone()
    if row is None:
        return None
    return StoredOffers(
        load_offers(row["offers"]),
        None if row["details"] is None else _load_details(row["details"]),
        None if row["rentals"] is None else _load_rentals(row["rentals"]),
    )


def fresh_many(conn: sqlite3.Connection, justwatch_ids: Iterable[str], now: str) -> dict[str, list[StreamOffer]]:
    ids = list(dict.fromkeys(justwatch_ids))
    out: dict[str, list[StreamOffer]] = {}
    for start in range(0, len(ids), 500):
        chunk = ids[start : start + 500]
        rows = conn.execute(
            f"SELECT justwatch_id, offers FROM film_offer "
            f"WHERE fetched_at > ? AND justwatch_id IN ({','.join('?' * len(chunk))})",
            (_cutoff(now), *chunk),
        ).fetchall()
        out.update({r["justwatch_id"]: load_offers(r["offers"]) for r in rows})
    return out


def due(conn: sqlite3.Connection, now: str, limit: int) -> list[DueFilm]:
    rows = conn.execute(_DUE, {"cutoff": _cutoff(now), "limit": limit}).fetchall()
    return [
        DueFilm(r["id"], r["title"], r["year"], r["tmdb_id"], r["justwatch_id"])
        for r in rows
    ]


def store_miss(conn: sqlite3.Connection, film_id: int, now: str) -> None:
    conn.execute(
        "INSERT INTO offer_miss (film_id, fetched_at) VALUES (?, ?) "
        "ON CONFLICT(film_id) DO UPDATE SET fetched_at = excluded.fetched_at",
        (film_id, now),
    )


def _refresh_cutoff(now: str) -> str:
    return (datetime.fromisoformat(now) - OFFER_REFRESH_TIMEOUT).isoformat()


def start_run(conn: sqlite3.Connection, now: str) -> int | None:
    """Fail any run left running by a stopped server; start one unless a live run exists."""
    conn.execute(
        "UPDATE offer_refresh SET status = 'failed', finished_at = ?, error = ? "
        "WHERE status = 'running' AND started_at < ?",
        (now, "refresh interrupted (server stopped)", _refresh_cutoff(now)),
    )
    if conn.execute("SELECT 1 FROM offer_refresh WHERE status = 'running'").fetchone() is not None:
        return None
    cur = conn.execute(
        "INSERT INTO offer_refresh (status, started_at) VALUES ('running', ?)", (now,)
    )
    return cur.lastrowid


def finish_run(
    conn: sqlite3.Connection, run_id: int, now: str, refreshed: int, error: str | None
) -> None:
    conn.execute(
        "UPDATE offer_refresh SET status = ?, finished_at = ?, refreshed = ?, error = ? WHERE id = ?",
        ("ok" if error is None else "failed", now, refreshed, error, run_id),
    )
