"""Orchestration: the only module that combines Letterboxd, Roku and the database."""

import json
import logging
import math
import re
import sqlite3
import time
import unicodedata
from collections.abc import Callable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

from . import db, library
from .config import DEFAULT_SERVICES, RecommendConfig, RokuMode, TursoConfig
from .deepseek import DeepSeekClient
from .errors import Conflict, NotFound, RemoteModeDisabled, SyncDisabled
from .justwatch import JustWatch, JustWatchDetails
from .lbsync import LetterboxdSync
from .letterboxd import Letterboxd, LbdError
from .models import Link, LogRequest, Plan, PlanKind, SearchHit, StreamOffer, TouTvKind, TouTvTitle
from .recommend import RecommendationEngine
from .resolver import (
    RULES,
    build_plans,
    links_from_offers,
    offered_services,
    plan_for,
    rank_services,
    rule_for,
    where_to_watch,
)
from .pluto import Pluto
from .roku import Roku, RokuControlDisabled, RokuError, is_remote_key
from .tmdb import Tmdb, TmdbError, TmdbNotFound, TmdbMovie, poster_url
from .toutv import TouTv, TouTvError
from .youtube import YouTube

log = logging.getLogger(__name__)


def _paged_local(items: list[dict], offset: int, total: int) -> dict:
    has_more = offset + len(items) < total
    return {
        "items": items,
        "total": total,
        "has_more": has_more,
        "next": str(offset + len(items)) if has_more else None,
    }


def _normalize_title(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text)
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return " ".join(stripped.casefold().split())


_RUNTIME_MIN_RE = re.compile(r"(\d+)\s*min")

_TRAILING_PAREN_RE = re.compile(r"\s*\(([^()]*)\)\s*$")
# TMDB search calls dominate a TOU.TV refresh (one per film); overlap their latency.
_TOUTV_MATCH_WORKERS = 32


def _runtime_min(info: str) -> int | None:
    """Minutes from a TOU.TV info string like "Drame | 117 min", else None."""
    m = _RUNTIME_MIN_RE.search(info)
    return int(m.group(1)) if m else None


def _toutv_match_queries(title: str) -> Iterator[str]:
    """The title to match, then its parts when TOU.TV appends "(Original Title)". """
    yield title
    m = _TRAILING_PAREN_RE.search(title)
    if m is None:
        return
    base = title[: m.start()].strip()
    inner = m.group(1).strip()
    if base:
        yield base
    if inner and inner.casefold() != base.casefold():
        yield inner


CAST_SHOWN = 3

CONTINUE_WATCHING_LIMIT = 2

VERIFY_DELAY_S = 8.0
POST_LAUNCH_POLL_INTERVAL_S = 0.5
POST_LAUNCH_CHANNEL_TIMEOUT_S = 15.0
POST_LAUNCH_PLAYER_POLL_S = 1.0
FILM_CACHE_TTL = timedelta(days=7)
FILM_OFFER_TTL = timedelta(days=7)
PLAYING_STATES = {"play", "pause", "buffer"}


def _dump_offers(offers: Sequence[StreamOffer]) -> str:
    return json.dumps([asdict(offer) for offer in offers])


def _load_offers(raw: str) -> list[StreamOffer]:
    return [StreamOffer(**item) for item in json.loads(raw)]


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


def wait_for_channel(roku: Roku, channel_id: str, *, sleep: Callable[[float], None]) -> bool:
    """Poll active-app until the launched channel is active, up to POST_LAUNCH_CHANNEL_TIMEOUT_S."""
    polls = round(POST_LAUNCH_CHANNEL_TIMEOUT_S / POST_LAUNCH_POLL_INTERVAL_S)
    logged = False
    for attempt in range(polls + 1):
        try:
            active = roku.active_app()
        except RokuError as e:
            if not logged:
                log.warning("active-app query failed while waiting for channel %s: %s", channel_id, e)
                logged = True
            active = None
        if active is not None and active.id == channel_id:
            return True
        if attempt < polls:
            sleep(POST_LAUNCH_POLL_INTERVAL_S)
    return False


def press_post_launch_key(
    roku: Roku, key: str, *, attempts: int, retry_s: float, sleep: Callable[[float], None]
) -> None:
    """Press key until the player leaves state close, polling up to retry_s after each press."""
    try:
        if roku.media_player().state != "close":
            return
    except RokuError as e:
        log.warning("media-player query failed before post-launch key: %s", e)
    polls = max(1, math.ceil(retry_s / POST_LAUNCH_PLAYER_POLL_S)) if retry_s > 0 else 1
    for _ in range(attempts):
        roku.keypress(key)
        for _ in range(polls):
            if retry_s > 0:
                sleep(POST_LAUNCH_PLAYER_POLL_S)
            try:
                media = roku.media_player()
            except RokuError as e:
                log.warning("media-player query failed after post-launch key: %s", e)
                continue
            if media.state != "close":
                return


def _my_entry(entry: sqlite3.Row | None) -> dict | None:
    """The film's latest diary entry as the API shows it."""
    if entry is None:
        return None
    return {"watched_date": entry["watched_date"], "rating": entry["rating"],
            "liked": bool(entry["liked"]), "review_text": entry["review_text"]}


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Hub:
    def __init__(
        self,
        db_path: Path,
        letterboxd: Letterboxd,
        justwatch: JustWatch,
        roku: Callable[[], Roku],
        seed_services: Sequence[str] = DEFAULT_SERVICES,
        *,
        now: Callable[[], str] = utcnow,
        sleep: Callable[[float], None] = time.sleep,
        toutv: TouTv | None = None,
        pluto: Pluto | None = None,
        tmdb: Tmdb | None = None,
        youtube: YouTube | None = None,
        deepseek: object | None = None,
        recommend_config: RecommendConfig | None = None,
        turso: TursoConfig | None = None,
        letterboxd_sync: bool = False,
        roku_mode: RokuMode = "direct",
    ) -> None:
        self.db_path = db_path
        self.roku_mode = roku_mode
        self.turso = turso
        self.letterboxd = letterboxd
        self.justwatch = justwatch
        self.roku = roku
        self.seed_services = tuple(seed_services)
        self.now = now
        self.sleep = sleep
        self.lb_sync = LetterboxdSync(self._db, letterboxd, now) if letterboxd_sync else None
        self.toutv = toutv if toutv is not None else TouTv()
        self.pluto = pluto if pluto is not None else Pluto()
        self.tmdb = tmdb if tmdb is not None else Tmdb(None)
        self.youtube = youtube if youtube is not None else YouTube(None)
        rec_config = recommend_config or RecommendConfig()
        llm = deepseek if deepseek is not None else DeepSeekClient(model=rec_config.model)
        self.recommender = RecommendationEngine(
            db_path, justwatch, self.tmdb, llm, rec_config, now=now, turso=turso, pluto=self.pluto
        )

    @property
    def remote(self) -> bool:
        """The phone, not this backend, controls the TV (roku_mode = "remote")."""
        return self.roku_mode == "remote"

    def _require_direct(self) -> None:
        if self.remote:
            raise RemoteModeDisabled("the app controls the TV directly in remote mode")

    def _subscribed(self) -> list[str]:
        with self._db() as conn:
            return library.subscribed_ids(conn)

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        conn = db.connect(self.db_path, self.turso)
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    # --- startup -------------------------------------------------------------

    def startup(self) -> None:
        with self._db() as conn:
            library.sync_services(conn, RULES, self.seed_services)
        if not self.remote:
            try:
                self.resolve_channels()
            except RokuError as e:
                log.warning("could not resolve Roku channel ids: %s", e)
        self.sync_letterboxd_quietly()

    def resolve_channels(self) -> None:
        with self._db() as conn:
            missing = [s for s in library.list_services(conn) if s.channel_id is None]
        if not missing:
            return
        apps = self.roku().apps()
        with self._db() as conn:
            for service in missing:
                pattern = rule_for(service.id).app_name_re
                app = next((a for a in apps if re.search(pattern, a.name)), None)
                if app is None:
                    log.warning("no installed Roku app matches %s (%s)", service.id, pattern)
                    continue
                library.set_channel_id(conn, service.id, app.id)

    # --- films and plans -----------------------------------------------------

    def _is_stale(self, fetched_at: str) -> bool:
        return datetime.fromisoformat(self.now()) - datetime.fromisoformat(fetched_at) > FILM_CACHE_TTL

    def search(self, query: str) -> list[SearchHit]:
        hits, _, _ = self._search(query, first=10, after=None)
        return hits

    def search_paged(self, query: str, cursor: str | None = None, limit: int = 30) -> dict:
        hits, has_more, end_cursor = self._search(query, first=limit, after=cursor)
        return {
            "items": [asdict(h) for h in hits],
            "has_more": has_more,
            "next": end_cursor,
            "total": None,
        }

    def _search(self, query: str, first: int, after: str | None) -> tuple[list[SearchHit], bool, str | None]:
        query = query.strip()
        if not query:
            raise ValueError("search query is empty")
        subscribed = self._subscribed()
        toutv_film_ids = self._toutv_film_tmdb_ids() if "toutv" in subscribed else set()
        by_tmdb: dict[int, tuple[float | None, bool]] = {}
        by_title: dict[tuple[str, int | None], tuple[float | None, bool]] = {}
        with self._db() as conn:
            for row in library.watched_films(conn):
                status = (row["rating"], bool(row["liked"]))
                if row["tmdb_id"] is not None:
                    by_tmdb[row["tmdb_id"]] = status
                by_title[(_normalize_title(row["title"]), row["year"])] = status
            for row in library.list_seen_films(conn):
                by_title.setdefault((_normalize_title(row["title"]), row["year"]), (None, False))
        results, has_more, end_cursor = self.justwatch.search_paged(query, first=first, after=after)
        if "pluto" in subscribed:
            self.pluto.prefetch(
                link[0] for _, offers in results if (link := links_from_offers(offers).get("pluto")) is not None
            )
        with self._db() as conn:
            tmdb_ids = {h.tmdb_id for h, _ in results if h.tmdb_id is not None}
            stored = library.links_by_tmdb(conn, tmdb_ids)
            posters = library.posters_by_tmdb(conn, tmdb_ids)
        hits: list[SearchHit] = []
        for hit, offers in results:
            status = by_tmdb.get(hit.tmdb_id) or by_title.get((_normalize_title(hit.title), hit.year))
            if status is not None:
                hit = replace(hit, seen=True, rating=status[0], liked=status[1])
            # Films in the library show their TMDB poster; JustWatch's only stands in for titles not added yet.
            if hit.tmdb_id in posters:
                hit = replace(hit, poster_url=posters[hit.tmdb_id])
            offered = offered_services(offers)
            if "toutv" in subscribed and hit.tmdb_id in toutv_film_ids:
                offered.add("toutv")
            current = [
                Link(s, cid, mt, "auto") for s, (cid, mt) in self.pluto.offer_links(offers, subscribed).items()
            ]
            links = current + stored.get(hit.tmdb_id, [])
            names = tuple(rule_for(s).name for s, _ in rank_services(subscribed, links, offered))
            hits.append(replace(hit, available=names))
        return hits, has_more, end_cursor

    def _toutv_film_tmdb_ids(self, *, fetch_if_empty: bool = False) -> set[int]:
        with self._db() as conn:
            rows = library.list_toutv_titles(conn, "film")
        if not rows and fetch_if_empty:
            try:
                self._fetch_toutv_titles()
            except TouTvError as e:
                log.warning("could not fetch TOU.TV catalog: %s", e)
            with self._db() as conn:
                rows = library.list_toutv_titles(conn, "film")
        return {r["tmdb_id"] for r in rows if r["tmdb_id"] is not None}

    def resolve_ref(
        self, ref: str, title: str | None = None, year: int | None = None, justwatch_id: str | None = None
    ) -> int:
        cleaned = ref.strip()
        if cleaned.isdigit():
            return int(cleaned)
        if cleaned.startswith("tmdb:"):
            try:
                tmdb_id = int(cleaned[5:])
            except ValueError:
                raise ValueError(f"not a TMDB id ref: {ref!r}") from None
            with self._db() as conn:
                row = library.get_film_by_tmdb(conn, tmdb_id)
            if row is not None:
                return row["id"]
            details = None
            try:
                details = self.tmdb.details(tmdb_id)
            except TmdbNotFound:
                raise
            except TmdbError:
                if title is None:
                    raise
                log.warning("TMDB unavailable; creating film %s from hints", tmdb_id)
            with self._db() as conn:
                film_id = library.find_or_create_film(
                    conn, title=details.title if details else title, year=details.year if details else year,
                    tmdb_id=tmdb_id, justwatch_id=justwatch_id,
                )
                if details is not None:
                    library.update_film_details(conn, film_id, details, self.now())
            return film_id
        raise ValueError("Search by title instead.")

    def film_detail(
        self, ref: str, title: str | None = None, year: int | None = None, justwatch_id: str | None = None
    ) -> dict:
        return self.film(self.resolve_ref(ref, title, year, justwatch_id))

    def film(self, film_id: int) -> dict:
        with self._db() as conn:
            row = library.get_film(conn, film_id)
            if row is None:
                raise NotFound(f"film {film_id}")
        # Synopsis, cast and trailer are fetched on every open and never stored; the film row
        # refreshes from the same call when it is stale.
        tmdb = None
        if row["tmdb_id"] is not None:
            try:
                tmdb = self.tmdb.details(row["tmdb_id"])
            except TmdbError as e:
                log.warning("TMDB details for film %d unavailable: %s", film_id, e)
            else:
                if self._is_stale(row["fetched_at"]):
                    with self._db() as conn:
                        library.update_film_details(conn, film_id, tmdb, self.now())
        french_title = None
        if tmdb is not None:
            try:
                french_title = self.tmdb.french_title(row["tmdb_id"])
            except TmdbError as e:
                log.warning("TMDB French title for film %d unavailable: %s", film_id, e)
            if french_title is not None and _normalize_title(french_title) == _normalize_title(tmdb.title):
                french_title = None
        with self._db() as conn:
            film = dict(library.get_film(conn, film_id))
        if film["justwatch_id"] is None:
            match = self.justwatch.find_id(film["title"], film["year"], film["tmdb_id"])
            if match is not None:
                with self._db() as conn:
                    library.set_justwatch_match(conn, film_id, match.id)
                film["justwatch_id"] = match.id
        if film["justwatch_id"]:
            now = self.now()
            fresh_after = (datetime.fromisoformat(now) - FILM_OFFER_TTL).isoformat(timespec="seconds")
            with self._db() as conn:
                cached = library.get_film_offer(conn, film["justwatch_id"], fresh_after)
                cached_details = library.get_film_offer_details(conn, film["justwatch_id"], fresh_after)
            if cached is not None and cached_details is not None:
                offers, jw = _load_offers(cached), _load_details(cached_details)
            else:
                title = self.justwatch.title(film["justwatch_id"])
                offers, jw = title.offers, title.details
                with self._db() as conn:
                    library.put_film_offer(
                        conn, film["justwatch_id"], _dump_offers(offers), now, details=_dump_details(jw)
                    )
        else:
            offers, jw = [], JustWatchDetails()
        subscribed = self._subscribed()
        offered = offered_services(offers)
        if "toutv" in subscribed and film["tmdb_id"] in self._toutv_film_tmdb_ids(fetch_if_empty=True):
            offered.add("toutv")
        with self._db() as conn:
            toutv_slug = library.toutv_slug_for_tmdb(conn, film["tmdb_id"]) if "toutv" in offered else None
            for service_id, (content_id, media_type) in self.pluto.offer_links(offers, subscribed).items():
                library.upsert_auto_link(conn, film_id, service_id, content_id, media_type)
            if toutv_slug:
                library.upsert_auto_link(conn, film_id, "toutv", toutv_slug, "movie")
            plans = build_plans(
                library.list_services(conn, subscribed_only=True),
                library.list_links(conn, film_id),
                offered,
            )
            entry = library.latest_diary_entry(conn, film_id)
        return {
            "film": film,
            "plans": [asdict(p) for p in plans],
            "where_to_watch": [asdict(w) for w in where_to_watch(offers, offered, subscribed)],
            "details": {
                "overview": tmdb.overview if tmdb else None,
                "cast": [name for _, name in tmdb.cast[:CAST_SHOWN]] if tmdb else [],
                "trailer_key": tmdb.trailer_key if tmdb else None,
                "french_title": french_title,
                **asdict(jw),
            },
            "my_entry": _my_entry(entry),
        }

    # --- playback ------------------------------------------------------------

    def play(self, film_id: int, service_id: str, kind: PlanKind) -> tuple[int, Plan]:
        with self._db() as conn:
            if library.get_film(conn, film_id) is None:
                raise NotFound(f"film {film_id}")
            service = library.get_service(conn, service_id)
            if service is None or not service.subscribed or service.channel_id is None:
                raise Conflict(f"service {service_id!r} is not subscribed or has no Roku channel")
            try:
                plan = plan_for(service, library.list_links(conn, film_id), kind)
            except ValueError as e:
                raise Conflict(str(e)) from e
        if not self.remote:
            self.roku().launch(plan.channel_id, self._launch_params(plan))
        with self._db() as conn:
            session_id = library.create_session(
                conn, film_id, service_id, plan.kind, self.now(), channel_id=plan.channel_id
            )
        return session_id, plan

    @staticmethod
    def _launch_params(plan: Plan) -> dict[str, str] | None:
        if plan.kind != "deep_link":
            return None
        return {"contentId": plan.content_id or "", "mediaType": plan.media_type or "movie"}

    def ecp_action(self, plan: Plan) -> dict:
        """What the phone sends to the Roku for `plan` in remote mode."""
        post = None
        if plan.post_launch_key:
            rule = rule_for(plan.service_id)
            post = {
                "key": plan.post_launch_key, "settle_s": rule.post_launch_settle_s,
                "attempts": rule.post_launch_attempts, "retry_s": rule.post_launch_retry_s,
            }
        return {"channel_id": plan.channel_id, "params": self._launch_params(plan), "post_launch": post}

    def post_launch(self, plan: Plan) -> None:
        """Wait for the launched channel and press its post-launch key; safe to run in the background."""
        if not plan.post_launch_key:
            return
        try:
            roku = self.roku()
            if not wait_for_channel(roku, plan.channel_id, sleep=self.sleep):
                log.warning(
                    "channel %s did not become active within %.0f s; skipping key %s",
                    plan.channel_id, POST_LAUNCH_CHANNEL_TIMEOUT_S, plan.post_launch_key,
                )
                return
            rule = rule_for(plan.service_id)
            if rule.post_launch_settle_s:
                self.sleep(rule.post_launch_settle_s)
            press_post_launch_key(
                roku, plan.post_launch_key,
                attempts=rule.post_launch_attempts, retry_s=rule.post_launch_retry_s, sleep=self.sleep,
            )
        except RokuError as e:
            log.warning("post-launch key for channel %s failed: %s", plan.channel_id, e)

    def verify_launch(self, session_id: int, plan: Plan) -> bool:
        self.sleep(VERIFY_DELAY_S)
        media = None
        try:
            roku = self.roku()
            active = roku.active_app()
            media = roku.media_player()
            ok = active is not None and active.id == plan.channel_id and media.state in PLAYING_STATES
        except RokuError as e:
            log.warning("launch verification for session %d failed: %s", session_id, e)
            ok = False
        self.record_launch_check(
            session_id, ok, media.position_s if media else None, media.duration_s if media else None,
            plan.link_source,
        )
        return ok

    def record_launch_check(
        self, session_id: int, ok: bool, position_s: int | None, duration_s: int | None, link_source: str | None
    ) -> dict:
        """Store a launch verification, whether this backend or the phone ran it."""
        with self._db() as conn:
            session = library.get_session(conn, session_id)
            if session is None:
                raise NotFound(f"session {session_id}")
            library.set_launch_check(conn, session_id, "ok" if ok else "failed")
            if ok:
                library.update_session_progress(conn, session_id, position_s, duration_s)
        return self.session(session_id)

    # --- sessions ------------------------------------------------------------

    def session(self, session_id: int) -> dict:
        with self._db() as conn:
            row = library.get_session(conn, session_id)
        if row is None:
            raise NotFound(f"session {session_id}")
        return dict(row)

    def current_sessions(self) -> dict:
        """The open session to match or close out, and the films left unfinished to resume."""
        with self._db() as conn:
            open_row = library.latest_open_session(conn)
            watching = library.unfinished_sessions(conn)
            keep = watching[:CONTINUE_WATCHING_LIMIT]
            if len(watching) > CONTINUE_WATCHING_LIMIT:
                library.delete_unfinished_sessions(
                    conn, [r["film_id"] for r in watching[CONTINUE_WATCHING_LIMIT:]]
                )
            open_session = None
            if open_row is not None:
                open_session = dict(open_row)
                open_session["library"] = {
                    "my_entry": _my_entry(library.latest_diary_entry(conn, open_row["film_id"])),
                    "playlists": library.film_playlist_names(conn, open_row["film_id"]),
                }
        return {"open": open_session, "continue_watching": [dict(r) for r in keep]}

    def attach(self, film_id: int, channel_id: str) -> dict:
        """Record that `film_id` is what the TV shows on `channel_id`, which tvhub did not launch.

        The channel may be any Roku app: a known service (subscribed or not) links to it, an untracked
        app stores only the raw channel id with no service.
        """
        with self._db() as conn:
            if library.get_film(conn, film_id) is None:
                raise NotFound(f"film {film_id}")
            service = next(
                (s for s in library.list_services(conn) if s.channel_id == channel_id), None
            )
            now = self.now()
            library.close_open_sessions(conn, "unfinished", now)
            session_id = library.create_session(
                conn, film_id, service.id if service else None, "open", now, manual=True, channel_id=channel_id
            )
            library.set_launch_check(conn, session_id, "ok")  # nothing was launched, so nothing to verify
        return self.session(session_id)

    def record_progress(self, session_id: int, position_s: int | None, duration_s: int | None) -> dict:
        with self._db() as conn:
            self._open_session(conn, session_id)
            library.update_session_progress(conn, session_id, position_s, duration_s)
        return self.session(session_id)

    def _open_session(self, conn: sqlite3.Connection, session_id: int) -> sqlite3.Row:
        row = library.get_session(conn, session_id)
        if row is None:
            raise NotFound(f"session {session_id}")
        if row["status"] != "playing":
            raise Conflict(f"session {session_id} is already {row['status']}")
        return row

    def close(self, session_id: int, status: Literal["unfinished", "not_watched"]) -> dict:
        with self._db() as conn:
            self._open_session(conn, session_id)
            library.close_session(conn, session_id, status, self.now())
        return self.session(session_id)

    def log(self, session_id: int, req: LogRequest) -> dict:
        with self._db() as conn:
            session = self._open_session(conn, session_id)
            entry_id = library.add_diary_entry(conn, session["film_id"], req, origin="app")
            library.close_session(conn, session_id, "finished", self.now(), entry_id)
            library.close_unfinished_sessions(conn, session["film_id"], self.now(), except_id=session_id)
        return {"diary_entry_id": entry_id, "lb_sync_state": "pending"}

    def log_film(self, film_id: int, req: LogRequest) -> dict:
        with self._db() as conn:
            if library.get_film(conn, film_id) is None:
                raise NotFound(f"film {film_id}")
            entry_id = library.add_diary_entry(conn, film_id, req, origin="app")
            library.add_seen_film(conn, film_id, "diary", self.now())
            library.finish_film_sessions(conn, film_id, self.now())
        return {"diary_entry_id": entry_id, "lb_sync_state": "pending"}

    def sync_letterboxd(self) -> dict:
        if self.lb_sync is None:
            raise SyncDisabled("Letterboxd sync is off on this device")
        report = self.lb_sync.run()
        return {
            "synced": report.synced,
            "failed": [{"id": i, "error": e} for i, e in report.failed],
        }

    def sync_letterboxd_quietly(self) -> None:
        if self.lb_sync is None:
            return
        try:
            report = self.lb_sync.run()
        except LbdError as e:
            log.warning("Letterboxd sync skipped: %s", e)
            return
        if report.synced or report.failed:
            log.info("Letterboxd sync: %d copied, %d failed", report.synced, len(report.failed))

    def letterboxd_status(self) -> dict:
        with self._db() as conn:
            counts = library.sync_counts(conn)
        return {"enabled": self.lb_sync is not None, "counts": counts}

    # --- playlists, diary ----------------------------------------------------

    def playlists(self) -> list[dict]:
        with self._db() as conn:
            return [dict(r) for r in library.list_playlists(conn)]

    def playlist(self, playlist_id: int, offset: int = 0, limit: int | None = None) -> dict:
        with self._db() as conn:
            row = library.get_playlist(conn, playlist_id)
            if row is None:
                raise NotFound(f"playlist {playlist_id}")
            entries = library.playlist_entries(conn, playlist_id, offset, limit)
            total = library.count_playlist_entries(conn, playlist_id)
        return {"playlist": dict(row), **_paged_local([dict(e) for e in entries], offset, total)}

    def add_to_playlist(self, playlist_id: int, film_id: int) -> dict:
        with self._db() as conn:
            if library.get_playlist(conn, playlist_id) is None:
                raise NotFound(f"playlist {playlist_id}")
            if library.get_film(conn, film_id) is None:
                raise NotFound(f"film {film_id}")
            added = library.add_playlist_entry(conn, playlist_id, film_id, self.now())
        return {"added": added}

    def remove_from_playlist(self, playlist_id: int, film_id: int) -> dict:
        with self._db() as conn:
            if library.get_playlist(conn, playlist_id) is None:
                raise NotFound(f"playlist {playlist_id}")
            if not library.remove_playlist_entry(conn, playlist_id, film_id):
                raise NotFound(f"film {film_id} in playlist {playlist_id}")
        return {"removed": True}

    def create_playlist(self, name: str, description: str | None = None) -> dict:
        name = name.strip()
        if not name:
            raise ValueError("playlist name cannot be empty")
        with self._db() as conn:
            playlist_id = library.create_playlist(conn, name, description)
            row = library.get_playlist(conn, playlist_id)
        return dict(row)

    def update_playlist(self, playlist_id: int, name: str | None = None) -> dict:
        with self._db() as conn:
            if library.get_playlist(conn, playlist_id) is None:
                raise NotFound(f"playlist {playlist_id}")
            if name is not None:
                name = name.strip()
                if not name:
                    raise ValueError("playlist name cannot be empty")
                library.rename_playlist(conn, playlist_id, name)
            row = library.get_playlist(conn, playlist_id)
        return dict(row)

    def delete_playlist(self, playlist_id: int) -> None:
        with self._db() as conn:
            if not library.delete_playlist(conn, playlist_id):
                raise NotFound(f"playlist {playlist_id}")

    def move_playlist_entry(self, playlist_id: int, film_id: int, position: int) -> dict:
        with self._db() as conn:
            if library.get_playlist(conn, playlist_id) is None:
                raise NotFound(f"playlist {playlist_id}")
            if not library.move_playlist_entry(conn, playlist_id, film_id, position):
                raise NotFound(f"film {film_id} in playlist {playlist_id}")
        return {"moved": True}

    def diary(self, offset: int = 0, limit: int | None = None) -> dict:
        with self._db() as conn:
            rows = library.list_diary(conn, offset, limit)
            total = library.count_diary(conn)
        return _paged_local([dict(r) for r in rows], offset, total)

    def update_diary(self, entry_id: int, req: LogRequest) -> dict:
        with self._db() as conn:
            if not library.update_diary_entry(conn, entry_id, req):
                raise NotFound(f"diary entry {entry_id}")
            row = conn.execute("SELECT * FROM diary_entry WHERE id = ?", (entry_id,)).fetchone()
        return dict(row)

    def delete_diary(self, entry_id: int) -> None:
        with self._db() as conn:
            if not library.delete_diary_entry(conn, entry_id):
                raise NotFound(f"diary entry {entry_id}")

    # --- recommendations ------------------------------------------------

    def recommendations(self) -> dict:
        return self.recommender.latest()

    def start_recommendation_refresh(self) -> int:
        return self.recommender.start_refresh()

    def run_recommendation_refresh(self, batch_id: int) -> None:
        try:
            self.recommender.run_refresh(batch_id)
        except Exception:
            log.exception("recommendation refresh %s failed", batch_id)

    def refresh_recommendations(self) -> dict:
        return self.recommender.refresh()

    def recommendation_feedback(
        self, item_id: int, status: Literal["seen", "not_seen", "dismissed"], req: LogRequest | None = None
    ) -> dict:
        return self.recommender.feedback(item_id, status, req)

    def recommendation_reason(self, item_id: int, reason: Literal["known", "mood", "weak"]) -> dict:
        return self.recommender.set_reason(item_id, reason)

    # --- TOU.TV catalog ------------------------------------------------------

    def _match_toutv_film(self, title: str, runtime_min: int | None) -> tuple[int | None, int | None, str | None]:
        """(tmdb_id, year, poster_url) for a TOU.TV film title, or (None, None, None).

        Tries the title, then — when TOU.TV appends the original title in parentheses —
        the French base and the parenthetical English title. Exact normalized-title matches
        only; several exact matches resolve by runtime (±5 min). A title whose French
        translation differs from its original is retried with `language="fr-CA"`. A TMDB error
        on this title alone leaves it unmatched.
        """
        for query in _toutv_match_queries(title):
            result = self._match_toutv_query(query, runtime_min)
            if result is None:
                result = self._match_toutv_query(query, runtime_min, language="fr-CA")
            if result is not None:
                return result
        return None, None, None

    def _match_toutv_query(
        self, query: str, runtime_min: int | None, language: str | None = None
    ) -> tuple[int | None, int | None, str | None] | None:
        try:
            candidates = self.tmdb.search(query, None, language=language)
        except TmdbError as e:
            log.warning("TMDB search for TOU.TV title %r failed: %s", query, e)
            return None
        wanted = _normalize_title(query)
        exact = [
            c for c in candidates
            if wanted in {_normalize_title(c.title), _normalize_title(c.original_title or "")}
        ]
        if not exact:
            return None
        chosen = exact[0] if len(exact) == 1 else self._disambiguate_by_runtime(exact, runtime_min)
        if chosen is None:
            return None
        return chosen.tmdb_id, chosen.year, poster_url(chosen.poster_path)

    def _disambiguate_by_runtime(self, exact: list[TmdbMovie], runtime_min: int | None) -> TmdbMovie | None:
        if runtime_min is None:
            return None
        for movie in exact:
            try:
                details = self.tmdb.details(movie.tmdb_id)
            except TmdbError:
                continue
            if details.runtime is not None and abs(details.runtime - runtime_min) <= 5:
                return movie
        return None

    def _fetch_toutv_titles(self) -> list[dict]:
        titles = self.toutv.fetch_titles()
        with self._db() as conn:
            existing = library.toutv_matches(conn)

        def match_one(t: TouTvTitle) -> TouTvTitle:
            if t.kind == "serie":
                return t
            prior = existing.get(("film", t.slug))
            if prior is not None:
                return replace(t, tmdb_id=prior[0], year=prior[1], poster_url=prior[2])
            if t.tmdb_id is not None:
                return t
            tmdb_id, year, poster = self._match_toutv_film(t.title, _runtime_min(t.info))
            return replace(t, tmdb_id=tmdb_id, year=year, poster_url=poster)

        with ThreadPoolExecutor(max_workers=_TOUTV_MATCH_WORKERS) as pool:
            matched = list(pool.map(match_one, titles))
        with self._db() as conn:
            library.replace_toutv_titles(conn, matched, self.now())
        return [asdict(t) for t in matched]

    def toutv_titles(self, kind: TouTvKind = "film", offset: int = 0, limit: int | None = None) -> dict:
        with self._db() as conn:
            total = library.count_toutv_titles(conn, kind)
            rows = library.list_toutv_titles(conn, kind, offset, limit) if total else []
        if total == 0:
            self._fetch_toutv_titles()
            with self._db() as conn:
                total = library.count_toutv_titles(conn, kind)
                rows = library.list_toutv_titles(conn, kind, offset, limit)
        return _paged_local([dict(r) for r in rows], offset, total)

    def refresh_toutv_titles(self) -> list[dict]:
        return self._fetch_toutv_titles()

    def launch_toutv(self, kind: TouTvKind, slug: str) -> dict:
        with self._db() as conn:
            title = library.get_toutv_title(conn, kind, slug)
        if title is None:
            raise NotFound(f"TOU.TV title {slug!r}")
        channel_id = rule_for("toutv").channel_id
        if channel_id is None:
            raise Conflict("TOU.TV has no Roku channel id")
        media_type = "movie" if title["kind"] == "film" else "series"
        params = {"contentId": title["slug"], "mediaType": media_type}
        result = {"slug": title["slug"], "kind": title["kind"]}
        if self.remote:
            return {**result, "action": {"channel_id": channel_id, "params": params, "post_launch": None}}
        self.roku().launch(channel_id, params)
        return result

    def youtube_search(self, query: str, cursor: str | None = None, limit: int = 30) -> dict:
        query = query.strip()
        if not query:
            raise ValueError("search query is empty")
        videos, next_token = self.youtube.search_paged(query, page_token=cursor, max_results=limit)
        return {
            "items": [asdict(v) for v in videos],
            "has_more": next_token is not None,
            "next": next_token,
            "total": None,
        }

    def launch_youtube(self, video_id: str) -> dict:
        video_id = video_id.strip()
        if not video_id:
            raise ValueError("video_id is empty")
        rule = rule_for("youtube")
        channel_id = rule.channel_id
        if channel_id is None:
            raise Conflict("YouTube has no Roku channel id")
        plan = Plan(
            service_id="youtube",
            service_name="YouTube",
            kind="deep_link",
            channel_id=channel_id,
            content_id=video_id,
            media_type="movie",
            post_launch_key=rule.post_launch_key,
            link_source=None,
        )
        if self.remote:
            return {"video_id": video_id, "action": self.ecp_action(plan)}
        self.roku().launch(channel_id, self._launch_params(plan))
        return {"video_id": video_id, "plan": plan}

    def devices(self) -> list[dict]:
        with self._db() as conn:
            return library.list_devices(conn)

    def upsert_device(self, mac: str, name: str | None, location: str | None, model: str | None) -> dict:
        with self._db() as conn:
            library.upsert_device(conn, mac, name=name, location=location, model=model, now=self.now())
            row = conn.execute(
                "SELECT mac, name, location, model, updated_at FROM device WHERE mac = ?", (mac,)
            ).fetchone()
        return dict(row)

    def delete_device(self, mac: str) -> None:
        with self._db() as conn:
            library.delete_device(conn, mac)

    # --- remote --------------------------------------------------------------

    def press(self, key: str) -> None:
        self._require_direct()
        if not is_remote_key(key):
            raise ValueError(f"not a remote key: {key}")
        self.roku().keypress(key)

    def remote_apps(self) -> list[dict]:
        """Installed apps, subscribed services first in configured order, then the TV's order."""
        self._require_direct()
        rank = {channel: i for i, channel in enumerate(self.remote_context()["subscribed_channels"])}
        apps = sorted(self.roku().apps(), key=lambda a: rank.get(a.id, len(rank)))
        return [{"id": a.id, "name": a.name, "subscribed": a.id in rank} for a in apps]

    def app_icon(self, app_id: str) -> tuple[bytes, str]:
        self._require_direct()
        return self.roku().icon(app_id)

    def launch_app(self, app_id: str) -> None:
        self._require_direct()
        self.roku().launch(app_id)

    def remote_context(self) -> dict:
        """Database facts the remote and Now Playing need: subscribed channels in configured order."""
        with self._db() as conn:
            subscribed = [s.channel_id for s in library.list_services(conn, subscribed_only=True) if s.channel_id]
        return {"subscribed_channels": subscribed}

    def services(self) -> list[dict]:
        with self._db() as conn:
            states = {s.id: s for s in library.list_services(conn)}
        out = []
        for rule in RULES:
            st = states.get(rule.id)
            out.append({
                "id": rule.id,
                "name": rule.name,
                "channel_id": st.channel_id if st else rule.channel_id,
                "app_name_re": rule.app_name_re,
                "deep_linkable": rule.url_re != "(?!)",
                "subscribed": st.subscribed if st else False,
                "priority": st.priority if st else 1000,
            })
        return sorted(out, key=lambda s: s["priority"])

    def set_services(self, ids: Sequence[str], channels: Mapping[str, str]) -> list[dict]:
        known = {r.id for r in RULES}
        unknown = [s for s in ids if s not in known]
        if unknown:
            raise ValueError(f"unknown service(s): {', '.join(unknown)}")
        with self._db() as conn:
            library.set_subscribed(conn, ids)
            for service_id, channel_id in channels.items():
                library.set_channel_id(conn, service_id, channel_id)
        return self.services()

    def now_playing(self) -> dict:
        """TV state only; the client matches it against the open session."""
        self._require_direct()
        roku = self.roku()
        app = roku.active_app()
        media = roku.media_player()
        return {
            "app": None if app is None else {"id": app.id, "name": app.name},
            "state": media.state,
            "position_s": media.position_s,
            "duration_s": media.duration_s,
        }

    # --- status --------------------------------------------------------------

    def tv_status(self) -> str:
        if self.remote:
            return "remote"
        try:
            self.roku().device_info()
        except RokuControlDisabled:
            return "control_disabled"
        except RokuError:
            return "unreachable"
        return "connected"
