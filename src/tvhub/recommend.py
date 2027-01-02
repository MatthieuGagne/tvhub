"""On-demand hybrid recommendations: TMDB candidates, diary taste scoring and DeepSeek ranking."""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
from collections import Counter
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

import lightgbm as lgb

from . import db, identity, library, offers as offer_store, sets, watch
from .config import RecommendConfig
from .deepseek import DeepSeekError
from .errors import Conflict, NotFound
from .justwatch import JustWatch
from .models import Link, LogRequest, StreamOffer
from .pools import DISCOVER_PAGES, SEED_LIMIT, gather, gather_mood
from .pluto import Pluto
from .reco import artifacts as art
from .reco import ranker as reco_ranker
from .reco.embed import Embedder
from .reco.features import Profile, film_features, year_from_timestamp
from .reco.labels import is_positive
from .reco.mood import (
    LOOSEN_ORDER,
    MoodQuery,
    blend,
    filters_ok,
    loosen_label,
    mood_fit_scores,
    parse_query,
)
from .reco.neighbors import Neighbors
from .reco.retrieve import NEIGHBOUR_SEEDS, PER_SEED, neighbour_candidates, rotate
from .resolver import offered_services, ranked_service_names
from .slots import SLOTS, Slot, classify, slot_sizes
from .taste import DiaryFilm, Weights, build_weights, love_seeds, normalized_fits
from .text import plain
from .tmdb import Tmdb, TmdbError, TmdbMovie, _year, fetch_details

log = logging.getLogger(__name__)

_TRAILING_YEAR = re.compile(r"\s*\((\d{4})\)\s*$")


def _split_year(title: str, year: int | None) -> tuple[str, int | None]:
    """Drop a "(1987)" suffix the model copies from the prompt's list format into the title."""
    match = _TRAILING_YEAR.search(title)
    if match is None:
        return title.strip(), year
    return title[: match.start()].strip(), year if year is not None else int(match.group(1))


def _as_year(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def parse_proposals(data: dict) -> list[tuple[str, int | None, str]]:
    raw = data.get("proposals")
    if not isinstance(raw, list):
        raise DeepSeekError("response missing 'proposals' list")
    proposals: list[tuple[str, int | None, str]] = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        title = entry.get("title")
        if not isinstance(title, str) or not title.strip():
            continue
        title, year = _split_year(title, _as_year(entry.get("year")))
        reason = entry.get("reason")
        proposals.append((title, year, reason.strip() if isinstance(reason, str) else ""))
    return proposals


def parse_ranking(data: dict, shortlist: dict[Slot, list[int]]) -> dict[Slot, list[tuple[int, str]]]:
    ranking = data.get("ranking")
    ranking = ranking if isinstance(ranking, dict) else {}
    out: dict[Slot, list[tuple[int, str]]] = {}
    for slot in SLOTS:
        allowed = set(shortlist.get(slot, []))
        seen: set[int] = set()
        picked: list[tuple[int, str]] = []
        entries = ranking.get(slot)
        if isinstance(entries, list):
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                ident = entry.get("id")
                if isinstance(ident, bool):
                    continue
                if isinstance(ident, str) and ident.strip().isdigit():
                    ident = int(ident.strip())
                if not isinstance(ident, int) or ident not in allowed or ident in seen:
                    continue
                seen.add(ident)
                reason = entry.get("reason")
                picked.append((ident, reason.strip() if isinstance(reason, str) else ""))
        out[slot] = picked
    return out


def _want_label(row: sqlite3.Row) -> str:
    return f"On your {library.WATCHLIST}" if row["source"] is None else f"From {row['source']}"


@dataclass(frozen=True)
class RankLine:
    tmdb_id: int
    title: str
    year: int | None
    director: str | None
    keywords: tuple[str, ...]


Source = Literal["llm", "tmdb", "both"]


@dataclass(frozen=True)
class Candidate:
    tmdb_id: int
    title: str
    year: int | None
    meta: library.FilmMeta
    slot: Slot
    source: Source
    taste: float
    reason: str
    # Loved film by a favourite director that led TMDB to this candidate ("Because you loved X").
    love: str | None = None
    # Label when the film is a "Want it" answer or on a want playlist ("On your Watchlist", "From <playlist>").
    want: str | None = None

    @property
    def code_score(self) -> float:
        return self.taste

    @property
    def score(self) -> float:
        return round(self.code_score, 1)


# A refresh makes two LLM calls (120 s timeout each) plus TMDB and JustWatch lookups; one still 'running'
# after this long was interrupted (server restart, deploy, crash) and is failed so Refresh works again.
REFRESH_TIMEOUT = timedelta(minutes=15)

# Days before a cached TMDB metadata row is refetched.
META_MAX_AGE = timedelta(days=30)
# Days before a cached negative TMDB search result is retried.
TMDB_MISS_MAX_AGE = timedelta(days=1)

DROP_REASONS: tuple[str, ...] = ("excluded", "unresolved", "unavailable", "duplicate")

DEGRADED_NOTE = "AI ranking unavailable: ranked by taste only."
# "Because you loved X" is shown only when the candidate shares this many TMDB keywords with X.
LOVE_MIN_SHARED_KEYWORDS = 2


def titles_match(a: str, b: str) -> bool:
    def key(text: str) -> str:
        return " ".join(re.sub(r"[^a-z0-9]+", " ", plain(text)).split())
    return bool(a and b) and key(a) == key(b)


def hit_matches(hit_title: str, hit_year: int | None, title: str, year: int | None) -> bool:
    """A search hit names the asked film: same title, and within a year when both years are known."""
    return titles_match(hit_title, title) and (year is None or hit_year is None or abs(hit_year - year) <= 1)


@dataclass(frozen=True)
class ResolvedFilm:
    tmdb_id: int
    title: str
    year: int | None
    justwatch_id: str
    available: tuple[str, ...]
    poster_url: str | None = None  # from TMDB, filled once the pick survives filtering


def resolve_pick_offers(
    justwatch: JustWatch, title: str, year: int | None
) -> tuple[ResolvedFilm, tuple[StreamOffer, ...]] | None:
    """JustWatch match and offers for a title/year, as search returns them in one request."""
    hits = justwatch.search(title)
    match: tuple[Any, Sequence[StreamOffer]] | None = None
    for hit, offers in hits:
        if hit_matches(hit.title, hit.year, title, year):
            match = (hit, offers)
            break
    if match is None:
        return None
    hit, offers = match
    resolved = ResolvedFilm(
        tmdb_id=hit.tmdb_id,
        title=hit.title,
        year=hit.year,
        justwatch_id=hit.justwatch_id,
        available=tuple(sorted(offered_services(list(offers)))),
    )
    return resolved, tuple(offers)


def resolve_pick(justwatch: JustWatch, title: str, year: int | None) -> ResolvedFilm | None:
    found = resolve_pick_offers(justwatch, title, year)
    return found[0] if found is not None else None


def cache_pick_offers(
    conn: sqlite3.Connection,
    resolved: ResolvedFilm,
    offers: Sequence[StreamOffer],
    now: str,
) -> int:
    """Cache JustWatch offers and link the film row to its JustWatch id; returns the film id.

    The caller commits (once before any following network call, or once after a batch).
    """
    offer_store.store(conn, resolved.justwatch_id, offers, now)
    return link_resolved_film(conn, resolved)


def link_resolved_film(conn: sqlite3.Connection, resolved: ResolvedFilm) -> int:
    """Film row for a resolved film, linked to its JustWatch id so its offers stay cache-reachable."""
    film_id = identity.find_or_create(
        conn,
        title=resolved.title,
        year=resolved.year,
        tmdb_id=resolved.tmdb_id,
        justwatch_id=resolved.justwatch_id,
        poster_url=resolved.poster_url,
    )
    if resolved.poster_url is not None:
        library.set_film_poster(conn, film_id, resolved.poster_url)
    return film_id


class RecommendationEngine:
    def __init__(
        self,
        database: db.Database,
        justwatch: JustWatch,
        tmdb: Tmdb,
        llm: Any,
        config: RecommendConfig,
        *,
        embedder: Callable[[], Embedder],
        now: Callable[[], str] | None = None,
        pluto: Pluto | None = None,
        neighbors: Neighbors | None = None,
    ) -> None:
        self.database = database
        self.pluto = pluto if pluto is not None else Pluto()
        self.neighbors = neighbors
        self._embedder_factory = embedder
        self._embedder_obj: Embedder | None = None
        self.justwatch = justwatch
        self.tmdb = tmdb
        self.llm = llm
        self.config = config
        self._note: str | None = None
        self._last_stats: dict[str, Any] | None = None
        self._film_ids: dict[int, int] = {}
        self._posters: dict[int, str | None] = {}
        self._booster_cache: dict[int, Any] = {}
        self.now = now or (lambda: datetime.now(timezone.utc).isoformat(timespec="seconds"))

    def _db(self) -> AbstractContextManager[sqlite3.Connection]:
        return self.database.connect()

    def _subscribed_ids(self) -> list[str]:
        with self._db() as conn:
            return library.subscribed_ids(conn)

    def _future(self, days: int) -> str:
        return library.fresh_after(self.now(), -days)

    # --- persistence ---------------------------------------------------------

    def _fail_interrupted(self, conn: sqlite3.Connection) -> None:
        cutoff = datetime.fromisoformat(self.now()) - REFRESH_TIMEOUT
        library.fail_stale_recommendation_batches(conn, cutoff.isoformat(timespec="seconds"))

    def start_refresh(self) -> int:
        self.llm.require_key()
        with self._db() as conn:
            self._fail_interrupted(conn)
            if library.latest_recommendation_batch(conn, "running") is not None:
                raise Conflict("a recommendation refresh is already running")
            return library.create_recommendation_batch(conn, self.now(), self.config.model)

    def refresh(self) -> dict:
        batch_id = self.start_refresh()
        self._run_pipeline(batch_id, return_undrained=True)
        return self.latest()

    def set_mood(self, prompt: str, once: bool = False) -> dict:
        self.llm.require_key()
        prompt = prompt.strip()
        if not prompt:
            raise ValueError("mood prompt required")
        self._return_undrained_to_pool()
        with self._db() as conn:
            self._fail_interrupted(conn)
            library.clear_mood_pool(conn)
            library.put_mood(conn, prompt, once, self.now())
        return {"mood": self._mood_payload()}

    def run_mood(self) -> None:
        self._note = None
        self._last_stats = None
        started: str | None = None
        try:
            with self._db() as conn:
                row = library.get_mood(conn)
            if row is None:
                return
            prompt, started, parsed_json = row["prompt"], row["created_at"], row["parsed_json"]
            query = (
                MoodQuery.from_json(parsed_json)
                if parsed_json
                else parse_query(self.llm, prompt, self.tmdb, self._match_anchor)
            )
            with self._db() as conn:
                current = library.get_mood(conn)
                if current is None or current["created_at"] != started:
                    return
                library.update_mood(conn, status="filling", parsed=query.to_json())
            loosened = self._refill_mood(query, prompt, started)
            with self._db() as conn:
                current = library.get_mood(conn)
                if current is None or current["created_at"] != started:
                    return
                library.update_mood(
                    conn, status="ok", loosened=json.dumps(loosened), error=""
                )
        except Exception as e:
            if not isinstance(e, ValueError):
                log.warning("mood refill failed: %s", e)
            if started is not None:
                self._fail_mood(started, str(e))

    def _fail_mood(self, started: str, error: str) -> None:
        with self._db() as conn:
            current = library.get_mood(conn)
            if current is not None and current["created_at"] == started:
                library.update_mood(conn, status="error", error=error)
                library.clear_mood_pool(conn)

    def clear_mood(self) -> dict:
        with self._db() as conn:
            library.delete_mood(conn)
            library.clear_mood_pool(conn)
        return self.latest()

    @staticmethod
    def _mood_from_row(row: sqlite3.Row | None) -> dict | None:
        if row is None:
            return None
        return {
            "prompt": row["prompt"],
            "once": bool(row["once"]),
            "parsed": json.loads(row["parsed_json"]) if row["parsed_json"] else None,
            "loosened": json.loads(row["loosened_json"] or "[]"),
            "status": row["status"],
            "error": row["error"] or None,
        }

    def _mood_payload(self) -> dict | None:
        with self._db() as conn:
            row = library.get_mood(conn)
        return self._mood_from_row(row)

    @staticmethod
    def _running_payload(
        *,
        running_since: str,
        batch: dict | None,
        items: list[dict],
        maybe_later: list[dict],
        queue_size: int,
        mood: dict | None,
    ) -> dict:
        return {
            "status": "running",
            "error": None,
            "last_error": None,
            "running_since": running_since,
            "batch": batch,
            "items": items,
            "maybe_later": maybe_later,
            "queue_size": queue_size,
            "mood": mood,
        }

    def latest(self) -> dict:
        with self._db() as conn:
            running = library.latest_recommendation_batch(conn, "running")
            if running is not None:
                self._fail_interrupted(conn)
                running = library.latest_recommendation_batch(conn, "running")
            ok = library.latest_recommendation_batch(conn, "ok")
            attempt = library.latest_recommendation_batch(conn)
            items = [dict(r) for r in library.recommendation_items(conn, ok["id"])] if ok else []
            maybe_later = [dict(r) for r in library.maybe_later_items(conn, self.now())]
            mood_row = library.get_mood(conn)
            mood = self._mood_from_row(mood_row)
            mood_building = mood_row is not None and mood_row["status"] in ("parsing", "filling")
            mood_ready = mood_row is not None and mood_row["status"] == "ok"
            pool = "mood" if mood_ready else "normal"
            queue_size = library.pool_count(conn, pool)
        batch = dict(ok) if ok else None
        if batch is not None and batch["stats"] is not None:
            batch["stats"] = json.loads(batch["stats"])
        if mood_building:
            return self._running_payload(
                running_since=mood_row["created_at"],
                batch=batch,
                items=items,
                maybe_later=maybe_later,
                queue_size=queue_size,
                mood=mood,
            )
        if running is not None:
            status = "running"
        elif attempt is not None:
            status = attempt["status"]
        else:
            status = None
        running_since = running["created_at"] if running is not None else None
        last_error = attempt["error"] if attempt is not None and attempt["status"] == "failed" else None
        if running is None:
            if mood_ready:
                current_mood_batch = (
                    ok is not None
                    and ok["mood"] == mood_row["prompt"]
                    and ok["created_at"] >= mood_row["created_at"]
                    and bool(items)
                )
                drain = not current_mood_batch
                drain_mood = mood_row["prompt"]
            else:
                drain = ok is not None and (
                    not items or (mood_row is None and ok["mood"] is not None)
                )
                drain_mood = None
            if drain:
                # Current chunk drained or not surfaced yet: surface the next one, else refill first.
                batch_id, claimed = self._claim_drain_batch(drain_mood)
                if not claimed:
                    # Another request already owns the drain/refill: observe it instead of surfacing again.
                    return self.latest()
                try:
                    surfaced = (
                        self._surface(batch_id, pool="mood")
                        if mood_ready
                        else self._surface(batch_id)
                    )
                except Exception as e:
                    with self._db() as conn:
                        library.finish_recommendation_batch(conn, batch_id, "failed", str(e))
                    raise
                if surfaced is None:
                    with self._db() as conn:
                        library.finish_recommendation_batch(
                            conn, batch_id, "failed", self._too_few_error()
                        )
                    if mood_ready:
                        self._start_mood_refill_in_background()
                        running_since = mood_row["created_at"]
                        refill_queue = queue_size
                    else:
                        self._start_refill_in_background()
                        running_since = self.now()
                        refill_queue = self._queue_size()
                    return self._running_payload(
                        running_since=running_since,
                        batch=batch,
                        items=[],
                        maybe_later=maybe_later,
                        queue_size=refill_queue,
                        mood=mood,
                    )
                return self.latest()
        if running is not None:
            return self._running_payload(
                running_since=running_since,
                batch=batch,
                items=items,
                maybe_later=maybe_later,
                queue_size=queue_size,
                mood=mood,
            )
        return {
            "status": status,
            "error": last_error,
            "last_error": last_error,
            "running_since": running_since,
            "batch": batch,
            "items": items,
            "maybe_later": maybe_later,
            "queue_size": queue_size,
            "mood": mood,
        }

    def feedback(
        self,
        item_id: int,
        status: Literal["seen", "not_seen", "dismissed"],
        req: LogRequest | None = None,
        *,
        entry_choice: watch.EntryChoice | None = None,
        entry_id: int | None = None,
        base: LogRequest | None = None,
    ) -> dict:
        if status not in ("seen", "not_seen", "dismissed"):
            raise ValueError(f"invalid feedback status: {status!r}")
        if status == "seen" and req is None:
            raise ValueError("seen feedback requires a log request")
        now = self.now()
        with self._db() as conn:
            item = library.get_recommendation_item(conn, item_id)
            if item is None:
                raise NotFound(f"recommendation {item_id}")
            result: dict[str, Any] = {}
            if status == "seen":
                assert req is not None
                written = watch.record_watch(
                    conn, item["film_id"], req, watch.Manual(), now,
                    entry_choice=entry_choice, entry_id=entry_id, base=base,
                )
                result = library.log_result(conn, written)
            library.set_recommendation_feedback(conn, item_id, status, now)
            expires_at = None if status in ("seen", "dismissed") else self._future(self.config.cooldown_days)
            library.upsert_recommendation_exclusion(conn, item["film_id"], status, now, expires_at)
            remaining, batch_mood = library.mood_batch_item_remaining(conn, item_id)
            if batch_mood is not None and not remaining:
                mood_row = library.get_mood(conn)
                if (
                    mood_row is not None
                    and mood_row["once"]
                    and mood_row["prompt"] == batch_mood
                ):
                    library.delete_mood(conn)
                    library.clear_mood_pool(conn)
        with self._db() as conn:
            updated = library.get_recommendation_item(conn, item_id)
        return {"item": dict(updated) if updated else None, **result}

    def set_reason(self, item_id: int, reason: Literal["known", "mood", "weak"]) -> dict:
        """Why a film was marked Not interested; "mood" turns it into Maybe later instead."""
        now = self.now()
        with self._db() as conn:
            item = library.get_recommendation_item(conn, item_id)
            if item is None:
                raise NotFound(f"recommendation {item_id}")
            if item["feedback"] != "dismissed":
                raise Conflict("a reason only follows Not interested")
            if reason == "mood":
                library.set_recommendation_feedback(conn, item_id, "not_seen", now)
                library.upsert_recommendation_exclusion(
                    conn, item["film_id"], "not_seen", now, self._future(self.config.cooldown_days)
                )
            else:
                if library.set_feedback_reason(conn, item_id, reason) == 0:
                    raise Conflict("a reason only follows Not interested")
            updated = library.get_recommendation_item(conn, item_id)
        return {"item": dict(updated) if updated else None}

    # --- refresh pipeline ----------------------------------------------------

    def run_refresh(self, batch_id: int) -> None:
        self._run_pipeline(batch_id, return_undrained=False)

    def _run_pipeline(self, batch_id: int, *, return_undrained: bool) -> None:
        """Refill the pool and surface into `batch_id`; mark the batch failed on any error."""
        self._note = None
        self._last_stats = None
        try:
            if return_undrained:
                self._return_undrained_to_pool()
            self._refill()
            if self._surface(batch_id) is None:
                raise ValueError(self._too_few_error())
        except Exception as e:
            log.warning("recommendation refresh %d failed: %s", batch_id, e)
            failed_stats = self._last_stats
            with self._db() as conn:
                library.finish_recommendation_batch(
                    conn,
                    batch_id,
                    "failed",
                    str(e),
                    note=self._note,
                    stats=json.dumps(failed_stats) if failed_stats is not None else None,
                )
            raise

    def _start_refill_in_background(self) -> None:
        """Auto-refill after a drained chunk without blocking the GET; the frontend polls."""
        try:
            batch_id = self.start_refresh()
        except Exception as e:
            log.warning("automatic recommendation refill failed to start: %s", e)
            return

        def run() -> None:
            try:
                self._run_pipeline(batch_id, return_undrained=False)
            except Exception as e:
                log.warning("automatic recommendation refill %d failed: %s", batch_id, e)

        threading.Thread(
            target=run, name=f"recommend-refill-{batch_id}", daemon=True
        ).start()

    def _queue_size(self, pool: str = "normal") -> int:
        with self._db() as conn:
            return library.pool_count(conn, pool)

    def _start_mood_refill_in_background(self) -> None:
        with self._db() as conn:
            row = library.get_mood(conn)
            if row is None or row["status"] != "ok":
                return
            library.update_mood(conn, status="filling")

        def run() -> None:
            self.run_mood()

        threading.Thread(target=run, name="recommend-mood-refill", daemon=True).start()

    def _claim_drain_batch(self, mood: str | None = None) -> tuple[int, bool]:
        """Claim the drain-surface slot; returns (batch_id, created).

        Reuses an existing running batch id instead of raising Conflict so a concurrent GET
        observes the running state and skips surfacing a second chunk.
        """
        with self._db() as conn:
            self._fail_interrupted(conn)
            running = library.latest_recommendation_batch(conn, "running")
            if running is not None:
                return int(running["id"]), False
            batch_id = library.create_recommendation_batch(
                conn, self.now(), self.config.model, mood=mood
            )
            return int(batch_id), True

    def _too_few_error(self) -> str:
        drops = (self._last_stats or {}).get("drops") or {}
        if any(drops.values()):
            breakdown = ", ".join(f"{k}={v}" for k, v in sorted(drops.items()))
            return f"no recommendations could be resolved ({breakdown})"
        return "refill produced too few films"

    def _return_undrained_to_pool(self) -> None:
        """Put the latest chunk's un-feedbacked cards back in the pool and clear their shown exclusions."""
        now = self.now()
        with self._db() as conn:
            ok = library.latest_recommendation_batch(conn, "ok")
            if ok is None:
                return
            items = library.recommendation_items(conn, ok["id"])
            rows: list[library.PoolRow] = []
            for item in items:
                if item["feedback"] is not None:
                    continue
                film = library.get_film(conn, item["film_id"])
                if film is None:
                    continue
                code_score = (
                    item["pool_score"] if item["pool_score"] is not None else item["score"]
                )
                rows.append(
                    library.PoolRow(
                        film_id=item["film_id"],
                        tmdb_id=film["tmdb_id"],
                        title=item["title"],
                        year=item["year"],
                        slot=item["slot"],
                        source=item["source"],
                        taste_score=item["taste_score"],
                        code_score=code_score,
                        reason=item["reason"],
                        available=item["available"],
                        gathered_at=now,
                    )
                )
            if not rows:
                return
            library.bank_pool_films(conn, rows)
            ids = [row.film_id for row in rows]
            for start in range(0, len(ids), 100):
                chunk = ids[start : start + 100]
                conn.execute(
                    "DELETE FROM recommendation_exclusion WHERE kind = 'shown' "
                    f"AND film_id IN ({','.join('?' * len(chunk))})",
                    chunk,
                )

    def _surface(self, batch_id: int | None = None, *, pool: str = "normal") -> int | None:
        """Pop and persist a chunk from the pool, or None when fewer than pool_floor remain.

        Zero JustWatch/DeepSeek calls: ranking already happened at refill time.
        """
        excluded_tmdb, excluded_titles = self._collect_exclusions()
        now = self.now()
        fresh_after = self._future(-self.config.pool_max_age_days)
        with self._db() as conn:
            rows = library.pool_films(conn, fresh_after, pool=pool)
        eligible = [
            r
            for r in rows
            if (r["tmdb_id"] not in excluded_tmdb) and (plain(r["title"]) not in excluded_titles)
        ]
        if len(eligible) < self.config.pool_floor:
            return None

        def final_score(row: sqlite3.Row) -> float:
            return round(row["code_score"], 1)

        def sort_key(row: sqlite3.Row) -> tuple[float, int]:
            return (-final_score(row), row["tmdb_id"] if row["tmdb_id"] is not None else -1)

        cfg = self.config
        # Scoring only reads cached metadata; fresh details are fetched for the chosen films below.
        with self._db() as conn:
            cached_metas = library.get_tmdb_meta(
                conn, [row["tmdb_id"] for row in eligible if row["tmdb_id"] is not None]
            )

        def meta_for(row: sqlite3.Row) -> library.FilmMeta | None:
            tmdb_id = row["tmdb_id"]
            return cached_metas.get(tmdb_id) if tmdb_id is not None else None

        chosen = sets.select(
            eligible,
            cfg.chunk_size,
            final_score,
            meta_for,
            today=datetime.fromisoformat(now).date(),
            deep_cut_votes=cfg.deep_cut_votes,
            min_deep_cuts=cfg.min_deep_cuts,
            recent_years=cfg.new_window_years,
            min_recent=cfg.min_recent,
            mmr_lambda=cfg.mmr_lambda,
        )
        if len(chosen) < cfg.chunk_size:
            return None
        chosen.sort(key=sort_key)
        metas = self._fill_meta([row["tmdb_id"] for row in chosen])
        posters: dict[int, str | None] = {}
        with self._db() as conn:
            for row in chosen:
                film = library.get_film(conn, row["film_id"])
                posters[row["film_id"]] = film["poster_url"] if film is not None else None

        base_stats = self._last_stats or {}
        drops = base_stats.get("drops") or {reason: 0 for reason in DROP_REASONS}
        degraded = bool(base_stats.get("degraded"))
        stats = {
            "drops": {reason: drops.get(reason, 0) for reason in DROP_REASONS},
            "slots": {slot: sum(1 for row in chosen if row["slot"] == slot) for slot in SLOTS},
            "degraded": degraded,
        }
        expires_at = self._future(self.config.shown_ttl_days)
        ranker_active = self._ranker_active()
        with self._db() as conn:
            if batch_id is None:
                batch_id = library.create_recommendation_batch(conn, now, self.config.model)
            item_rows: list[library.ItemRow] = []
            for position, row in enumerate(chosen):
                meta = metas.get(row["tmdb_id"]) if row["tmdb_id"] is not None else None
                item_rows.append(
                    library.ItemRow(
                        position=position,
                        film_id=row["film_id"],
                        title=row["title"],
                        year=row["year"],
                        poster_url=posters.get(row["film_id"]),
                        available=row["available"],
                        source=row["source"],
                        score=final_score(row),
                        pool_score=row["code_score"],
                        llm_confidence=None,
                        reason=row["reason"] or "",
                        slot=row["slot"],
                        taste_score=row["taste_score"],
                        vote_average=meta.vote_average if meta is not None else None,
                        vote_count=meta.vote_count if meta is not None else None,
                        ranker_fit=row["code_score"] if ranker_active else None,
                    )
                )
            film_ids = [row["film_id"] for row in chosen]
            library.add_recommendation_items(conn, batch_id, item_rows)
            library.upsert_recommendation_exclusions(conn, film_ids, "shown", now, expires_at)
            library.delete_pool_films(conn, film_ids)
            library.finish_recommendation_batch(
                conn, batch_id, "ok", note=self._note, stats=json.dumps(stats)
            )
        return batch_id

    # --- refresh pipeline ----------------------------------------------------

    def _collect_exclusions(self) -> tuple[set[int], set[str]]:
        with self._db() as conn:
            return library.excluded_film_ids(conn, include_recommendation_exclusions_after=self.now())

    def _fill_meta(self, ids: Sequence[int | None]) -> dict[int, library.FilmMeta]:
        wanted = list(dict.fromkeys(i for i in ids if i is not None))
        if not wanted:
            return {}
        now = self.now()
        with self._db() as conn:
            cached = library.get_tmdb_meta(conn, wanted, library.fresh_after(now, META_MAX_AGE))
        missing = [tmdb_id for tmdb_id in wanted if tmdb_id not in cached]
        if missing:
            fetched: dict[int, library.FilmMeta] = {}
            for details in fetch_details(self.tmdb, missing).values():
                self._posters[details.tmdb_id] = details.poster_url
                fetched[details.tmdb_id] = library.FilmMeta.from_details(details)
            if fetched:
                with self._db() as conn:
                    library.put_tmdb_meta(conn, list(fetched.values()), now)
                cached.update(fetched)
        return cached

    def _diary_films(self, wants: Sequence[sqlite3.Row]) -> list[DiaryFilm]:
        with self._db() as conn:
            rows = library.watched_films(conn)
        watched_ids = {row["tmdb_id"] for row in rows}
        metas = self._fill_meta([row["tmdb_id"] for row in rows] + [w["tmdb_id"] for w in wants])
        films: list[DiaryFilm] = []
        for row in rows:
            tmdb_id = row["tmdb_id"]
            meta = metas.get(tmdb_id) if tmdb_id is not None else None
            if meta is None:
                continue
            films.append(DiaryFilm(
                meta=meta, rating=row["rating"], liked=bool(row["liked"]), title=row["title"] or "",
                abandoned=bool(row["abandoned"]),
            ))
        for want in wants:
            meta = metas.get(want["tmdb_id"])
            if meta is None or want["tmdb_id"] in watched_ids:
                continue
            films.append(
                DiaryFilm(meta=meta, rating=None, liked=True, title=want["title"] or "", want=True)
            )
        return films

    def _ranker_booster(self, conn: sqlite3.Connection) -> Any | None:
        version = art.latest_model_version(conn)
        if version is None:
            return None
        if version not in self._booster_cache:
            try:
                model = art.model_text(conn, version)
                self._booster_cache[version] = lgb.Booster(model_str=model) if model else None
            except Exception as e:
                log.warning("ranker model %s failed to load: %s", version, e)
                self._booster_cache[version] = None
        return self._booster_cache[version]

    def _ranker_active(self) -> bool:
        with self._db() as conn:
            return self._ranker_booster(conn) is not None

    def _ranker(
        self, films: Sequence[DiaryFilm] | None = None
    ) -> Callable[[Sequence[library.FilmMeta]], dict[int, float]] | None:
        with self._db() as conn:
            booster = self._ranker_booster(conn)
        if booster is None:
            return None
        if films is None:
            films = self._diary_films(())
        profile = Profile.from_films([f for f in films if not f.want])
        this_year = year_from_timestamp(self.now())

        def score(candidates: Sequence[library.FilmMeta]) -> dict[int, float]:
            if not candidates:
                return {}
            with self._db() as conn:
                neighbors = art.neighbors_many(conn, [meta.tmdb_id for meta in candidates])
            rows = [
                film_features(meta, profile, neighbors.get(meta.tmdb_id), this_year=this_year)
                for meta in candidates
            ]
            probs = reco_ranker.predict(booster, rows)
            return {meta.tmdb_id: prob for meta, prob in zip(candidates, probs)}

        return score

    @staticmethod
    def _code_reason(meta: library.FilmMeta) -> str:
        parts: list[str] = []
        if meta.directors:
            parts.append(f"Directed by {meta.directors[0][1]}")
        if meta.keywords:
            parts.append(", ".join(name for _, name in meta.keywords[:2]))
        return " · ".join(parts)

    def _build_profile(self) -> str:
        lines: list[str] = []
        with self._db() as conn:
            diary = library.list_diary(conn)
        if diary:
            lines.append("Recent diary entries (newest first):")
            for row in diary[:25]:
                year = f" ({row['year']})" if row["year"] else ""
                bits = []
                if row["rating"] is not None:
                    bits.append(f"{row['rating']} stars")
                if row["liked"]:
                    bits.append("liked")
                lines.append(f"- {row['title']}{year}: {', '.join(bits) or 'watched'}")
                if row["review_text"]:
                    text = " ".join(str(row["review_text"]).split())[:280]
                    lines.append(f"  Review: {text}")
        by_film: dict[int, dict[str, Any]] = {}
        for row in diary:
            entry = by_film.setdefault(
                row["film_id"],
                {"title": row["title"], "year": row["year"], "rating": None, "liked": False},
            )
            entry["liked"] = entry["liked"] or bool(row["liked"])
            rating = row["rating"]
            if isinstance(rating, (int, float)) and (
                entry["rating"] is None or float(rating) > float(entry["rating"])
            ):
                entry["rating"] = float(rating)
        films = list(by_film.values())
        rated = [f for f in films if isinstance(f["rating"], (int, float))]
        if rated:
            counts: dict[float, int] = {}
            for f in rated:
                counts[float(f["rating"])] = counts.get(float(f["rating"]), 0) + 1
            dist = ", ".join(f"{value:g}★ x{count}" for value, count in sorted(counts.items(), reverse=True))
            lines.append(f"Rating distribution: {dist}")
            top = sorted(rated, key=lambda f: float(f["rating"]), reverse=True)[:30]
            lines.append("Highest-rated films:")
            for f in top:
                name = f["title"] or "?"
                year = f" ({f['year']})" if f["year"] else ""
                liked = ", liked" if f["liked"] else ""
                lines.append(f"- {name}{year}: {float(f['rating']):g} stars{liked}")
        liked_films = [f for f in films if f["liked"] and not isinstance(f["rating"], (int, float))]
        if liked_films:
            names = ", ".join(str(f["title"]) for f in liked_films[:20])
            lines.append(f"Other liked films: {names}")
        if self.config.taste_summary:
            lines.append(self.config.taste_summary)
        return "\n".join(lines)

    def _propose(self, profile: str, *, mood: str | None = None) -> list[tuple[str, int | None, str]]:
        system = (
            "You are a film recommendation engine. Reply with one JSON object only. "
            "Suggest feature films only (not TV series, miniseries, specials, concert films or documentaries). "
            "Include some bold, surprising deep cuts as well as strong fits."
        )
        if mood is not None:
            user = (
                f"{mood}\n\n"
                "Propose about 40 feature films that fit this mood. "
                "Include bold, surprising deep cuts.\n"
                "Reply as {\"proposals\":[{\"title\":str,\"year\":int,\"reason\":str}]}."
            )
        else:
            user = (
                f"Taste profile:\n{profile}\n\n"
                "Propose about 40 feature films across the New (recent), Gem (lesser-known) "
                "and Classic (famous older) slots. Include bold, surprising deep cuts.\n"
                "Reply as {\"proposals\":[{\"title\":str,\"year\":int,\"reason\":str}]}."
            )
        return parse_proposals(self.llm.complete_json(system, user))

    @staticmethod
    def _mood_description(prompt: str, query: MoodQuery) -> str:
        lines = [f"Mood: {prompt}"]
        if query.anchors:
            lines.append(f"Anchors: {', '.join(query.anchors)}")
        if query.genres:
            lines.append(f"Genres: {', '.join(query.genres)}")
        if query.era is not None:
            lo, hi = query.era
            lines.append(f"Era: {lo if lo is not None else '...'}–{hi if hi is not None else '...'}")
        if query.keywords:
            lines.append(f"Keywords: {', '.join(name for _, name in query.keywords)}")
        if query.vibe:
            lines.append(f"Vibe: {query.vibe}")
        if query.popularity:
            lines.append(f"Popularity: {query.popularity}")
        if query.runtime_max is not None:
            lines.append(f"Max runtime: {query.runtime_max} min")
        if query.countries:
            lines.append(f"Countries: {', '.join(query.countries)}")
        return "\n".join(lines)

    def _resolve_proposals(
        self,
        proposals: Sequence[tuple[str, int | None, str]],
        drops: Counter[str],
        excluded_tmdb: set[int],
        excluded_titles: set[str],
    ) -> list[tuple[int, TmdbMovie]]:
        """Resolve proposed titles through TMDB search, caching misses and counting drops."""
        resolved: list[tuple[int, TmdbMovie]] = []
        proposed_ids: set[int] = set()
        with self._db() as conn:
            for title, year, _reason in proposals:
                match = self._match_title(conn, title, year)
                if match is None:
                    drops["unresolved"] += 1
                    continue
                if match.tmdb_id in excluded_tmdb or plain(match.title) in excluded_titles:
                    drops["excluded"] += 1
                    continue
                if match.tmdb_id in proposed_ids:
                    drops["duplicate"] += 1
                    continue
                proposed_ids.add(match.tmdb_id)
                resolved.append((match.tmdb_id, match))
        return resolved

    def _match_title(self, conn: sqlite3.Connection, title: str, year: int | None) -> TmdbMovie | None:
        """The TMDB film a named title means: a matching title, within a year when one is given.

        No match is cached in `tmdb_miss`; a failed search is not.
        """
        now = self.now()
        key = f"search:{title}:{year}"
        if library.get_tmdb_miss(conn, key, library.fresh_after(now, TMDB_MISS_MAX_AGE)):
            return None
        try:
            hits = self.tmdb.search(title, None)
        except TmdbError as e:
            log.warning("TMDB search %r skipped: %s", title, e)
            return None
        for hit in hits:
            if hit_matches(hit.title, hit.year, title, year):
                return hit
        library.put_tmdb_miss(conn, key, now)
        conn.commit()
        return None

    def _match_anchor(self, title: str, year: int | None) -> int | None:
        with self._db() as conn:
            match = self._match_title(conn, title, year)
        return match.tmdb_id if match is not None else None

    def _rank(
        self,
        profile: str,
        shortlist: dict[Slot, list[RankLine]],
        *,
        extra: str | None = None,
    ) -> dict[Slot, list[tuple[int, str]]]:
        slot_names = {"new": "New", "gem": "Gem", "classic": "Classic"}
        sections: list[str] = []
        for slot in SLOTS:
            body = "\n".join(
                f"{line.tmdb_id}. {line.title} ({line.year or '?'}) — "
                f"{line.director or 'unknown director'} — {', '.join(line.keywords[:3])}"
                for line in shortlist.get(slot, [])
            ) or "(none)"
            sections.append(f"{slot_names[slot]} candidates:\n{body}")
        system = (
            "You write short film recommendation reasons for a user. Reply with one JSON object only. "
            "For every candidate, write one sentence on why it fits the user's taste."
        )
        user = (
            f"Taste profile:\n{profile}\n\n"
            + "\n\n".join(sections)
            + (f"\n\n{extra}" if extra else "")
            + "\n\nUse only the listed ids. Give a one-sentence reason for each candidate; "
            "the order does not matter.\n"
            "Reply as {\"ranking\":{\"new\":[{\"id\":int,\"reason\":str}],"
            "\"gem\":[{\"id\":int,\"reason\":str}],\"classic\":[{\"id\":int,\"reason\":str}]}}."
        )
        data = self.llm.complete_json(system, user)
        ids = {slot: [line.tmdb_id for line in shortlist.get(slot, [])] for slot in SLOTS}
        return parse_ranking(data, ids)

    def _refill(self) -> None:
        """Replenish the recommendation pool: gather, budget availability checks, bank and rank."""
        subscribed = self._subscribed_ids()
        excluded_tmdb, excluded_titles = self._collect_exclusions()
        with self._db() as conn:
            index = library.refill_count(conn)
            seeds = rotate(
                library.seed_films(conn), index, SEED_LIMIT, key=lambda r: r["tmdb_id"]
            )
            want_rows = library.want_films(conn)
            existing_pool = library.pool_film_ids(conn)
            watched = library.watched_films(conn) if not seeds else None
        if not seeds and not any(
            is_positive(r["rating"], bool(r["liked"]), bool(r["abandoned"])) for r in (watched or ())
        ):
            # No 5★ seed and no liked/3★+ film: there is no taste to learn from, so any refill is empty.
            raise ValueError("Rate a few films first")
        wants = {row["tmdb_id"]: row for row in want_rows}
        diary_films = self._diary_films(want_rows)
        weights = build_weights(diary_films)
        seeds_by_love = love_seeds(
            [f for f in diary_films if not f.want], self.config.favourite_directors
        )
        today = datetime.fromisoformat(self.now()).date()
        gathered = gather(
            self.tmdb,
            seeds,
            weights,
            self.config,
            today,
            excluded_tmdb,
            list(seeds_by_love),
            page=1 + index % DISCOVER_PAGES,
        )
        if gathered is None:
            raise ValueError("TMDB unavailable: cannot refill the pool")
        movies, gather_excluded, love_origin = gathered
        all_neighbours: set[int] = set()
        neighbour_ids: dict[int, float] = {}
        if self.neighbors is not None:
            positives = [
                f.meta.tmdb_id
                for f in diary_films
                if not f.want and is_positive(f.rating, f.liked, f.abandoned)
            ]
            if positives:
                neighbour_seeds = rotate(positives, index, NEIGHBOUR_SEEDS, salt=1)
                found = neighbour_candidates(
                    (self.neighbors.for_film(t) for t in neighbour_seeds), PER_SEED
                )
                all_neighbours = set(found)
                neighbour_ids = {t: s for t, s in found.items() if t not in excluded_tmdb}
        neighbour_excluded = all_neighbours - set(neighbour_ids)
        with self._db() as conn:
            library.log_refill(conn, self.now(), set(movies) | gather_excluded | all_neighbours)
        drops: Counter[str] = Counter({reason: 0 for reason in DROP_REASONS})
        drops["excluded"] += len(gather_excluded) + len(neighbour_excluded - gather_excluded)
        loved_keywords = {
            f.meta.tmdb_id: {kid for kid, _ in f.meta.keywords}
            for f in diary_films
            if f.meta.tmdb_id in seeds_by_love
        }

        gathered_movies: dict[int, TmdbMovie] = {}
        for tmdb_id, movie in movies.items():
            if plain(movie.title) in excluded_titles:
                drops["excluded"] += 1
                continue
            gathered_movies[tmdb_id] = movie
        for tmdb_id, row in wants.items():
            if tmdb_id not in excluded_tmdb:
                gathered_movies.setdefault(tmdb_id, TmdbMovie(tmdb_id, row["title"], row["year"]))
        for tmdb_id in neighbour_ids:
            gathered_movies.setdefault(tmdb_id, TmdbMovie(tmdb_id, "", None))

        profile = self._build_profile()
        degraded = False
        proposals: list[tuple[str, int | None, str]] = []
        try:
            proposals = self._propose(profile)
        except DeepSeekError as e:
            log.warning("DeepSeek proposals unavailable: %s", e)
            degraded = True

        resolved_proposals = self._resolve_proposals(
            proposals, drops, excluded_tmdb, excluded_titles
        )

        metas = self._fill_meta(
            list(gathered_movies) + [tmdb_id for tmdb_id, _ in resolved_proposals]
        )

        candidates: dict[int, Candidate] = {}
        gathered_ids: set[int] = set()
        for tmdb_id, movie in gathered_movies.items():
            gathered_ids.add(tmdb_id)
            meta = metas.get(tmdb_id)
            if meta is None:
                drops["unresolved"] += 1
                continue
            candidates[tmdb_id] = Candidate(
                tmdb_id,
                movie.title,
                movie.year if movie.year is not None else _year(meta.release_date),
                meta,
                classify(meta, today, self.config),
                "tmdb",
                0.0,
                "",
            )
        for tmdb_id, movie in resolved_proposals:
            if tmdb_id in candidates:
                candidates[tmdb_id] = replace(candidates[tmdb_id], source="both")
                continue
            if tmdb_id in gathered_ids:
                continue
            meta = metas.get(tmdb_id)
            if meta is None:
                drops["unresolved"] += 1
                continue
            candidates[tmdb_id] = Candidate(
                tmdb_id, movie.title, movie.year, meta, classify(meta, today, self.config), "llm", 0.0, ""
            )

        if candidates:
            fits = self._taste_fits(candidates, diary_films, weights)

            def loved(candidate: Candidate) -> str | None:
                seed = love_origin.get(candidate.tmdb_id)
                if seed is None:
                    return None
                shared = loved_keywords.get(seed, set()) & {
                    kid for kid, _ in candidate.meta.keywords
                }
                return seeds_by_love[seed] if len(shared) >= LOVE_MIN_SHARED_KEYWORDS else None

            candidates = {
                tmdb_id: replace(
                    candidate,
                    taste=fits.get(tmdb_id, 0.0),
                    love=loved(candidate),
                    want=_want_label(wants[tmdb_id]) if tmdb_id in wants else None,
                )
                for tmdb_id, candidate in candidates.items()
            }

        banked = self._bank_candidates(
            candidates,
            pool="normal",
            drops=drops,
            existing_pool=existing_pool,
            excluded_tmdb=excluded_tmdb,
            excluded_titles=excluded_titles,
            subscribed=subscribed,
        )
        self._finish_refill(banked, drops, degraded=degraded)

    def _taste_fits(
        self,
        candidates: dict[int, Candidate],
        diary_films: Sequence[DiaryFilm],
        weights: Weights,
    ) -> dict[int, float]:
        scorer = self._ranker(diary_films)
        if scorer is not None:
            probs = scorer([c.meta for c in candidates.values()])
            return {tmdb_id: round(100.0 * probs[tmdb_id], 1) for tmdb_id in candidates}
        return normalized_fits([c.meta for c in candidates.values()], weights)

    def _finish_refill(
        self,
        banked: list[library.PoolRow],
        drops: Counter[str],
        *,
        degraded: bool,
        mood_context: str | None = None,
        mood_started: str | None = None,
    ) -> bool:
        ranked_rows = self._rank_pool(banked, degraded=degraded, mood_context=mood_context)
        if self._note == DEGRADED_NOTE:
            degraded = True
        if degraded:
            self._note = DEGRADED_NOTE
        self._last_stats = {
            "drops": {reason: drops[reason] for reason in DROP_REASONS},
            "slots": {slot: 0 for slot in SLOTS},
            "degraded": degraded,
        }
        with self._db() as conn:
            if mood_started is not None:
                current = library.get_mood(conn)
                if current is None or current["created_at"] != mood_started:
                    return False
            library.bank_pool_films(conn, ranked_rows)
            cutoff = self._future(-self.config.pool_max_age_days)
            library.drop_stale_pool(conn, cutoff)
        return True

    def _bank_candidates(
        self,
        candidates: dict[int, Candidate],
        *,
        pool: str,
        drops: Counter[str],
        existing_pool: set[int],
        excluded_tmdb: set[int],
        excluded_titles: set[str],
        subscribed: list[str],
    ) -> list[library.PoolRow]:
        existing_pool_tmdb: set[int] = set()
        with self._db() as conn:
            for tmdb_id in candidates:
                film_id = library.film_id_for_tmdb(conn, tmdb_id)
                if film_id is not None and film_id in existing_pool:
                    existing_pool_tmdb.add(tmdb_id)

        sizes = slot_sizes(self.config)
        budget = {
            slot: (self.config.refill_budget * sizes[slot]) // self.config.chunk_size
            for slot in SLOTS
        }
        target = {
            slot: (self.config.pool_target * sizes[slot]) // self.config.chunk_size
            for slot in SLOTS
        }
        banked: list[library.PoolRow] = []
        banked_per_slot: dict[Slot, int] = {slot: 0 for slot in SLOTS}
        used: set[int] = set()
        # One connection across the availability loop (commit per created film, like pool row creation):
        # offer-cache reads/writes and film creation all happen here instead of reopening per candidate.
        with self._db() as conn:
            for slot in SLOTS:
                if len(banked) >= self.config.pool_target:
                    break
                in_slot = sorted(
                    (c for c in candidates.values() if c.slot == slot),
                    key=lambda c: (-c.code_score, c.tmdb_id),
                )
                checked = 0
                for c in in_slot:
                    if banked_per_slot[slot] >= target[slot] or len(banked) >= self.config.pool_target:
                        break
                    if c.tmdb_id in used or c.tmdb_id in existing_pool_tmdb:
                        continue
                    # The budget caps JustWatch lookups and neighbour title fills: cached offers are free,
                    # so known-unavailable top scorers cannot starve the rest of the slot refill.
                    cached = self._cached_offers(conn, c)
                    if cached is None:
                        if checked >= budget[slot]:
                            continue
                        checked += 1
                        if not c.title:
                            titled = self._titled(conn, c)
                            if titled is None:
                                drops["unresolved"] += 1
                                continue
                            c = titled
                            if plain(c.title) in excluded_titles:
                                drops["excluded"] += 1
                                continue
                    found = cached or self._lookup_offers(conn, c)
                    if found is None:
                        drops["unresolved"] += 1
                        continue
                    resolved, offers = found
                    if resolved.tmdb_id in excluded_tmdb or plain(resolved.title) in excluded_titles:
                        drops["excluded"] += 1
                        continue
                    if resolved.tmdb_id in used:
                        drops["duplicate"] += 1
                        continue
                    avail = self._ranked_services(conn, resolved, offers, subscribed)
                    if not avail:
                        drops["unavailable"] += 1
                        continue
                    used.add(c.tmdb_id)
                    used.add(resolved.tmdb_id)
                    row = self._pool_row(conn, c, resolved, avail, existing_pool, pool=pool)
                    if row is None:
                        drops["duplicate"] += 1
                        continue
                    existing_pool.add(row.film_id)
                    existing_pool_tmdb.add(c.tmdb_id)
                    banked_per_slot[slot] += 1
                    banked.append(row)
        return banked

    def _refill_mood(self, query: MoodQuery, prompt: str, started: str) -> list[str]:
        """Gather, filter/loosen, score and bank candidates for the active mood."""
        subscribed = self._subscribed_ids()
        excluded_tmdb, excluded_titles = self._collect_exclusions()
        with self._db() as conn:
            existing_pool = library.pool_film_ids(conn)
        diary_films = self._diary_films(())
        weights = build_weights(diary_films)
        today = datetime.fromisoformat(self.now()).date()
        movies = gather_mood(self.tmdb, query, excluded_tmdb)
        if movies is None:
            raise ValueError("TMDB unavailable: cannot refill the mood pool")

        gathered_movies: dict[int, TmdbMovie] = {}
        drops: Counter[str] = Counter({reason: 0 for reason in DROP_REASONS})
        for tmdb_id, movie in movies.items():
            if tmdb_id in excluded_tmdb:
                drops["excluded"] += 1
                continue
            if movie.title and plain(movie.title) in excluded_titles:
                drops["excluded"] += 1
                continue
            gathered_movies[tmdb_id] = movie
        if self.neighbors is not None and query.anchor_ids:
            with self._db() as conn:
                found = neighbour_candidates(
                    (
                        self.neighbors.for_film(t, conn=conn)
                        for t in query.anchor_ids[:NEIGHBOUR_SEEDS]
                    ),
                    PER_SEED,
                )
            for tmdb_id, _score in found.items():
                if tmdb_id in excluded_tmdb:
                    drops["excluded"] += 1
                    continue
                gathered_movies.setdefault(tmdb_id, TmdbMovie(tmdb_id, "", None))

        degraded = False
        proposals: list[tuple[str, int | None, str]] = []
        try:
            proposals = self._propose(
                "", mood=self._mood_description(prompt, query)
            )
        except DeepSeekError as e:
            log.warning("DeepSeek proposals unavailable: %s", e)
            degraded = True
        resolved_proposals = self._resolve_proposals(
            proposals, drops, excluded_tmdb, excluded_titles
        )
        resolved_movies = {tmdb_id: movie for tmdb_id, movie in resolved_proposals}
        all_ids = list(dict.fromkeys([*gathered_movies, *resolved_movies]))
        metas = self._fill_meta(all_ids)
        # A set surfaces only when the mood pool holds a full chunk; loosen until banking gets there,
        # otherwise the drained pool would trigger the same empty refill forever.
        needed = max(self.config.chunk_size, self.config.pool_floor)
        with self._db() as conn:
            pooled = library.pool_count(conn, "mood")
        drops["unresolved"] += sum(1 for tmdb_id in all_ids if tmdb_id not in metas)
        banked: list[library.PoolRow] = []
        loosened: list[str] = []
        for k in range(len(LOOSEN_ORDER) + 1):
            loose = frozenset(LOOSEN_ORDER[:k])
            survivors = {
                tmdb_id
                for tmdb_id in all_ids
                if (meta := metas.get(tmdb_id)) is not None and filters_ok(meta, query, loose)
            }
            if len(survivors) < needed:
                continue
            candidates = self._mood_candidates(
                query, loose, [t for t in all_ids if t in survivors], metas, gathered_movies,
                resolved_movies, diary_films, weights, today,
            )
            banked += self._bank_candidates(
                candidates,
                pool="mood",
                drops=drops,
                existing_pool=existing_pool,
                excluded_tmdb=excluded_tmdb,
                excluded_titles=excluded_titles,
                subscribed=subscribed,
            )
            if pooled + len(banked) >= needed:
                loosened = [loosen_label(query, step) for step in LOOSEN_ORDER[:k]]
                break
        else:
            raise ValueError("nothing available for that mood")

        if not self._finish_refill(
            banked, drops, degraded=degraded, mood_context=prompt, mood_started=started
        ):
            return []
        return loosened

    def _mood_candidates(
        self,
        query: MoodQuery,
        loose: frozenset[str],
        survivors: list[int],
        metas: dict[int, library.FilmMeta],
        gathered_movies: dict[int, TmdbMovie],
        resolved_movies: dict[int, TmdbMovie],
        diary_films,
        weights,
        today,
    ) -> dict[int, Candidate]:
        candidates: dict[int, Candidate] = {}
        for tmdb_id in survivors:
            meta = metas[tmdb_id]
            movie = gathered_movies.get(tmdb_id) or resolved_movies[tmdb_id]
            source: Source = (
                "both"
                if tmdb_id in gathered_movies and tmdb_id in resolved_movies
                else "tmdb"
                if tmdb_id in gathered_movies
                else "llm"
            )
            candidates[tmdb_id] = Candidate(
                tmdb_id,
                movie.title,
                movie.year if movie.year is not None else _year(meta.release_date),
                meta,
                classify(meta, today, self.config),
                source,
                0.0,
                "",
            )

        if candidates:
            fits = self._taste_fits(candidates, diary_films, weights)
            mood_query = replace(query, vibe=None) if "vibe" in loose else query
            mood_fits: dict[int, float] = {}
            if mood_query.anchors or mood_query.vibe:
                try:
                    embedder = self._get_embedder()
                    with self._db() as conn:
                        mood_fits, new_vectors = mood_fit_scores(
                            {tmdb_id: c.meta for tmdb_id, c in candidates.items()},
                            mood_query,
                            embedder,
                            art.get_embeddings(conn, candidates),
                        )
                        art.put_embeddings(conn, new_vectors)
                except Exception as e:
                    log.warning("mood fit unavailable: %s", e)
            candidates = {
                tmdb_id: replace(
                    candidate,
                    taste=blend(fits.get(tmdb_id, 0.0), mood_fits.get(tmdb_id, 0.0)),
                )
                for tmdb_id, candidate in candidates.items()
            }
        return candidates

    def _get_embedder(self) -> Embedder:
        if self._embedder_obj is None:
            self._embedder_obj = self._embedder_factory()
        return self._embedder_obj

    def _fetch_poster(self, tmdb_id: int) -> str | None:
        """Poster URL from TMDB; None when it cannot be fetched (card shows initials).

        Prefers the poster already captured by ``_fill_meta`` (its details call
        carries poster_url) so banked films get artwork without an extra API call.
        """
        if tmdb_id in self._posters:
            return self._posters[tmdb_id]
        try:
            poster = self.tmdb.details(tmdb_id).poster_url
            self._posters[tmdb_id] = poster
            return poster
        except TmdbError as e:
            log.warning("no TMDB poster for %s: %s", tmdb_id, e)
            return None

    def _titled(self, conn: sqlite3.Connection, candidate: Candidate) -> Candidate | None:
        """Fill a candidate's title/year (neighbour entries carry none) from its film row or TMDB."""
        if candidate.title:
            return candidate
        film = library.get_film_by_tmdb(conn, candidate.tmdb_id)
        if film is not None:
            return replace(
                candidate, title=film["title"], year=candidate.year or film["year"]
            )
        try:
            details = self.tmdb.details(candidate.tmdb_id)
        except TmdbError as e:
            log.warning("TMDB details %s skipped: %s", candidate.tmdb_id, e)
            return None
        self._posters[details.tmdb_id] = details.poster_url
        return replace(candidate, title=details.title, year=candidate.year or details.year)

    def _cached_offers(
        self, conn: sqlite3.Connection, candidate: Candidate
    ) -> tuple[ResolvedFilm, list[StreamOffer]] | None:
        """Offers from the fresh offer cache, or None when a JustWatch lookup is needed."""
        film = library.get_film_by_tmdb(conn, candidate.tmdb_id)
        if film is None or film["justwatch_id"] is None:
            return None
        stored = offer_store.fresh(conn, film["justwatch_id"], self.now())
        if stored is None:
            return None
        offers = stored.offers
        resolved = ResolvedFilm(
            tmdb_id=candidate.tmdb_id,
            title=film["title"],
            year=film["year"],
            justwatch_id=film["justwatch_id"],
            available=tuple(sorted(offered_services(offers))),
            poster_url=film["poster_url"] or self._fetch_poster(candidate.tmdb_id),
        )
        return resolved, offers

    def _lookup_offers(
        self, conn: sqlite3.Connection, candidate: Candidate
    ) -> tuple[ResolvedFilm, list[StreamOffer]] | None:
        found = resolve_pick_offers(self.justwatch, candidate.title, candidate.year)
        if found is None:
            return None
        resolved, offers = found
        # Fetch the poster here (no write lock is held: this runs before the
        # offers.store write below), so newly banked films get artwork.
        poster = self._fetch_poster(candidate.tmdb_id)
        resolved = replace(resolved, poster_url=poster)
        # Link the film row so the next refill reads these offers from cache instead of JustWatch;
        # commit here, releasing the write lock before the next JustWatch network call.
        self._film_ids[resolved.tmdb_id] = cache_pick_offers(conn, resolved, offers, self.now())
        conn.commit()
        return resolved, list(offers)

    def _pool_row(
        self,
        conn: sqlite3.Connection,
        candidate: Candidate,
        resolved: ResolvedFilm,
        avail: tuple[str, ...],
        existing_pool: set[int],
        *,
        pool: str = "normal",
    ) -> library.PoolRow | None:
        film_id = self._film_for(conn, resolved)
        if film_id in existing_pool:
            return None
        if candidate.want is not None:
            label = candidate.want
        elif candidate.love is not None:
            label = f"Because you loved {candidate.love}"
        else:
            label = None
        return library.PoolRow(
            film_id=film_id,
            tmdb_id=candidate.tmdb_id,
            title=resolved.title,
            year=resolved.year,
            slot=candidate.slot,
            source=candidate.source,
            taste_score=candidate.taste,
            code_score=candidate.code_score,
            reason=label,
            available=", ".join(avail) or None,
            gathered_at=self.now(),
            pool=pool,
        )

    def _film_for(self, conn: sqlite3.Connection, resolved: ResolvedFilm) -> int:
        film_id = self._film_ids.get(resolved.tmdb_id)
        if film_id is None:
            film_id = self._film_ids[resolved.tmdb_id] = link_resolved_film(conn, resolved)
            conn.commit()
        return film_id

    def _ranked_services(
        self, conn: sqlite3.Connection, resolved: ResolvedFilm, offers: list[StreamOffer], subscribed: Sequence[str]
    ) -> tuple[str, ...]:
        """Subscribed services for a card, in the same order search and the film screen use."""
        links = [
            Link(s, cid, mt, "auto") for s, (cid, mt) in self.pluto.offer_links(offers, subscribed).items()
        ]
        if resolved.tmdb_id is not None:
            links += library.links_by_tmdb(conn, [resolved.tmdb_id]).get(resolved.tmdb_id, [])
        return tuple(ranked_service_names(subscribed, links, set(resolved.available)))

    def _rank_pool(
        self,
        rows: Sequence[library.PoolRow],
        *,
        degraded: bool = False,
        mood_context: str | None = None,
    ) -> list[library.PoolRow]:
        if not rows:
            return []
        metas = self._fill_meta([r.tmdb_id for r in rows if r.tmdb_id is not None])
        rank_lines: dict[Slot, list[RankLine]] = {slot: [] for slot in SLOTS}
        for row in rows:
            if row.tmdb_id is None:
                continue
            meta = metas.get(row.tmdb_id)
            rank_lines[row.slot].append(  # type: ignore[index]
                RankLine(
                    tmdb_id=row.tmdb_id,
                    title=row.title,
                    year=row.year,
                    director=meta.directors[0][1] if meta and meta.directors else None,
                    keywords=tuple(name for _, name in meta.keywords) if meta else (),
                )
            )
        ranking: dict[Slot, list[tuple[int, str]]] | None = None
        if not degraded:
            profile = self._build_profile()
            extra = f"Mood: {mood_context}" if mood_context else None
            try:
                ranking = self._rank(profile, rank_lines, extra=extra)
            except DeepSeekError as e:
                log.warning("DeepSeek reasons unavailable: %s", e)
                degraded = True
        reasons: dict[int, str] = {}
        if ranking is not None:
            for slot in SLOTS:
                for tmdb_id, reason in ranking.get(slot, []):
                    if reason:
                        reasons[tmdb_id] = reason
        if not reasons:
            degraded = True
        if degraded:
            self._note = DEGRADED_NOTE
        out: list[library.PoolRow] = []
        for row in rows:
            meta = metas.get(row.tmdb_id) if row.tmdb_id is not None else None
            code_reason = self._code_reason(meta) if meta is not None else None
            base_reason = reasons.get(row.tmdb_id) or code_reason
            prefix = row.reason
            if prefix and base_reason:
                final_reason = f"{prefix} · {base_reason}"
            else:
                final_reason = prefix or base_reason
            out.append(row._replace(reason=final_reason))
        return out
