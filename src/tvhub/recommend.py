"""On-demand hybrid recommendations: LLM taste proposals + lbd recs novelty pool."""

from __future__ import annotations

import logging
import math
import re
import sqlite3
import unicodedata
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
from .letterboxd import Letterboxd, LbdError, slug_from_ref
from .models import FilmInfo, LogRequest, StreamOffer
from .resolver import offered_services, rule_for

log = logging.getLogger(__name__)

Source = Literal["llm", "letterboxd", "both"]
_SLUG_IN_URL = re.compile(r"/film/([^/]+)/")


def _plain(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text)
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return " ".join(stripped.casefold().replace("&", " and ").split())


def titles_match(a: str, b: str) -> bool:
    def key(text: str) -> str:
        return " ".join(re.sub(r"[^a-z0-9]+", " ", _plain(text)).split())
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
    film: FilmInfo
    justwatch_id: str
    poster_url: str | None
    available: tuple[str, ...]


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


def resolve_pick(
    justwatch: JustWatch, letterboxd: Letterboxd, title: str, year: int | None
) -> ResolvedFilm | None:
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
    try:
        slug = letterboxd.slug_for_tmdb(hit.tmdb_id)
        info = letterboxd.film(slug)
    except LbdError as e:
        log.info("could not resolve %r (%s) on Letterboxd: %s", title, year, e)
        return None
    if not titles_match(info.title, title):
        return None
    if year is not None and info.year is not None and abs(info.year - year) > 1:
        return None
    poster = hit.poster_url or info.poster_url
    return ResolvedFilm(
        film=replace(info, poster_url=poster),
        justwatch_id=hit.justwatch_id,
        poster_url=poster,
        available=tuple(sorted(offered_services(list(offers)))),
    )


@dataclass(frozen=True)
class _Proposal:
    title: str
    year: int | None
    confidence: float
    reason: str


@dataclass(frozen=True)
class _LbdCandidate:
    slug: str
    title: str
    year: int | None
    rank: int
    score: float


def _slug_from_uri(row: dict[str, Any]) -> str | None:
    for key in ("url", "letterboxd_uri", "letterboxd_url", "letterboxdUri"):
        value = row.get(key)
        if isinstance(value, str) and (m := _SLUG_IN_URL.search(value)):
            return m.group(1)
    return None


class RecommendationEngine:
    def __init__(
        self,
        db_path: Path,
        letterboxd: Letterboxd,
        justwatch: JustWatch,
        llm: Any,
        config: RecommendConfig,
        subscribed: Sequence[str],
        *,
        now: Callable[[], str] | None = None,
        turso: TursoConfig | None = None,
    ) -> None:
        self.db_path = db_path
        self.turso = turso
        self.letterboxd = letterboxd
        self.justwatch = justwatch
        self.llm = llm
        self.config = config
        self.subscribed = tuple(subscribed)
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

    def start_refresh(self) -> int:
        self.llm.require_key()
        with self._db() as conn:
            if library.latest_recommendation_batch(conn, "running") is not None:
                raise Conflict("a recommendation refresh is already running")
            return library.create_recommendation_batch(conn, self.now(), self.config.model)

    def refresh(self) -> dict:
        batch_id = self.start_refresh()
        self.run_refresh(batch_id)
        return self.latest()

    def latest(self) -> dict:
        with self._db() as conn:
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
        slug: str | None = None
        with self._db() as conn:
            item = library.get_recommendation_item(conn, item_id)
            if item is None:
                raise NotFound(f"recommendation {item_id}")
            entry_id = None
            if status == "seen":
                film = library.get_film(conn, item["film_id"])
                slug = film["letterboxd_slug"] if film is not None else None
                entry_id = library.add_diary_entry(conn, item["film_id"], req, origin="app")
            library.set_recommendation_feedback(conn, item_id, status, now)
            expires_at = None if status in ("seen", "dismissed") else self._future(self.config.cooldown_days)
            library.upsert_recommendation_exclusion(conn, item["film_id"], status, now, expires_at)
            if status == "seen":
                library.add_seen_film(conn, item["film_id"], "feedback", now)
        result: dict[str, Any] = {}
        if status == "seen":
            assert entry_id is not None and req is not None
            if slug is None:
                log.warning("recommendation diary entry %d kept pending: film has no Letterboxd slug", entry_id)
                result = {
                    "diary_entry_id": entry_id,
                    "lb_sync_state": "pending",
                    "error": "film has no Letterboxd link",
                }
            else:
                try:
                    self.letterboxd.log(slug, req)
                except LbdError as e:
                    log.warning("recommendation diary entry %d kept pending: %s", entry_id, e)
                    result = {"diary_entry_id": entry_id, "lb_sync_state": "pending", "error": str(e)}
                else:
                    with self._db() as conn:
                        library.mark_synced(conn, entry_id, self.now())
                    result = {"diary_entry_id": entry_id, "lb_sync_state": "synced", "error": None}

        with self._db() as conn:
            updated = library.get_recommendation_item(conn, item_id)
        return {"item": dict(updated) if updated else None, **result}

    # --- refresh pipeline ----------------------------------------------------

    def run_refresh(self, batch_id: int) -> None:
        try:
            self._run(batch_id)
        except Exception as e:
            log.warning("recommendation refresh %d failed: %s", batch_id, e)
            with self._db() as conn:
                library.finish_recommendation_batch(conn, batch_id, "failed", str(e))
            raise
        else:
            with self._db() as conn:
                library.finish_recommendation_batch(conn, batch_id, "ok")

    def _run(self, batch_id: int) -> None:
        excluded_slugs, excluded_titles = self._collect_exclusions()
        profile = self._build_profile()
        lbd_pool = self._lbd_candidates(excluded_slugs, excluded_titles)
        streaming = self._streaming_candidates(excluded_titles)
        proposals = self._propose(profile, excluded_slugs, excluded_titles)
        picks = self._blend(profile, proposals, lbd_pool, streaming, excluded_slugs, excluded_titles)
        if not picks:
            raise ValueError("no recommendations could be resolved")
        final = select_final(picks, self.config.batch_size, self.config.llm_share)
        if not final:
            raise ValueError("no recommendations could be resolved")
        self._persist(batch_id, final)

    def _collect_exclusions(self) -> tuple[set[str], set[str]]:
        now = self.now()
        slugs: set[str] = set()
        titles: set[str] = set()
        with self._db() as conn:
            slugs.update(library.diary_slugs(conn))
            seen_rows = library.list_seen_films(conn)
            slugs.update(r["slug"] for r in seen_rows)
            titles.update(_plain(r["title"]) for r in seen_rows)
            for row in library.list_recommendation_exclusions(conn):
                active = row["kind"] in ("seen", "dismissed") or (
                    row["expires_at"] is None or row["expires_at"] > now
                )
                if active:
                    slugs.add(row["slug"])
                    titles.add(_plain(row["title"]))
        watched: dict[str, tuple[str, str, int | None]] = {}
        for kind in ("watched", "rating"):
            try:
                rows = self.letterboxd.cache_rows(kind)
            except LbdError as e:
                log.info("could not read lbd %s cache for exclusions: %s", kind, e)
                continue
            for row in rows:
                name = row.get("name") or row.get("title")
                slug = _slug_from_uri(row)
                if slug:
                    slugs.add(slug)
                    if kind == "watched" and isinstance(name, str):
                        watched[slug] = (slug, name, row.get("year"))
                if isinstance(name, str):
                    titles.add(_plain(name))
        if watched:
            with self._db() as conn:
                film_ids = [
                    library.ensure_film(conn, slug, name, year)
                    for slug, name, year in watched.values()
                ]
                library.add_seen_films(conn, film_ids, "letterboxd", now)
        return slugs, titles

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
        try:
            ratings = self.letterboxd.cache_rows("rating")
        except LbdError as e:
            log.info("could not read lbd ratings cache for taste profile: %s", e)
            ratings = []
        rated = [r for r in ratings if isinstance(r.get("rating"), (int, float))]
        if rated:
            counts: dict[float, int] = {}
            for r in rated:
                counts[float(r["rating"])] = counts.get(float(r["rating"]), 0) + 1
            dist = ", ".join(f"{value:g}★ x{count}" for value, count in sorted(counts.items(), reverse=True))
            lines.append(f"Rating distribution: {dist}")
            top = sorted(rated, key=lambda r: float(r["rating"]), reverse=True)[:30]
            lines.append("Highest-rated films:")
            for r in top:
                name = r.get("name") or r.get("title") or "?"
                year = f" ({r['year']})" if r.get("year") else ""
                liked = ", liked" if r.get("like") else ""
                lines.append(f"- {name}{year}: {float(r['rating']):g} stars{liked}")
            liked_films = [r for r in ratings if r.get("like") and not isinstance(r.get("rating"), (int, float))]
            if liked_films:
                names = ", ".join(f"{r.get('name')}" for r in liked_films[:20])
                lines.append(f"Other liked films: {names}")
        lines.append(
            "The user likes all kinds of movies and enjoys being surprised — mix sure fits "
            "with bold/deep-cut feature films."
        )
        return "\n".join(lines)

    def _lbd_candidates(self, excluded_slugs: set[str], excluded_titles: set[str]) -> list[_LbdCandidate]:
        rows = self.letterboxd.recs(pages=self.config.lbd_pages, limit=300)
        out: list[_LbdCandidate] = []
        seen: set[str] = set()
        for row in rows:
            url = row.get("url")
            title = row.get("name") or row.get("title")
            if not isinstance(url, str) or not isinstance(title, str):
                continue
            try:
                slug = slug_from_ref(url)
            except ValueError:
                continue
            if slug in excluded_slugs or _plain(title) in excluded_titles or slug in seen:
                continue
            rank = row.get("rank")
            score = row.get("score")
            if not isinstance(rank, (int, float)) or not isinstance(score, (int, float)):
                continue
            seen.add(slug)
            year = row.get("year") if isinstance(row.get("year"), int) else None
            out.append(_LbdCandidate(slug=slug, title=title, year=year, rank=int(rank), score=float(score)))
        out.sort(key=lambda c: c.rank)
        return out

    def _streaming_candidates(
        self, excluded_titles: set[str]
    ) -> list[tuple[str, int | None, tuple[str, ...]]]:
        """Movies with a playable offer on a subscribed service, from the JustWatch popular catalog."""
        found: dict[str, tuple[str, int | None, tuple[str, ...]]] = {}
        for offset in range(0, 1000, 100):
            for hit, offers in self.justwatch.popular(first=100, offset=offset):
                key = _plain(hit.title)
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

    def _propose(
        self, profile: str, excluded_slugs: set[str], excluded_titles: set[str]
    ) -> list[_Proposal]:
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
            key = _plain(title)
            if key in excluded_titles or key in seen:
                continue
            seen.add(key)
            proposals.append(
                _Proposal(
                    title=title.strip(), year=year, confidence=max(0.0, min(100.0, float(confidence))),
                    reason=reason.strip(),
                )
            )
        return proposals

    def _blend(
        self,
        profile: str,
        proposals: list[_Proposal],
        lbd_pool: list[_LbdCandidate],
        streaming: list[tuple[str, int | None, tuple[str, ...]]],
        excluded_slugs: set[str],
        excluded_titles: set[str],
    ) -> list[ScoredPick]:
        proposal_map = {_plain(p.title): p for p in proposals}
        lbd_map = {_plain(c.title): c for c in lbd_pool}
        stream_map = {_plain(t): (t, y, avail) for t, y, avail in streaming}
        request_count = max(self.config.batch_size * 2, 30)
        service_names = ", ".join(rule_for(s).name for s in self.subscribed) or "(none)"
        if streaming:
            pool_lines = "\n".join(
                f"{i + 1}. {title} ({year or '?'}) — on {', '.join(avail)}"
                for i, (title, year, avail) in enumerate(streaming)
            )
            pool_heading = "Streaming-available candidates (verified on the user's services — pick from these):"
            source_note = (
                "For titles from the streaming-available list use source 'letterboxd'; "
                "'both' when a title is also an LLM proposal."
            )
        else:
            pool_lines = "\n".join(
                f"{i + 1}. {c.title} ({c.year or '?'}) — lbd score {c.score:g}" for i, c in enumerate(lbd_pool[:120])
            ) or "(none)"
            pool_heading = "Letterboxd candidates (ranked; older deeper tail may be arbitrary — judge by taste):"
            source_note = (
                "Sources: 'llm' for proposals, 'letterboxd' for pool-only titles, "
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
            "\"source\":\"llm\"|\"letterboxd\"|\"both\",\"reason\":str}]}."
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
            if source not in ("llm", "letterboxd", "both"):
                raise DeepSeekError("pick has invalid source")
            if not isinstance(score, (int, float)):
                raise DeepSeekError("pick missing score")
            if year is not None and not isinstance(year, int):
                if isinstance(year, str) and year.isdigit():
                    year = int(year)
                else:
                    year = None
            key = _plain(title)
            if key in excluded_titles or key in seen_keys:
                continue
            seen_keys.add(key)
            proposal = proposal_map.get(key)
            lbd = lbd_map.get(key)
            stream = stream_map.get(key)
            has_catalog = lbd is not None or stream is not None
            if proposal is not None and has_catalog:
                final_source: Source = "both"
            elif proposal is not None:
                final_source = "llm"
            elif has_catalog:
                final_source = "letterboxd"
            else:
                final_source = source
            llm_conf = (
                proposal.confidence if proposal is not None
                else (max(0.0, min(100.0, float(score))) if final_source in ("llm", "both") else None)
            )
            specs.append({
                "title": title.strip(),
                "year": year,
                "lbd": lbd,
                "stream": stream,
                "model_score": max(0.0, min(100.0, float(score))),
                "source": final_source,
                "llm_conf": llm_conf,
                "reason": reason.strip() or (proposal.reason if proposal else ""),
            })

        def resolve_spec(spec: dict[str, Any]) -> ScoredPick | None:
            lbd = spec["lbd"]
            resolved = resolve_pick(
                self.justwatch,
                self.letterboxd,
                spec["title"],
                spec["year"] if spec["year"] is not None else (lbd.year if lbd else None),
            )
            if resolved is None:
                log.info("dropping unresolved recommendation %r (%s)", spec["title"], spec["year"])
                return None
            if resolved.film.slug in excluded_slugs or _plain(resolved.film.title) in excluded_titles:
                return None
            available_ids = tuple(sid for sid in resolved.available if sid in self.subscribed)
            if not available_ids:
                log.info("dropping %r: not available on subscribed services", resolved.film.title)
                return None
            if lbd is not None:
                computed = score_item(
                    llm_confidence=spec["llm_conf"],
                    pool_rank=lbd.rank,
                    pool_size=len(lbd_pool),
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
                title=resolved.film.title,
                year=resolved.film.year,
                score=computed,
                source=spec["source"],
                reason=spec["reason"],
                pool_rank=lbd.rank if lbd else None,
                pool_score=lbd.score if lbd else None,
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
                    existing = merged.get(_plain(pick.title))
                    if existing is None or pick.score > existing.score:
                        merged[_plain(pick.title)] = pick
        return list(merged.values())

    def _persist(self, batch_id: int, picks: Sequence[Any]) -> None:
        now = self.now()
        expires_at = self._future(self.config.cooldown_days)
        with self._db() as conn:
            for position, pick in enumerate(picks):
                resolved: ResolvedFilm = pick.resolved
                film_id = library.upsert_film(conn, resolved.film, now)
                library.set_justwatch_match(conn, film_id, resolved.justwatch_id, resolved.poster_url)
                available = ", ".join(pick.available) or None
                library.add_recommendation_item(
                    conn,
                    batch_id,
                    position,
                    film_id,
                    resolved.film.title,
                    resolved.film.year,
                    resolved.poster_url,
                    available,
                    pick.source,
                    pick.score,
                    pick.pool_score,
                    pick.llm_confidence,
                    pick.reason,
                )
                library.upsert_recommendation_exclusion(conn, film_id, "shown", now, expires_at)
