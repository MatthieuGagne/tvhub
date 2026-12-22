"""On-demand hybrid recommendations: TMDB candidates, diary taste scoring and DeepSeek ranking."""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal

from . import db, library
from .config import RecommendConfig, TursoConfig
from .deepseek import DeepSeekError
from .errors import Conflict, NotFound
from .justwatch import JustWatch
from .models import LogRequest, StreamOffer
from .pools import SEED_LIMIT, gather
from .resolver import offered_services, rule_for
from .slots import SLOTS, Slot, classify, fill, slot_sizes
from .taste import (
    GENRE_FADE_DAYS,
    DiaryFilm,
    build_weights,
    genre_penalties,
    genre_penalty,
    love_seeds,
    normalized_fits,
)
from .text import plain
from .tmdb import Tmdb, TmdbError, TmdbMovie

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
    return "On your Want list" if row["source"] is None else f"From {row['source']}"


def _labelled(candidate: "Candidate") -> "Candidate":
    if candidate.want is not None:
        return replace(candidate, reason=f"{candidate.want} · {candidate.reason}")
    if candidate.love is not None:
        return replace(candidate, reason=f"Because you loved {candidate.love} · {candidate.reason}")
    return candidate


def rank_score(rank: int, n: int) -> float:
    if n <= 1:
        return 100.0
    return 100.0 * (1.0 - (rank - 1) / (n - 1))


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
    boost: float
    llm_rank: float | None
    reason: str
    # Loved film by a favourite director that led TMDB to this candidate ("Because you loved X").
    love: str | None = None
    # Points lost to recent "Not my genre" answers (spec §11.2).
    penalty: float = 0.0
    # Label when the film is a "Want it" answer or on a want playlist ("On your Want list", "From <playlist>").
    want: str | None = None

    @property
    def code_score(self) -> float:
        return min(100.0, self.taste + self.boost) - self.penalty

    @property
    def score(self) -> float:
        if self.llm_rank is None:
            return round(self.code_score, 1)
        return round(0.5 * self.code_score + 0.5 * self.llm_rank, 1)


# A refresh makes two LLM calls (120 s timeout each) plus TMDB and JustWatch lookups; one still 'running'
# after this long was interrupted (server restart, deploy, crash) and is failed so Refresh works again.
REFRESH_TIMEOUT = timedelta(minutes=15)

# Days before a cached TMDB metadata row is refetched.
META_MAX_AGE = timedelta(days=30)
META_WORKERS = 8

DROP_REASONS: tuple[str, ...] = ("excluded", "unresolved", "unavailable", "below_floor", "duplicate")

DEGRADED_NOTE = "AI ranking unavailable: ranked by taste only."
# Availability checks stop after this many candidates per slot seat,
# bounding JustWatch calls when most candidates are not on a subscribed service.
RESERVE_FACTOR = 10
# "Because you loved X" is shown only when the candidate shares this many TMDB keywords with X.
LOVE_MIN_SHARED_KEYWORDS = 2


def titles_match(a: str, b: str) -> bool:
    def key(text: str) -> str:
        return " ".join(re.sub(r"[^a-z0-9]+", " ", plain(text)).split())
    return bool(a and b) and key(a) == key(b)


@dataclass(frozen=True)
class ResolvedFilm:
    tmdb_id: int
    title: str
    year: int | None
    justwatch_id: str
    available: tuple[str, ...]
    poster_url: str | None = None  # from TMDB, filled once the pick survives filtering


@dataclass(frozen=True)
class Pick:
    candidate: Candidate
    resolved: ResolvedFilm
    available: tuple[str, ...]


def _resolve_pick_offers(
    justwatch: JustWatch, title: str, year: int | None
) -> tuple[ResolvedFilm, tuple[StreamOffer, ...]] | None:
    hits = justwatch.search(title)
    match: tuple[Any, Sequence[StreamOffer]] | None = None
    for hit, offers in hits:
        if not titles_match(hit.title, title):
            continue
        if year is not None and hit.year is not None and abs(hit.year - year) > 1:
            continue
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
    found = _resolve_pick_offers(justwatch, title, year)
    return found[0] if found is not None else None


def _dump_offers(offers: Sequence[StreamOffer]) -> str:
    return json.dumps([asdict(offer) for offer in offers])


def _load_offers(raw: str) -> list[StreamOffer]:
    return [StreamOffer(**item) for item in json.loads(raw)]


class RecommendationEngine:
    def __init__(
        self,
        db_path: Path,
        justwatch: JustWatch,
        tmdb: Tmdb,
        llm: Any,
        config: RecommendConfig,
        *,
        now: Callable[[], str] | None = None,
        turso: TursoConfig | None = None,
    ) -> None:
        self.db_path = db_path
        self.turso = turso
        self.justwatch = justwatch
        self.tmdb = tmdb
        self.llm = llm
        self.config = config
        self._note: str | None = None
        self._last_stats: dict[str, Any] | None = None
        self._film_ids: dict[int, int] = {}
        self.now = now or (lambda: datetime.now(timezone.utc).isoformat(timespec="seconds"))

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        conn = db.connect(self.db_path, self.turso)
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _subscribed_ids(self) -> list[str]:
        with self._db() as conn:
            return library.subscribed_ids(conn)

    def _future(self, days: int) -> str:
        return (datetime.fromisoformat(self.now()) + timedelta(days=days)).isoformat(timespec="seconds")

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
        self.run_refresh(batch_id)
        return self.latest()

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
        if running is not None:
            status = "running"
        elif attempt is not None:
            status = attempt["status"]
        else:
            status = None
        last_error = attempt["error"] if attempt is not None and attempt["status"] == "failed" else None
        batch = dict(ok) if ok else None
        if batch is not None and batch["stats"] is not None:
            batch["stats"] = json.loads(batch["stats"])
        return {
            "status": status,
            "error": last_error,
            "last_error": last_error,
            "batch": batch,
            "items": items,
            "maybe_later": maybe_later,
        }

    def feedback(
        self, item_id: int, status: Literal["seen", "not_seen", "dismissed"], req: LogRequest | None = None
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
            entry_id = None
            if status == "seen":
                assert req is not None
                entry_id = library.add_diary_entry(conn, item["film_id"], req, origin="app")
            library.set_recommendation_feedback(conn, item_id, status, now)
            expires_at = None if status in ("seen", "dismissed") else self._future(self.config.cooldown_days)
            library.upsert_recommendation_exclusion(conn, item["film_id"], status, now, expires_at)
            if status == "seen":
                library.add_seen_film(conn, item["film_id"], "feedback", now)
        result: dict[str, Any] = {}
        if status == "seen":
            assert entry_id is not None
            result = {"diary_entry_id": entry_id, "lb_sync_state": "pending"}
        with self._db() as conn:
            updated = library.get_recommendation_item(conn, item_id)
        return {"item": dict(updated) if updated else None, **result}

    def set_reason(self, item_id: int, reason: Literal["known", "genre", "mood", "weak"]) -> dict:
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
        self._note = None
        self._last_stats = None
        stats: dict | None = None
        try:
            picks, stats = self._run(batch_id)
            self._persist(batch_id, picks, stats)
        except Exception as e:
            log.warning("recommendation refresh %d failed: %s", batch_id, e)
            failed_stats = stats if stats is not None else self._last_stats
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

    def _run(self, batch_id: int) -> tuple[list[Pick], dict]:
        subscribed = self._subscribed_ids()
        excluded_tmdb, excluded_titles = self._collect_exclusions()
        with self._db() as conn:
            seeds = library.seed_films(conn, SEED_LIMIT)
            want_rows = library.want_films(conn)
        wants = {row["tmdb_id"]: row for row in want_rows}
        diary_films = self._diary_films(want_rows)
        weights = build_weights(diary_films)
        seeds_by_love = love_seeds(
            [f for f in diary_films if not f.want], self.config.favourite_directors
        )
        penalties = self._genre_penalties()
        today = datetime.fromisoformat(self.now()).date()
        gathered = gather(self.tmdb, seeds, weights, self.config, today, excluded_tmdb, list(seeds_by_love))
        loved_keywords = {
            f.meta.tmdb_id: {kid for kid, _ in f.meta.keywords}
            for f in diary_films
            if f.meta.tmdb_id in seeds_by_love
        }
        if gathered is None:
            raise ValueError("TMDB unavailable: cannot build recommendations")
        movies, gather_drops, love_origin = gathered
        drops: Counter[str] = Counter({reason: 0 for reason in DROP_REASONS})
        drops.update(gather_drops)

        gathered_movies: dict[int, TmdbMovie] = {}
        for tmdb_id, movie in movies.items():
            if plain(movie.title) in excluded_titles:
                drops["excluded"] += 1
                continue
            gathered_movies[tmdb_id] = movie
        for tmdb_id, row in wants.items():
            if tmdb_id not in excluded_tmdb:
                gathered_movies.setdefault(tmdb_id, TmdbMovie(tmdb_id, row["title"], row["year"]))

        profile = self._build_profile()
        degraded = False
        proposals: list[tuple[str, int | None, str]] = []
        try:
            proposals = self._propose(profile)
        except DeepSeekError as e:
            log.warning("DeepSeek proposals unavailable: %s", e)
            degraded = True

        proposed_ids: set[int] = set()
        resolved_proposals: list[tuple[int, TmdbMovie]] = []
        if not degraded:
            for title, year, _reason in proposals:
                try:
                    hits = self.tmdb.search(title, None)
                except TmdbError as e:
                    log.warning("TMDB search %r skipped: %s", title, e)
                    drops["unresolved"] += 1
                    continue
                match = None
                for hit in hits:
                    if not titles_match(hit.title, title):
                        continue
                    if year is not None and hit.year is not None and abs(hit.year - year) > 1:
                        continue
                    match = hit
                    break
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
                resolved_proposals.append((match.tmdb_id, match))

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
            slot = classify(meta, today, self.config, floor=tmdb_id not in wants)
            if slot is None:
                drops["below_floor"] += 1
                continue
            candidates[tmdb_id] = Candidate(
                tmdb_id, movie.title, movie.year, meta, slot, "tmdb", 0.0, 0.0, None, ""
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
            slot = classify(meta, today, self.config)
            if slot is None:
                drops["below_floor"] += 1
                continue
            candidates[tmdb_id] = Candidate(
                tmdb_id, movie.title, movie.year, meta, slot, "llm", 0.0, 0.0, None, ""
            )

        if candidates:
            fits = normalized_fits([c.meta for c in candidates.values()], weights)

            def loved(candidate: Candidate) -> str | None:
                seed = love_origin.get(candidate.tmdb_id)
                if seed is None:
                    return None
                shared = loved_keywords.get(seed, set()) & {kid for kid, _ in candidate.meta.keywords}
                return seeds_by_love[seed] if len(shared) >= LOVE_MIN_SHARED_KEYWORDS else None

            candidates = {
                tmdb_id: replace(
                    candidate,
                    taste=fits.get(tmdb_id, 0.0),
                    love=loved(candidate),
                    penalty=genre_penalty(candidate.meta.genres, penalties),
                    want=_want_label(wants[tmdb_id]) if tmdb_id in wants else None,
                )
                for tmdb_id, candidate in candidates.items()
            }

        resolved_picks: dict[int, tuple[ResolvedFilm, tuple[str, ...]]] = {}
        picked_tmdb_ids: set[int] = set()

        def available(candidate: Candidate) -> bool:
            resolved = resolve_pick(self.justwatch, candidate.title, candidate.year)
            if resolved is None:
                drops["unresolved"] += 1
                return False
            if resolved.tmdb_id in excluded_tmdb or plain(resolved.title) in excluded_titles:
                drops["excluded"] += 1
                return False
            if resolved.tmdb_id in picked_tmdb_ids:
                drops["duplicate"] += 1
                return False
            available_ids = tuple(sid for sid in resolved.available if sid in subscribed)
            if not available_ids:
                drops["unavailable"] += 1
                return False
            picked_tmdb_ids.add(resolved.tmdb_id)
            resolved_picks[candidate.tmdb_id] = (
                resolved,
                tuple(rule_for(sid).name for sid in available_ids),
            )
            return True

        # Availability is checked before ranking, in code-score order, so DeepSeek only ranks
        # films on a subscribed service: up to 3x the slot size, checking at most RESERVE_FACTOR x.
        sizes = slot_sizes(self.config)
        shortlists: dict[Slot, list[Candidate]] = {}
        for slot in SLOTS:
            in_slot = sorted(
                (c for c in candidates.values() if c.slot == slot),
                key=lambda c: (-c.code_score, c.tmdb_id),
            )
            shortlists[slot] = []
            for c in in_slot[: RESERVE_FACTOR * sizes[slot]]:
                if len(shortlists[slot]) >= 3 * sizes[slot]:
                    break
                if available(c):
                    shortlists[slot].append(c)
        shortlist_ids = {slot: [c.tmdb_id for c in shortlists[slot]] for slot in SLOTS}

        rank_lines: dict[Slot, list[RankLine]] = {
            slot: [
                RankLine(
                    tmdb_id=c.tmdb_id,
                    title=c.title,
                    year=c.year,
                    director=c.meta.directors[0][1] if c.meta.directors else None,
                    keywords=tuple(name for _, name in c.meta.keywords),
                )
                for c in shortlists[slot]
            ]
            for slot in SLOTS
        }
        ranking: dict[Slot, list[tuple[int, str]]] = {}
        if not degraded:
            try:
                ranking = self._rank(profile, rank_lines)
            except DeepSeekError as e:
                log.warning("DeepSeek ranking unavailable: %s", e)
                degraded = True

        if degraded:
            self._note = DEGRADED_NOTE
            candidates = {
                tmdb_id: replace(candidate, reason=self._code_reason(candidate.meta))
                for tmdb_id, candidate in candidates.items()
            }
        else:
            scored: dict[int, tuple[float, str]] = {}
            for slot in SLOTS:
                entries = ranking.get(slot, [])
                n = len(entries)
                for rank, (tmdb_id, reason) in enumerate(entries, 1):
                    scored[tmdb_id] = (rank_score(rank, n), reason)
            updated: dict[int, Candidate] = {}
            for tmdb_id, candidate in candidates.items():
                if tmdb_id in scored:
                    llm_rank, reason = scored[tmdb_id]
                    updated[tmdb_id] = replace(
                        candidate,
                        llm_rank=llm_rank,
                        reason=reason or self._code_reason(candidate.meta),
                    )
                else:
                    updated[tmdb_id] = replace(
                        candidate, llm_rank=0.0, reason=self._code_reason(candidate.meta)
                    )
            candidates = updated

        ranked: dict[Slot, list[Candidate]] = {
            slot: sorted(
                (_labelled(candidates[tmdb_id]) for tmdb_id in shortlist_ids[slot]),
                key=lambda c: (-c.score, c.tmdb_id),
            )
            for slot in SLOTS
        }
        chosen = fill(ranked, sizes, lambda c: c.score, lambda _c: True)
        chosen.sort(key=lambda c: (-c.score, c.tmdb_id))
        picks: list[Pick] = []
        for candidate in chosen:
            resolved, names = resolved_picks[candidate.tmdb_id]
            poster = self._poster(resolved.tmdb_id)
            if poster is not None:
                resolved = replace(resolved, poster_url=poster)
            picks.append(Pick(candidate=candidate, resolved=resolved, available=names))

        stats = {
            "drops": {reason: drops[reason] for reason in DROP_REASONS},
            "slots": {slot: sum(1 for p in picks if p.candidate.slot == slot) for slot in SLOTS},
            "degraded": degraded,
        }
        self._last_stats = stats
        log.info("recommendation batch %d stats: %s", batch_id, json.dumps(stats))
        if not picks:
            breakdown = ", ".join(f"{k}={v}" for k, v in sorted(stats["drops"].items()))
            raise ValueError(f"no recommendations could be resolved ({breakdown})")
        return picks, stats

    def _collect_exclusions(self) -> tuple[set[int], set[str]]:
        with self._db() as conn:
            return library.excluded_keys(conn, self.now())

    def _fill_meta(self, ids: Sequence[int | None]) -> dict[int, library.FilmMeta]:
        wanted = list(dict.fromkeys(i for i in ids if i is not None))
        if not wanted:
            return {}
        now = self.now()
        fresh_after = (datetime.fromisoformat(now) - META_MAX_AGE).isoformat(timespec="seconds")
        with self._db() as conn:
            cached = library.get_tmdb_meta(conn, wanted, fresh_after)
        missing = [tmdb_id for tmdb_id in wanted if tmdb_id not in cached]
        if missing:
            def fetch(tmdb_id: int) -> library.FilmMeta | None:
                try:
                    return library.FilmMeta.from_details(self.tmdb.details(tmdb_id))
                except TmdbError as e:
                    log.warning("TMDB details %s skipped: %s", tmdb_id, e)
                    return None

            fetched: dict[int, library.FilmMeta] = {}
            with ThreadPoolExecutor(max_workers=META_WORKERS) as executor:
                for meta in executor.map(fetch, missing):
                    if meta is not None:
                        fetched[meta.tmdb_id] = meta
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

    def _genre_penalties(self) -> dict[str, float]:
        now = datetime.fromisoformat(self.now())
        since = (now - timedelta(days=GENRE_FADE_DAYS)).isoformat(timespec="seconds")
        with self._db() as conn:
            rows = library.genre_feedback(conn, since)
        metas = self._fill_meta([row["tmdb_id"] for row in rows])
        answers = [
            (metas[row["tmdb_id"]].genres, (now - datetime.fromisoformat(row["feedback_at"])).total_seconds() / 86400)
            for row in rows
            if row["tmdb_id"] in metas
        ]
        return genre_penalties(answers)

    @staticmethod
    def _code_reason(meta: library.FilmMeta) -> str:
        parts: list[str] = []
        if meta.directors:
            parts.append(f"Directed by {meta.directors[0][1]}")
        if meta.keywords:
            parts.append(", ".join(name for _, name in meta.keywords[:2]))
        return " · ".join(parts)

    def _poster(self, tmdb_id: int) -> str | None:
        try:
            return self.tmdb.details(tmdb_id).poster_url
        except TmdbError as e:
            log.warning("no TMDB poster for %s: %s", tmdb_id, e)
            return None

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
        lines.append(
            "Taste summary: rates generously (4 stars is typical; 3 is a mild letdown). Core love is "
            "1970s-90s genre cinema with an auteur's hand: Carpenter, Cronenberg-adjacent body horror, "
            "Lynch, the Coens, Scorsese, Tarantino, Kubrick, P.T. Anderson, Verhoeven, Miller. Equally at "
            "home in severe art-house (Bergman, von Trier, Kieślowski) and landmark anime (Akira, Ghost in "
            "the Shell, Evangelion). Loves gonzo splatter and practical effects (Braindead, Evil Dead II, "
            "Battle Royale), muscular action with personality (Mad Max 2, Die Hard, First Blood, John Wick), "
            "and sincere crowd-pleasers. Enjoys cheap schlock and B-movies without needing them to be good. "
            "Lukewarm on late franchise sequels, sentimental fantasy, and slow, polished modern "
            "'elevated' arthouse/horror (Aftersun, The Lighthouse, It Follows, Ad Astra). "
            "Favour bold deep cuts with a distinctive director over safe famous titles."
        )
        return "\n".join(lines)

    def _propose(self, profile: str) -> list[tuple[str, int | None, str]]:
        system = (
            "You are a film recommendation engine. Reply with one JSON object only. "
            "Suggest feature films only (not TV series, miniseries, specials, concert films or documentaries). "
            "Include some bold, surprising deep cuts as well as strong fits."
        )
        user = (
            f"Taste profile:\n{profile}\n\n"
            "Propose about 40 feature films across the New (recent), Gem (lesser-known) "
            "and Classic (famous older) slots. Include bold, surprising deep cuts.\n"
            "Reply as {\"proposals\":[{\"title\":str,\"year\":int,\"reason\":str}]}."
        )
        return parse_proposals(self.llm.complete_json(system, user))

    def _rank(
        self, profile: str, shortlist: dict[Slot, list[RankLine]]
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
            "You rank film candidates for a user. Reply with one JSON object only. "
            "Rank the candidates in each slot by how well they fit the user's taste."
        )
        user = (
            f"Taste profile:\n{profile}\n\n"
            + "\n\n".join(sections)
            + "\n\nUse only the listed ids. Rank each slot separately by the user's taste.\n"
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
            seeds = library.seed_films(conn, SEED_LIMIT)
            want_rows = library.want_films(conn)
            existing_pool = library.pool_film_ids(conn)
        wants = {row["tmdb_id"]: row for row in want_rows}
        diary_films = self._diary_films(want_rows)
        weights = build_weights(diary_films)
        seeds_by_love = love_seeds(
            [f for f in diary_films if not f.want], self.config.favourite_directors
        )
        penalties = self._genre_penalties()
        today = datetime.fromisoformat(self.now()).date()
        gathered = gather(
            self.tmdb, seeds, weights, self.config, today, excluded_tmdb, list(seeds_by_love)
        )
        if gathered is None:
            raise ValueError("TMDB unavailable: cannot refill the pool")
        movies, _drops, _love_origin = gathered

        gathered_movies: dict[int, TmdbMovie] = {}
        for tmdb_id, movie in movies.items():
            if plain(movie.title) in excluded_titles:
                continue
            gathered_movies[tmdb_id] = movie
        for tmdb_id, row in wants.items():
            if tmdb_id not in excluded_tmdb:
                gathered_movies.setdefault(tmdb_id, TmdbMovie(tmdb_id, row["title"], row["year"]))

        profile = self._build_profile()
        proposals: list[tuple[str, int | None, str]] = []
        try:
            proposals = self._propose(profile)
        except DeepSeekError as e:
            log.warning("DeepSeek proposals unavailable: %s", e)

        resolved_proposals: list[tuple[int, TmdbMovie]] = []
        proposed_ids: set[int] = set()
        for title, year, _reason in proposals:
            try:
                hits = self.tmdb.search(title, None)
            except TmdbError as e:
                log.warning("TMDB search %r skipped: %s", title, e)
                continue
            match = None
            for hit in hits:
                if not titles_match(hit.title, title):
                    continue
                if year is not None and hit.year is not None and abs(hit.year - year) > 1:
                    continue
                match = hit
                break
            if match is None:
                continue
            if match.tmdb_id in excluded_tmdb or plain(match.title) in excluded_titles:
                continue
            if match.tmdb_id in proposed_ids:
                continue
            proposed_ids.add(match.tmdb_id)
            resolved_proposals.append((match.tmdb_id, match))

        metas = self._fill_meta(
            list(gathered_movies) + [tmdb_id for tmdb_id, _ in resolved_proposals]
        )

        candidates: dict[int, Candidate] = {}
        gathered_ids: set[int] = set()
        for tmdb_id, movie in gathered_movies.items():
            gathered_ids.add(tmdb_id)
            meta = metas.get(tmdb_id)
            if meta is None:
                continue
            slot = classify(meta, today, self.config, floor=tmdb_id not in wants)
            if slot is None:
                continue
            candidates[tmdb_id] = Candidate(
                tmdb_id, movie.title, movie.year, meta, slot, "tmdb", 0.0, 0.0, None, ""
            )
        for tmdb_id, movie in resolved_proposals:
            if tmdb_id in candidates:
                candidates[tmdb_id] = replace(candidates[tmdb_id], source="both")
                continue
            if tmdb_id in gathered_ids:
                continue
            meta = metas.get(tmdb_id)
            if meta is None:
                continue
            slot = classify(meta, today, self.config)
            if slot is None:
                continue
            candidates[tmdb_id] = Candidate(
                tmdb_id, movie.title, movie.year, meta, slot, "llm", 0.0, 0.0, None, ""
            )

        if candidates:
            fits = normalized_fits([c.meta for c in candidates.values()], weights)
            candidates = {
                tmdb_id: replace(
                    candidate,
                    taste=fits.get(tmdb_id, 0.0),
                    penalty=genre_penalty(candidate.meta.genres, penalties),
                    want=_want_label(wants[tmdb_id]) if tmdb_id in wants else None,
                )
                for tmdb_id, candidate in candidates.items()
            }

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
        fresh_after = self._future(-self.config.pool_max_age_days)
        # One connection across the availability loop (mirrors _persist's commit-per-film pattern):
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
                    if (
                        checked >= budget[slot]
                        or banked_per_slot[slot] >= target[slot]
                        or len(banked) >= self.config.pool_target
                    ):
                        break
                    if c.tmdb_id in used or c.tmdb_id in existing_pool_tmdb:
                        continue
                    checked += 1
                    found = self._resolve_for_refill(conn, c, fresh_after)
                    if found is None:
                        continue
                    resolved, _offers = found
                    if resolved.tmdb_id in excluded_tmdb or plain(resolved.title) in excluded_titles:
                        continue
                    if resolved.tmdb_id in used:
                        continue
                    avail = tuple(sid for sid in resolved.available if sid in subscribed)
                    if not avail:
                        continue
                    used.add(c.tmdb_id)
                    used.add(resolved.tmdb_id)
                    row = self._pool_row(conn, c, resolved, avail, existing_pool)
                    if row is None:
                        continue
                    existing_pool.add(row.film_id)
                    existing_pool_tmdb.add(c.tmdb_id)
                    banked_per_slot[slot] += 1
                    banked.append(row)

        ranked_rows = self._rank_pool(banked)
        with self._db() as conn:
            library.bank_pool_films(conn, ranked_rows)
            cutoff = self._future(-self.config.pool_max_age_days)
            library.drop_stale_pool(conn, cutoff)

    def _resolve_for_refill(
        self, conn: sqlite3.Connection, candidate: Candidate, fresh_after: str
    ) -> tuple[ResolvedFilm, list[StreamOffer]] | None:
        film = library.get_film_by_tmdb(conn, candidate.tmdb_id)
        if film is not None and film["justwatch_id"] is not None:
            raw = library.get_film_offer(conn, film["justwatch_id"], fresh_after)
            if raw is not None:
                offers = _load_offers(raw)
                resolved = ResolvedFilm(
                    tmdb_id=candidate.tmdb_id,
                    title=film["title"],
                    year=film["year"],
                    justwatch_id=film["justwatch_id"],
                    available=tuple(sorted(offered_services(offers))),
                    poster_url=film["poster_url"],
                )
                return resolved, offers
        found = _resolve_pick_offers(self.justwatch, candidate.title, candidate.year)
        if found is None:
            return None
        resolved, offers = found
        library.put_film_offer(conn, resolved.justwatch_id, _dump_offers(offers), self.now())
        return resolved, list(offers)

    def _pool_row(
        self,
        conn: sqlite3.Connection,
        candidate: Candidate,
        resolved: ResolvedFilm,
        avail: tuple[str, ...],
        existing_pool: set[int],
    ) -> library.PoolRow | None:
        film_id = self._film_ids.get(resolved.tmdb_id)
        if film_id is None:
            film_id = library.find_or_create_film(
                conn,
                title=resolved.title,
                year=resolved.year,
                tmdb_id=resolved.tmdb_id,
                justwatch_id=resolved.justwatch_id,
                poster_url=resolved.poster_url,
            )
            library.set_justwatch_match(conn, film_id, resolved.justwatch_id)
            if resolved.poster_url is not None:
                library.set_film_poster(conn, film_id, resolved.poster_url)
            conn.commit()
            self._film_ids[resolved.tmdb_id] = film_id
        if film_id in existing_pool:
            return None
        return library.PoolRow(
            film_id=film_id,
            tmdb_id=candidate.tmdb_id,
            title=resolved.title,
            year=resolved.year,
            slot=candidate.slot,
            source=candidate.source,
            taste_score=candidate.taste,
            director_boost=candidate.boost,
            genre_penalty=candidate.penalty,
            code_score=candidate.code_score,
            llm_rank_score=None,
            reason=None,
            available=", ".join(rule_for(sid).name for sid in avail) or None,
            gathered_at=self.now(),
        )

    def _rank_pool(self, rows: Sequence[library.PoolRow]) -> list[library.PoolRow]:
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
        profile = self._build_profile()
        try:
            ranking = self._rank(profile, rank_lines)
        except DeepSeekError as e:
            log.warning("DeepSeek ranking unavailable: %s", e)
            ranking = None
        scored: dict[int, tuple[float, str]] = {}
        if ranking is not None:
            for slot in SLOTS:
                entries = ranking.get(slot, [])
                n = len(entries)
                for rank, (tmdb_id, reason) in enumerate(entries, 1):
                    scored[tmdb_id] = (rank_score(rank, n), reason)
        out: list[library.PoolRow] = []
        for row in rows:
            meta = metas.get(row.tmdb_id) if row.tmdb_id is not None else None
            code_reason = self._code_reason(meta) if meta is not None else None
            if ranking is None:
                out.append(row._replace(llm_rank_score=None, reason=code_reason))
            elif row.tmdb_id in scored:
                llm_rank, reason = scored[row.tmdb_id]
                out.append(row._replace(llm_rank_score=llm_rank, reason=reason or code_reason))
            else:
                out.append(row._replace(llm_rank_score=0.0, reason=code_reason))
        return out

    def _persist(self, batch_id: int, picks: Sequence[Pick], stats: dict) -> None:
        now = self.now()
        expires_at = self._future(self.config.cooldown_days)
        rows: list[library.ItemRow] = []
        film_ids: list[int] = []
        # Film lookups/updates need their ids and commit per pick on one connection (one Turso sync),
        # so the final transaction stays three statements (items, shown exclusions, ok status).
        with self._db() as conn:
            for position, pick in enumerate(picks):
                candidate = pick.candidate
                resolved: ResolvedFilm = pick.resolved
                film_id = library.find_or_create_film(
                    conn,
                    title=resolved.title,
                    year=resolved.year,
                    tmdb_id=resolved.tmdb_id,
                    justwatch_id=resolved.justwatch_id,
                    poster_url=resolved.poster_url,
                )
                library.set_justwatch_match(conn, film_id, resolved.justwatch_id)
                if resolved.poster_url is not None:
                    library.set_film_poster(conn, film_id, resolved.poster_url)
                rows.append(
                    library.ItemRow(
                        position=position,
                        film_id=film_id,
                        title=resolved.title,
                        year=resolved.year,
                        poster_url=resolved.poster_url,
                        available=", ".join(pick.available) or None,
                        source=candidate.source,
                        score=candidate.score,
                        pool_score=None,
                        llm_confidence=None,
                        reason=candidate.reason,
                        slot=candidate.slot,
                        taste_score=candidate.taste,
                        director_boost=candidate.boost,
                        llm_rank_score=candidate.llm_rank,
                        vote_average=candidate.meta.vote_average,
                        vote_count=candidate.meta.vote_count,
                        genre_penalty=candidate.penalty,
                    )
                )
                film_ids.append(film_id)
                conn.commit()
        with self._db() as conn:
            library.add_recommendation_items(conn, batch_id, rows)
            library.upsert_recommendation_exclusions(conn, film_ids, "shown", now, expires_at)
            library.finish_recommendation_batch(
                conn, batch_id, "ok", note=self._note, stats=json.dumps(stats)
            )
