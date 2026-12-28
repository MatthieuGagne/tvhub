"""Film-page "If you liked": neighbour films scored with the v2 taste fit."""

import logging
import sqlite3
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager
from dataclasses import replace
from datetime import datetime, timedelta

from . import library
from .config import RecommendConfig
from .errors import NotFound
from .justwatch import JustWatch, JustWatchError
from .models import StreamOffer
from .recommend import (
    META_WORKERS,
    ResolvedFilm,
    _load_offers,
    cache_pick_offers,
    resolve_pick_offers,
)
from .reco.evaluate import HistoryFilm, v2_scorer
from .reco.neighbors import Neighbors
from .resolver import offered_services, rank_services, rule_for
from .tmdb import Tmdb, TmdbError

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

    def for_film(self, film_id: int | None = None, *, tmdb_id: int | None = None) -> dict:
        with self._db() as conn:
            film = None
            if film_id is not None:
                film = library.get_film(conn, film_id)
                if film is None:
                    raise NotFound(f"film {film_id}")
                source_tmdb = film["tmdb_id"]
            elif tmdb_id is not None:
                source_tmdb = tmdb_id
                film = library.get_film_by_tmdb(conn, tmdb_id)
            else:
                raise NotFound("film")
            seen = film is not None and library.is_seen_film(conn, film["id"])
            excluded_tmdb, _ = library.excluded_film_ids(conn, include_recommendation_exclusions_after=self._now())
            diary = library.watched_films(conn)
        if source_tmdb is None:
            return {"seen": seen, "similar": [], "loved": []}

        neighbors = self._neighbors.for_film(source_tmdb)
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
            diary_ids = [row["tmdb_id"] for row in diary if row["tmdb_id"] is not None]
            wanted = list(dict.fromkeys([*remaining, *diary_ids]))
            with self._db() as conn:
                metas = library.get_tmdb_meta(conn, wanted, library.STUB_FETCHED_AT)
            history = [
                HistoryFilm(
                    metas.get(row["tmdb_id"]) or _blank_meta(row["tmdb_id"]),
                    row["rating"],
                    bool(row["liked"]),
                    bool(row["abandoned"]),
                )
                for row in diary
                if row["tmdb_id"] is not None
            ]
            candidates = [metas.get(tid) or _blank_meta(tid) for tid in remaining]
            scores = v2_scorer(history, candidates)
            remaining.sort(key=lambda tid: (-scores.get(tid, 0.0), tid))
            selected = remaining[:SIMILAR_LIMIT]

        rows: dict[int, sqlite3.Row] = {}
        if selected or loved_targets:
            ids = [*selected, *(row["tmdb_id"] for row, _ in loved_targets)]
            with self._db() as conn:
                rows = library.films_by_tmdb(conn, ids)
        similar, loved = self._display(selected, loved_targets, rows)
        return {"seen": seen, "similar": similar, "loved": loved}

    def _display(
        self,
        selected: list[int],
        loved_targets: list[tuple[sqlite3.Row, float]],
        rows: dict[int, sqlite3.Row],
    ) -> tuple[list[dict], list[dict]]:
        missing = [tid for tid in selected if tid not in rows]
        details = {}
        if missing:
            def fetch(tmdb_id: int):
                try:
                    return self._tmdb.details(tmdb_id)
                except TmdbError as e:
                    log.warning("TMDB details %s skipped: %s", tmdb_id, e)
                    return None

            with ThreadPoolExecutor(max_workers=min(META_WORKERS, len(missing))) as executor:
                for tmdb_id, detail in zip(missing, executor.map(fetch, missing)):
                    if detail is not None:
                        details[tmdb_id] = detail

        jw_ids = [row["justwatch_id"] for row in rows.values() if row["justwatch_id"]]
        with self._db() as conn:
            fresh_after = (
                datetime.fromisoformat(self._now())
                - timedelta(days=self._config.pool_max_age_days)
            ).isoformat(timespec="seconds")
            offers_by_jw = library.get_film_offers(conn, jw_ids, fresh_after)
            subscribed = library.subscribed_ids(conn)
            links_by_tmdb = library.links_by_tmdb(conn, list(rows))
        available: dict[int, list[str] | None] = {}
        targets: list[tuple[int, str, int | None, str | None]] = []
        for tmdb_id in selected:
            row = rows.get(tmdb_id)
            if row is not None:
                title, year, poster = row["title"], row["year"], row["poster_url"]
                jw_id = row["justwatch_id"]
            elif tmdb_id in details:
                detail = details[tmdb_id]
                title, year, poster = detail.title, detail.year, detail.poster_url
                jw_id = None
            else:
                continue
            raw = offers_by_jw.get(jw_id) if jw_id else None
            if raw is None:
                targets.append((tmdb_id, title, year, poster))
                continue
            offered = offered_services(_load_offers(raw))
            ranked = rank_services(subscribed, links_by_tmdb.get(tmdb_id, []), offered)
            available[tmdb_id] = [rule_for(sid).name for sid, _ in ranked]

        created: dict[int, int] = {}
        if targets:
            looked_up = self._lookup_offers(targets)
            with self._db() as conn:
                for tmdb_id, title, year, poster in targets:
                    found = looked_up.get(tmdb_id)
                    if found is None:
                        available[tmdb_id] = None
                        continue
                    resolved, offers = found
                    resolved = replace(resolved, tmdb_id=tmdb_id, poster_url=poster or resolved.poster_url)
                    created[tmdb_id] = cache_pick_offers(conn, resolved, offers, self._now())
                    offered = offered_services(list(offers))
                    ranked = rank_services(subscribed, links_by_tmdb.get(tmdb_id, []), offered)
                    available[tmdb_id] = [rule_for(sid).name for sid, _ in ranked]

        similar: list[dict] = []
        for tmdb_id in selected:
            row = rows.get(tmdb_id)
            if row is not None:
                similar.append({
                    "film_id": row["id"],
                    "tmdb_id": tmdb_id,
                    "title": row["title"],
                    "year": row["year"],
                    "poster_url": row["poster_url"],
                    "available": available.get(tmdb_id),
                })
            elif tmdb_id in details:
                detail = details[tmdb_id]
                similar.append({
                    "film_id": created.get(tmdb_id),
                    "tmdb_id": tmdb_id,
                    "title": detail.title,
                    "year": detail.year,
                    "poster_url": detail.poster_url,
                    "available": available.get(tmdb_id),
                })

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
        return similar, loved

    def _lookup_offers(
        self, targets: list[tuple[int, str, int | None, str | None]]
    ) -> dict[int, tuple[ResolvedFilm, tuple[StreamOffer, ...]] | None]:
        def fetch(target):
            tmdb_id, title, year, _poster = target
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
