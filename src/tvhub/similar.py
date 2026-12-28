"""Film-page "If you liked": neighbour films scored with the v2 taste fit."""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager
from dataclasses import replace

from . import library
from .config import RecommendConfig
from .errors import NotFound
from .justwatch import JustWatch, JustWatchError
from .models import Link, StreamOffer, load_offers
from .recommend import ResolvedFilm, cache_pick_offers, resolve_pick_offers
from .reco.evaluate import diary_films, v2_scorer
from .reco.neighbors import Neighbors
from .resolver import offered_services, ranked_service_names
from .tmdb import META_WORKERS, Tmdb, fetch_details

log = logging.getLogger(__name__)

SIMILAR_LIMIT = 8
MIN_SIMILAR = 3
LOVED_LIMIT = 3
LOVED_MIN_RATING = 4.0


def _blank_meta(tmdb_id: int) -> library.FilmMeta:
    return library.FilmMeta(tmdb_id, (), (), (), (), None, 0.0, 0)


def _similarities(crowd: list[tuple[int, float]], content: list[tuple[int, float]]) -> dict[int, float]:
    """Union of crowd and content neighbours, keeping the strongest similarity per film."""
    sims: dict[int, float] = {}
    for pairs in (crowd, content):
        for tmdb_id, score in pairs:
            if score > sims.get(tmdb_id, float("-inf")):
                sims[tmdb_id] = score
    return sims


class Similar:
    def __init__(
        self,
        db: Callable[[], AbstractContextManager[sqlite3.Connection]],
        neighbors: Neighbors,
        tmdb: Tmdb,
        justwatch: JustWatch,
        now: Callable[[], str],
        config: RecommendConfig,
    ) -> None:
        self._db = db
        self._neighbors = neighbors
        self._tmdb = tmdb
        self._justwatch = justwatch
        self._now = now
        self._config = config

    def for_film(self, film_id: int) -> dict:
        with self._db() as conn:
            film = library.get_film(conn, film_id)
            if film is None:
                raise NotFound(f"film {film_id}")
            source_tmdb = film["tmdb_id"]
            seen = library.is_seen_film(conn, film_id)
            if source_tmdb is None:
                return {"seen": seen, "similar": [], "loved": []}
            excluded_tmdb, _ = library.excluded_film_ids(
                conn, include_recommendation_exclusions_after=self._now()
            )
            diary = library.watched_films(conn)
            neighbors = self._neighbors.for_film(source_tmdb, conn)
            sims = _similarities(neighbors.crowd, neighbors.content)
            sims.pop(source_tmdb, None)
            if not sims:
                return {"seen": seen, "similar": [], "loved": []}

            loved_targets: list[tuple[sqlite3.Row, float]] = []
            if not seen:
                loved_targets = sorted(
                    (
                        (row, sims[row["tmdb_id"]])
                        for row in diary
                        if row["tmdb_id"] in sims and row["rating"] is not None
                        and float(row["rating"]) >= LOVED_MIN_RATING
                    ),
                    key=lambda item: (-item[1], item[0]["tmdb_id"]),
                )[:LOVED_LIMIT]

            remaining = [tid for tid in sims if tid not in excluded_tmdb]
            selected: list[int] = []
            if len(remaining) >= MIN_SIMILAR:
                diary_rows = [row for row in diary if row["tmdb_id"] is not None]
                wanted = list(dict.fromkeys([*remaining, *(row["tmdb_id"] for row in diary_rows)]))
                metas = library.get_tmdb_meta(conn, wanted)
                for row in diary_rows:
                    metas.setdefault(row["tmdb_id"], _blank_meta(row["tmdb_id"]))
                history = diary_films(diary_rows, metas)
                candidates = [metas.get(tid) or _blank_meta(tid) for tid in remaining]
                scores = v2_scorer(history)(candidates)
                remaining.sort(key=lambda tid: (-scores.get(tid, 0.0), tid))
                selected = remaining[:SIMILAR_LIMIT]

            rows: dict[int, sqlite3.Row] = {}
            if selected or loved_targets:
                ids = [*selected, *(row["tmdb_id"] for row, _ in loved_targets)]
                rows = library.films_by_tmdb(conn, ids)
            jw_ids = [row["justwatch_id"] for row in rows.values() if row["justwatch_id"]]
            offers_by_jw = library.get_film_offers(
                conn, jw_ids, library.fresh_after(self._now(), self._config.pool_max_age_days)
            )
            subscribed = library.subscribed_ids(conn)
            links_by_tmdb = library.links_by_tmdb(conn, list(rows))
        similar, loved = self._display(
            selected, loved_targets, rows, offers_by_jw, subscribed, links_by_tmdb
        )
        return {"seen": seen, "similar": similar, "loved": loved}

    def _display(
        self,
        selected: list[int],
        loved_targets: list[tuple[sqlite3.Row, float]],
        rows: dict[int, sqlite3.Row],
        offers_by_jw: dict[str, str],
        subscribed: list[str],
        links_by_tmdb: dict[int, list[Link]],
    ) -> tuple[list[dict], list[dict]]:
        missing = [tid for tid in selected if tid not in rows]
        details = fetch_details(self._tmdb, missing) if missing else {}

        records: list[dict] = []
        targets: list[dict] = []
        for tmdb_id in selected:
            row = rows.get(tmdb_id)
            if row is not None:
                film_id = row["id"]
                title, year, poster = row["title"], row["year"], row["poster_url"]
                jw_id = row["justwatch_id"]
            elif tmdb_id in details:
                detail = details[tmdb_id]
                film_id = None
                title, year, poster = detail.title, detail.year, detail.poster_url
                jw_id = None
            else:
                continue
            raw = offers_by_jw.get(jw_id) if jw_id else None
            offers = load_offers(raw) if raw is not None else None
            record = {
                "film_id": film_id,
                "tmdb_id": tmdb_id,
                "title": title,
                "year": year,
                "poster_url": poster,
                "jw_id": jw_id,
                "offers": offers,
            }
            records.append(record)
            if offers is None:
                targets.append(record)

        if targets:
            looked_up = self._lookup_offers(
                [(r["tmdb_id"], r["title"], r["year"]) for r in targets]
            )
            pending: list[tuple[dict, ResolvedFilm, tuple[StreamOffer, ...]]] = []
            for record in targets:
                found = looked_up.get(record["tmdb_id"])
                if found is None:
                    continue
                resolved, offers = found
                resolved = replace(
                    resolved, tmdb_id=record["tmdb_id"], poster_url=record["poster_url"] or resolved.poster_url
                )
                record["offers"] = list(offers)
                pending.append((record, resolved, offers))
            if pending:
                with self._db() as conn:
                    for record, resolved, offers in pending:
                        record["film_id"] = cache_pick_offers(conn, resolved, offers, self._now())
                    conn.commit()

        for record in records:
            record.pop("jw_id")
            offers = record.pop("offers")
            if offers is None:
                record["available"] = None
            else:
                record["available"] = ranked_service_names(
                    subscribed,
                    links_by_tmdb.get(record["tmdb_id"], []),
                    offered_services(offers),
                )

        loved: list[dict] = []
        for diary_row, _similarity in loved_targets:
            film = rows.get(diary_row["tmdb_id"])
            if film is None:
                continue
            loved.append({
                "film_id": film["id"],
                "tmdb_id": film["tmdb_id"],
                "title": film["title"],
                "year": film["year"],
                "poster_url": film["poster_url"],
                "rating": diary_row["rating"],
            })
        return records, loved

    def _lookup_offers(
        self, targets: list[tuple[int, str, int | None]]
    ) -> dict[int, tuple[ResolvedFilm, tuple[StreamOffer, ...]] | None]:
        def fetch(target):
            tmdb_id, title, year = target
            try:
                return tmdb_id, resolve_pick_offers(self._justwatch, title, year)
            except JustWatchError as e:
                log.warning("JustWatch lookup %s (%s) skipped: %s", tmdb_id, title, e)
                return tmdb_id, None

        out = {}
        with ThreadPoolExecutor(max_workers=min(META_WORKERS, len(targets))) as executor:
            for tmdb_id, found in executor.map(fetch, targets):
                out[tmdb_id] = found
        return out
