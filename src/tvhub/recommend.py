"""On-demand hybrid recommendations: LLM taste proposals + TMDB candidate pools."""

from __future__ import annotations

import logging
import math
import re
import sqlite3
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal

from . import db, library
from .config import RecommendConfig, TursoConfig
from .deepseek import DeepSeekError
from .errors import Conflict, NotFound
from .justwatch import JustWatch, JustWatchError
from .models import LogRequest, StreamOffer
from .pools import SEED_LIMIT, PoolCandidate, build_pool
from .resolver import offered_services, rule_for
from .slots import SLOTS, Slot
from .text import plain
from .tmdb import Tmdb, TmdbError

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


# A refresh makes two LLM calls (120 s timeout each) plus TMDB and JustWatch lookups; one still 'running'
# after this long was interrupted (server restart, deploy, crash) and is failed so Refresh works again.
REFRESH_TIMEOUT = timedelta(minutes=15)

Source = Literal["llm", "tmdb", "both"]


def titles_match(a: str, b: str) -> bool:
    def key(text: str) -> str:
        return " ".join(re.sub(r"[^a-z0-9]+", " ", plain(text)).split())
    return bool(a and b) and key(a) == key(b)


def score_item(
    *, llm_confidence: float | None, pool_rank: int | None, pool_size: int | None, both: bool
) -> float:
    pool_norm: float | None = None
    if pool_rank is not None:
        if pool_size and pool_size > 1:
            pool_norm = 100.0 * (1.0 - (pool_rank - 1) / (pool_size - 1))
        else:
            pool_norm = 100.0
    if llm_confidence is not None and pool_norm is not None:
        score = 0.65 * llm_confidence + 0.35 * pool_norm + (5.0 if both else 0.0)
    elif llm_confidence is not None:
        score = llm_confidence
    elif pool_norm is not None:
        score = pool_norm
    else:
        score = 0.0
    return round(max(0.0, min(100.0, score)), 1)


@dataclass(frozen=True)
class ResolvedFilm:
    tmdb_id: int
    title: str
    year: int | None
    justwatch_id: str
    available: tuple[str, ...]
    poster_url: str | None = None  # from TMDB, filled once the pick survives filtering


@dataclass(frozen=True)
class ScoredPick:
    title: str
    year: int | None
    score: float
    source: Source
    reason: str
    pool_rank: int | None = None
    pool_score: float | None = None
    llm_confidence: float | None = None
    available: tuple[str, ...] = ()
    resolved: ResolvedFilm | None = None


def select_final(picks: Sequence[ScoredPick], batch_size: int, llm_share: float) -> list[ScoredPick]:
    max_llm = math.ceil(batch_size * llm_share)
    ordered = sorted(picks, key=lambda p: p.score, reverse=True)
    chosen: list[ScoredPick] = []
    overflow: list[ScoredPick] = []
    llm_count = 0
    for pick in ordered:
        if len(chosen) >= batch_size:
            break
        if pick.source == "llm":
            if llm_count >= max_llm:
                overflow.append(pick)
                continue
            llm_count += 1
        chosen.append(pick)
    for pick in overflow:
        if len(chosen) >= batch_size:
            break
        chosen.append(pick)
    return sorted(chosen, key=lambda p: p.score, reverse=True)


def resolve_pick(justwatch: JustWatch, title: str, year: int | None) -> ResolvedFilm | None:
    try:
        hits = justwatch.search(title)
    except JustWatchError:
        raise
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
    return ResolvedFilm(
        tmdb_id=hit.tmdb_id,
        title=hit.title,
        year=hit.year,
        justwatch_id=hit.justwatch_id,
        available=tuple(sorted(offered_services(list(offers)))),
    )


@dataclass(frozen=True)
class _Proposal:
    title: str
    year: int | None
    confidence: float
    reason: str


class RecommendationEngine:
    def __init__(
        self,
        db_path: Path,
        justwatch: JustWatch,
        tmdb: Tmdb,
        llm: Any,
        config: RecommendConfig,
        subscribed: Sequence[str],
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
        self.subscribed = tuple(subscribed)
        self._note: str | None = None
        self.now = now or (lambda: datetime.now(timezone.utc).isoformat(timespec="seconds"))

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        conn = db.connect(self.db_path, self.turso)
        try:
            with conn:
                yield conn
        finally:
            conn.close()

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
            self._fail_interrupted(conn)
            ok = library.latest_recommendation_batch(conn, "ok")
            attempt = library.latest_recommendation_batch(conn)
            running = library.latest_recommendation_batch(conn, "running")
            items = [dict(r) for r in library.recommendation_items(conn, ok["id"])] if ok else []
            maybe_later = [dict(r) for r in library.maybe_later_items(conn, self.now())]
        if running is not None:
            status = "running"
        elif attempt is not None:
            status = attempt["status"]
        else:
            status = None
        last_error = attempt["error"] if attempt is not None and attempt["status"] == "failed" else None
        return {
            "status": status,
            "error": last_error,
            "last_error": last_error,
            "batch": dict(ok) if ok else None,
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

    # --- refresh pipeline ----------------------------------------------------

    def run_refresh(self, batch_id: int) -> None:
        self._note = None
        try:
            self._run(batch_id)
        except Exception as e:
            log.warning("recommendation refresh %d failed: %s", batch_id, e)
            with self._db() as conn:
                library.finish_recommendation_batch(conn, batch_id, "failed", str(e), note=self._note)
            raise
        else:
            with self._db() as conn:
                library.finish_recommendation_batch(conn, batch_id, "ok", note=self._note)

    def _run(self, batch_id: int) -> None:
        excluded_tmdb, excluded_titles = self._collect_exclusions()
        profile = self._build_profile()
        with self._db() as conn:
            seeds = library.seed_films(conn, SEED_LIMIT)
        pool = build_pool(self.tmdb, seeds, excluded_tmdb, excluded_titles)
        if pool is None:
            self._note = "TMDB unavailable: built from AI proposals and streaming titles only."
            pool = []
        streaming = self._streaming_candidates(excluded_titles)
        proposals = self._propose(profile, excluded_titles)
        picks = self._blend(profile, proposals, pool, streaming, excluded_tmdb, excluded_titles)
        if not picks:
            raise ValueError("no recommendations could be resolved")
        final = select_final(picks, self.config.batch_size, self.config.llm_share)
        if not final:
            raise ValueError("no recommendations could be resolved")
        self._persist(batch_id, final)

    def _collect_exclusions(self) -> tuple[set[int], set[str]]:
        with self._db() as conn:
            return library.excluded_keys(conn, self.now())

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
            "The user likes all kinds of movies and enjoys being surprised — mix sure fits "
            "with bold/deep-cut feature films."
        )
        return "\n".join(lines)

    def _streaming_candidates(
        self, excluded_titles: set[str]
    ) -> list[tuple[str, int | None, tuple[str, ...]]]:
        """Movies with a playable offer on a subscribed service, from the JustWatch popular catalog."""
        found: dict[str, tuple[str, int | None, tuple[str, ...]]] = {}
        for offset in range(0, 1000, 100):
            for hit, offers in self.justwatch.popular(first=100, offset=offset):
                key = plain(hit.title)
                if not key or key in excluded_titles or key in found:
                    continue
                available_ids = [sid for sid in offered_services(list(offers)) if sid in self.subscribed]
                if not available_ids:
                    continue
                names = tuple(rule_for(sid).name for sid in available_ids)
                found[key] = (hit.title, hit.year, names)
        items = list(found.values())
        if len(items) > 120:
            step = len(items) / 120
            items = [items[int(i * step)] for i in range(120)]
        return items

    def _exclusion_hint(self, excluded_titles: set[str]) -> str:
        names = sorted(excluded_titles)[:300]
        if not names:
            return "(none)"
        return "; ".join(names)

    def _propose_v2(self, profile: str) -> list[tuple[str, int | None, str]]:
        system = (
            "You are a film recommendation engine. Reply with one JSON object only. "
            "Suggest feature films only (not TV series, miniseries, specials, concert films or documentaries). "
            "Include some bold, surprising deep cuts as well as strong fits."
        )
        user = (
            f"Taste profile:\n{profile}\n\n"
            "Propose about 20 feature films for the Gem (lesser-known) and Classic (famous older) slots only. "
            "Exclude recent releases.\n"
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

    def _propose(self, profile: str, excluded_titles: set[str]) -> list[_Proposal]:
        system = (
            "You are a film recommendation engine. Reply with one JSON object only. "
            "Suggest feature films (not TV series, miniseries, specials, concert films or documentaries) "
            "that match the user's taste. Never suggest titles in the do-not-suggest list. "
            "Include some bold, surprising deep cuts as well as strong fits."
        )
        user = (
            f"Taste profile:\n{profile}\n\n"
            f"Do not suggest these already-seen or excluded titles:\n{self._exclusion_hint(excluded_titles)}\n\n"
            "Propose 15 films. Reply as {\"proposals\":[{\"title\":str,\"year\":int,\"confidence\":0-100,"
            "\"reason\":str}]}. confidence is how likely the user would rate it 3.5+ (be calibrated)."
        )
        data = self.llm.complete_json(system, user)
        raw = data.get("proposals")
        if not isinstance(raw, list):
            raise DeepSeekError("response missing 'proposals' list")
        proposals: list[_Proposal] = []
        seen: set[str] = set()
        for entry in raw:
            if not isinstance(entry, dict):
                raise DeepSeekError("proposal entry is not an object")
            title = entry.get("title")
            confidence = entry.get("confidence")
            reason = entry.get("reason")
            year = entry.get("year")
            if not isinstance(title, str) or not title.strip():
                raise DeepSeekError("proposal missing title")
            if not isinstance(confidence, (int, float)):
                raise DeepSeekError("proposal missing confidence")
            if not isinstance(reason, str):
                raise DeepSeekError("proposal missing reason")
            if year is not None and not isinstance(year, int):
                if isinstance(year, str) and year.isdigit():
                    year = int(year)
                else:
                    year = None
            title, year = _split_year(title, year)
            key = plain(title)
            if key in excluded_titles or key in seen:
                continue
            seen.add(key)
            proposals.append(
                _Proposal(
                    title=title, year=year, confidence=max(0.0, min(100.0, float(confidence))),
                    reason=reason.strip(),
                )
            )
        return proposals

    def _blend(
        self,
        profile: str,
        proposals: list[_Proposal],
        pool: list[PoolCandidate],
        streaming: list[tuple[str, int | None, tuple[str, ...]]],
        excluded_tmdb: set[int],
        excluded_titles: set[str],
    ) -> list[ScoredPick]:
        proposal_map = {plain(p.title): p for p in proposals}
        pool_map = {plain(c.title): c for c in pool}
        stream_map = {plain(t): (t, y, avail) for t, y, avail in streaming}
        request_count = max(self.config.batch_size * 2, 30)
        service_names = ", ".join(rule_for(s).name for s in self.subscribed) or "(none)"
        if streaming:
            pool_lines = "\n".join(
                f"{i + 1}. {title} ({year or '?'}) — on {', '.join(avail)}"
                for i, (title, year, avail) in enumerate(streaming)
            )
            pool_heading = "Streaming-available candidates (verified on the user's services — pick from these):"
            source_note = (
                "For titles from the streaming-available list use source 'tmdb'; "
                "'both' when a title is also an LLM proposal."
            )
        else:
            pool_lines = "\n".join(
                f"{i + 1}. {c.title} ({c.year or '?'}) — score {c.score:g}" for i, c in enumerate(pool[:120])
            ) or "(none)"
            pool_heading = (
                "TMDB candidates (ranked: similar to the user's favourites, and acclaimed films "
                "sharing their directors or cast):"
            )
            source_note = (
                "Sources: 'llm' for proposals, 'tmdb' for pool-only titles, "
                "'both' when a title appears in both."
            )
        proposal_lines = "\n".join(
            f"- {p.title} ({p.year or '?'}) — confidence {p.confidence:g} — {p.reason}"
            for p in proposals[:20]
        ) or "(none)"
        proposal_titles = "; ".join(p.title for p in proposals[:20]) or "(none)"
        system = (
            "You merge two film recommendation sources into one ranked list. Reply with one JSON object only. "
            "Pick feature films only (no TV series, miniseries, specials, concert films or documentaries). "
            "Never pick titles from the do-not-suggest list. Use only titles from the provided candidates. "
            "The user's streaming services are: " + service_names + ". Prefer titles from the verified "
            "streaming-available candidate list; unavailable picks are discarded."
        )
        user = (
            f"Taste profile:\n{profile}\n\n"
            f"Do not pick these titles:\n{self._exclusion_hint(excluded_titles)}\n\n"
            f"LLM proposals:\n{proposal_lines}\n\n"
            f"{pool_heading}\n{pool_lines}\n\n"
            f"Return up to {request_count} picks, keeping roughly {round(self.config.llm_share * 100)}% "
            f"LLM-originated picks; include bold choices (~{round(self.config.surprise_share * 100)}%). "
            f"{source_note} LLM proposal titles: {proposal_titles}.\n"
            "Reply as {\"picks\":[{\"title\":str,\"year\":int,\"score\":0-100,"
            "\"source\":\"llm\"|\"tmdb\"|\"both\",\"reason\":str}]}."
        )
        data = self.llm.complete_json(system, user)
        raw = data.get("picks")
        if not isinstance(raw, list):
            raise DeepSeekError("response missing 'picks' list")
        specs: list[dict[str, Any]] = []
        seen_keys: set[str] = set()
        for entry in raw:
            if not isinstance(entry, dict):
                raise DeepSeekError("pick entry is not an object")
            title = entry.get("title")
            reason = entry.get("reason")
            source = entry.get("source")
            year = entry.get("year")
            score = entry.get("score")
            if not isinstance(title, str) or not title.strip():
                raise DeepSeekError("pick missing title")
            if not isinstance(reason, str):
                raise DeepSeekError("pick missing reason")
            if source not in ("llm", "tmdb", "both"):
                raise DeepSeekError("pick has invalid source")
            if not isinstance(score, (int, float)):
                raise DeepSeekError("pick missing score")
            if year is not None and not isinstance(year, int):
                if isinstance(year, str) and year.isdigit():
                    year = int(year)
                else:
                    year = None
            title, year = _split_year(title, year)
            key = plain(title)
            if key in excluded_titles or key in seen_keys:
                continue
            seen_keys.add(key)
            proposal = proposal_map.get(key)
            candidate = pool_map.get(key)
            stream = stream_map.get(key)
            has_catalog = candidate is not None or stream is not None
            if proposal is not None and has_catalog:
                final_source: Source = "both"
            elif proposal is not None:
                final_source = "llm"
            elif has_catalog:
                final_source = "tmdb"
            else:
                final_source = source
            llm_conf = (
                proposal.confidence if proposal is not None
                else (max(0.0, min(100.0, float(score))) if final_source in ("llm", "both") else None)
            )
            specs.append({
                "title": title,
                "year": year,
                "pool": candidate,
                "stream": stream,
                "model_score": max(0.0, min(100.0, float(score))),
                "source": final_source,
                "llm_conf": llm_conf,
                "reason": reason.strip() or (proposal.reason if proposal else ""),
            })

        def resolve_spec(spec: dict[str, Any]) -> ScoredPick | None:
            candidate = spec["pool"]
            resolved = resolve_pick(
                self.justwatch,
                spec["title"],
                spec["year"] if spec["year"] is not None else (candidate.year if candidate else None),
            )
            if resolved is None:
                log.info("dropping unresolved recommendation %r (%s)", spec["title"], spec["year"])
                return None
            if resolved.tmdb_id in excluded_tmdb or plain(resolved.title) in excluded_titles:
                return None
            available_ids = tuple(sid for sid in resolved.available if sid in self.subscribed)
            if not available_ids:
                log.info("dropping %r: not available on subscribed services", resolved.title)
                return None
            try:
                resolved = replace(resolved, poster_url=self.tmdb.details(resolved.tmdb_id).poster_url)
            except TmdbError as e:
                log.warning("no TMDB poster for %r: %s", resolved.title, e)
            if candidate is not None:
                computed = score_item(
                    llm_confidence=spec["llm_conf"],
                    pool_rank=candidate.rank,
                    pool_size=len(pool),
                    both=spec["source"] == "both",
                )
            elif spec["stream"] is not None:
                computed = spec["model_score"]
            else:
                computed = score_item(
                    llm_confidence=spec["llm_conf"],
                    pool_rank=None,
                    pool_size=None,
                    both=spec["source"] == "both",
                )
            return ScoredPick(
                title=resolved.title,
                year=resolved.year,
                score=computed,
                source=spec["source"],
                reason=spec["reason"],
                pool_rank=candidate.rank if candidate else None,
                pool_score=candidate.score if candidate else None,
                llm_confidence=spec["llm_conf"],
                available=tuple(rule_for(sid).name for sid in available_ids),
                resolved=resolved,
            )

        merged: dict[str, ScoredPick] = {}
        if specs:
            with ThreadPoolExecutor(max_workers=min(8, len(specs))) as executor:
                for pick in executor.map(resolve_spec, specs):
                    if pick is None:
                        continue
                    existing = merged.get(plain(pick.title))
                    if existing is None or pick.score > existing.score:
                        merged[plain(pick.title)] = pick
        return list(merged.values())

    def _persist(self, batch_id: int, picks: Sequence[Any]) -> None:
        now = self.now()
        expires_at = self._future(self.config.cooldown_days)
        with self._db() as conn:
            for position, pick in enumerate(picks):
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
                available = ", ".join(pick.available) or None
                library.add_recommendation_item(
                    conn,
                    batch_id,
                    position,
                    film_id,
                    resolved.title,
                    resolved.year,
                    resolved.poster_url,
                    available,
                    pick.source,
                    pick.score,
                    pick.pool_score,
                    pick.llm_confidence,
                    pick.reason,
                )
                library.upsert_recommendation_exclusion(conn, film_id, "shown", now, expires_at)
                # One transaction per pick: Turso rolls back an interactive transaction that stays
                # open too long, and a whole batch is ~90 remote round trips. Readers only show
                # items of batches marked "ok", so a partial failed batch stays invisible.
                conn.commit()
