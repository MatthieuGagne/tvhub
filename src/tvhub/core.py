"""Orchestration: the only module that combines Letterboxd, Roku and the database."""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
import time
import unicodedata
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager, contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Literal

from . import diary_entry, identity, idempotency, library, offers as offer_store, play_session, seen_session, watch
from .config import DEFAULT_SERVICES, RecommendConfig, RokuMode
from .db import Database
from .errors import Conflict, NotFound, RemoteModeDisabled
from .justwatch import JustWatch, JustWatchDetails, JustWatchError, JustWatchMatch
from .letterboxd import Letterboxd
from .models import (
    Link,
    LogRequest,
    SearchHit,
    StreamOffer,
    TouTvKind,
    TouTvTitle,
    check_rating,
)
from .playback import Launch, LaunchTarget, Playback
from .recommend import RecommendationEngine
from .remote import Remote
from .resolver import (
    RULES,
    build_plans,
    links_from_offers,
    offer_target_urls,
    offered_services,
    rank_rentals,
    rental_app,
    ranked_service_names,
    rule_for,
    where_to_watch,
)
from .pluto import Pluto
from .roku import Roku, RokuControlDisabled, RokuError, RokuUnreachable
from .wake import WAKE_POLL_S, WAKE_TIMEOUT_S, mac_from_device_info, normalize_mac, send_wake
from .schemas import (
    Added,
    CurrentSessions,
    DeviceRecord,
    DiaryEntry,
    DiaryPage,
    FeedbackResult,
    Film,
    FilmDetail,
    FilmDetails,
    FilmSimilar,
    LetterboxdStatus,
    LogResult,
    MoodSet,
    Moved,
    MyEntry,
    NowPlaying,
    OpenSession,
    Plan,
    Playlist,
    PlaylistDetail,
    PlaylistEntry,
    PlaylistSummary,
    ReasonResult,
    Recommendations,
    RemoteApp,
    RemoteContext,
    Removed,
    RentalOffer as RentalOfferSchema,
    SearchHit as SearchHitSchema,
    SearchPage,
    ServiceInfo,
    Session,
    SessionLibrary,
    SyncFailure,
    SyncReport,
    TouTvPage,
    TouTvTitle as TouTvTitleSchema,
    WatchOption,
    YouTubePage,
    YouTubeVideo as YouTubeVideoSchema,
)
from .tmdb import Tmdb, TmdbError, TmdbNotFound, TmdbUnavailable, TmdbMovie, poster_url
from .toutv import TouTv, TouTvError
from .sync import Sync
from .text import plain
from .youtube import YouTube, YouTubeError, store_video_id

if TYPE_CHECKING:
    from .reco.neighbors import Neighbors
    from .similar import Similar

log = logging.getLogger(__name__)

_request_defer: ContextVar[Callable[[Callable[[], None]], None] | None] = ContextVar(
    "tvhub_request_defer", default=None
)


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

FILM_CACHE_TTL = timedelta(days=7)


def _my_entry(entry: sqlite3.Row | None) -> MyEntry | None:
    """The film's latest diary entry as the API shows it."""
    return None if entry is None else MyEntry.from_row(entry)


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass(frozen=True)
class Providers:
    """The external services a Hub talks to. wiring.providers builds them; tests pass stubs."""

    letterboxd: Letterboxd
    justwatch: JustWatch
    roku: Callable[[], Roku]
    toutv: TouTv
    pluto: Pluto
    tmdb: Tmdb
    youtube: YouTube
    deepseek: object


@dataclass(frozen=True)
class HubSettings:
    services: Sequence[str] = DEFAULT_SERVICES
    recommend: RecommendConfig = field(default_factory=RecommendConfig)
    roku_mode: RokuMode = "direct"
    tv_ip: str | None = None
    tv_mac: str | None = None
    mac_file: Path = Path("data/tvhub.tv-mac")


class Hub:
    def __init__(
        self,
        database: Database,
        providers: Providers,
        settings: HubSettings = HubSettings(),
        *,
        now: Callable[[], str] = utcnow,
        sleep: Callable[[float], None] = time.sleep,
        sync: Sync,
        defer: Callable[[Callable[[], None]], None] = lambda task: task(),
    ) -> None:
        self.database = database
        self.roku_mode = settings.roku_mode
        self.letterboxd = providers.letterboxd
        self.justwatch = providers.justwatch
        self.roku = providers.roku
        self.seed_services = tuple(settings.services)
        self.now = now
        self.sleep = sleep
        self.sync = sync
        self._defer = defer
        self.tv_ip = settings.tv_ip
        self.tv_mac = settings.tv_mac
        self.mac_file = settings.mac_file
        self._wake_lock = threading.Lock()
        self._mac_cache: str | None = None
        self._mac_loaded = False
        self._wake_error: str | None = None
        self.toutv = providers.toutv
        self.pluto = providers.pluto
        self.tmdb = providers.tmdb
        self.youtube = providers.youtube
        self._recommend_config = settings.recommend
        self._neighbors: Neighbors | None = None
        self._similar_service: Similar | None = None
        from .reco.embed import FastEmbedder

        self.recommender = RecommendationEngine(
            database, self.justwatch, self.tmdb, providers.deepseek, settings.recommend,
            embedder=FastEmbedder, now=now, pluto=self.pluto,
            neighbors=self.neighbors,
        )
        self._playback = Playback(self._db, self.roku, self.now, self.sleep, self.remote)
        self._remote = Remote(self._db, self.roku, self.remote)

    @property
    def neighbors(self) -> Neighbors:
        if self._neighbors is None:
            from .reco.embed import FastEmbedder
            from .reco.neighbors import Neighbors

            self._neighbors = Neighbors(self._db, self.tmdb, FastEmbedder)
        return self._neighbors

    @neighbors.setter
    def neighbors(self, value: Neighbors) -> None:
        self._neighbors = value

    @property
    def similar_service(self) -> Similar:
        if self._similar_service is None:
            from .similar import Similar

            self._similar_service = Similar(
                self._db, self.neighbors, self.tmdb, self.justwatch, self.now, self._recommend_config
            )
        return self._similar_service

    @similar_service.setter
    def similar_service(self, value: Similar) -> None:
        self._similar_service = value

    @property
    def remote(self) -> bool:
        """The phone, not this backend, controls the TV (roku_mode = "remote")."""
        return self.roku_mode == "remote"

    def _subscribed(self) -> list[str]:
        with self._db() as conn:
            return library.subscribed_ids(conn)

    def _db(self) -> AbstractContextManager[sqlite3.Connection]:
        return self.database.connect()

    @contextmanager
    def defer_to(self, defer: Callable[[Callable[[], None]], None]):
        token = _request_defer.set(defer)
        try:
            yield
        finally:
            _request_defer.reset(token)

    def _diary_changed(self) -> None:
        task = self.sync.diary_changed
        (_request_defer.get() or self._defer)(task)

    # --- startup -------------------------------------------------------------

    def startup(self) -> None:
        with self._db() as conn:
            library.sync_services(conn, RULES, self.seed_services)
        if not self.remote:
            try:
                self.resolve_channels()
            except RokuError as e:
                log.warning("could not resolve Roku channel ids: %s", e)
        self.sync.diary_changed()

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

    def search_paged(self, query: str, cursor: str | None = None, limit: int = 30) -> SearchPage:
        hits, has_more, end_cursor = self._search(query, first=limit, after=cursor)
        return SearchPage(
            items=[SearchHitSchema.model_validate(h) for h in hits],
            has_more=has_more,
            next=end_cursor,
            total=None,
        )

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
            current = [
                Link(s, cid, mt, "auto") for s, (cid, mt) in self.pluto.offer_links(offers, subscribed).items()
            ]
            links = current + stored.get(hit.tmdb_id, [])
            toutv = "toutv" in subscribed and hit.tmdb_id in toutv_film_ids
            names = tuple(self._service_names(offers, subscribed, links, toutv))
            hits.append(replace(hit, available=names))
        return hits, has_more, end_cursor

    def _service_names(
        self, offers: Sequence[StreamOffer], subscribed: list[str], links: list[Link], toutv: bool
    ) -> list[str]:
        """Subscribed services that offer the film, ranked, " VF" when French (the Lookup badge rule)."""
        offered = offered_services(offers)
        if toutv:
            offered.add("toutv")
        french = offered_services([o for o in offers if o.french_audio])
        return ranked_service_names(subscribed, links, offered, french=french)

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
            return identity.resolve_tmdb(
                self._db, self.tmdb, tmdb_id, now=self.now(),
                title=title, year=year, justwatch_id=justwatch_id,
            )
        raise ValueError("Search by title instead.")

    def film_detail(
        self, ref: str, title: str | None = None, year: int | None = None, justwatch_id: str | None = None
    ) -> FilmDetail:
        return self.film(self.resolve_ref(ref, title, year, justwatch_id))

    def similar(self, film_id: int) -> FilmSimilar:
        return FilmSimilar.model_validate(self.similar_service.for_film(film_id))

    def _attach_justwatch_id(
        self,
        conn: sqlite3.Connection,
        film_id: int,
        title: str,
        year: int | None,
        tmdb_id: int | None,
        *,
        match: JustWatchMatch | None = None,
    ) -> str | None:
        """Attach a JustWatch id found for the Film; return it, or None on no match or a conflict."""
        if match is None:
            match = self.justwatch.find_id(title, year, tmdb_id)
        if match is None:
            return None
        conflicts = identity.attach(conn, film_id, justwatch_id=match.id)
        if conflicts:
            identity.log_conflicts(film_id, conflicts)
            return None
        return match.id

    def film(self, film_id: int) -> FilmDetail:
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
                    film["justwatch_id"] = self._attach_justwatch_id(
                        conn, film_id, film["title"], film["year"], film["tmdb_id"], match=match
                    )
        if film["justwatch_id"]:
            now = self.now()
            with self._db() as conn:
                cached = offer_store.fresh(conn, film["justwatch_id"], now)
            if cached is not None and cached.details is not None and cached.rentals is not None:
                offers, jw, rentals = cached.offers, cached.details, cached.rentals
            else:
                title = self.justwatch.title(film["justwatch_id"])
                offers, jw, rentals = title.offers, title.details, title.rentals
                with self._db() as conn:
                    offer_store.store(
                        conn, film["justwatch_id"], offers, now,
                        details=jw, rentals=rentals,
                    )
        else:
            offers, jw, rentals = [], JustWatchDetails(), []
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
            target_urls = offer_target_urls(offers)
            plans = [
                replace(p, target_url=target_urls.get(p.service_id))
                for p in build_plans(
                    library.list_services(conn, subscribed_only=True),
                    library.list_links(conn, film_id),
                    offered,
                )
            ]
            entry = library.latest_diary_entry(conn, film_id)
        # Rent/buy only shows when none of your services plays the film, so only then spend YouTube quota.
        youtube_rental = None if plans else self._youtube_rental(film)
        return FilmDetail(
            film=Film.from_row(film),
            plans=[Plan.model_validate(p) for p in plans],
            where_to_watch=[
                WatchOption.model_validate(w) for w in where_to_watch(offers, offered, subscribed)
            ],
            rentals=[
                RentalOfferSchema.model_validate({**asdict(r), "tv": rental_app(r)})
                for r in rank_rentals(rentals)
            ],
            youtube_rental=youtube_rental,
            details=FilmDetails(
                overview=tmdb.overview if tmdb else None,
                cast=[name for _, name in tmdb.cast[:CAST_SHOWN]] if tmdb else [],
                trailer_key=tmdb.trailer_key if tmdb else None,
                french_title=french_title,
                **asdict(jw),
            ),
            my_entry=_my_entry(entry),
        )

    # --- playback ------------------------------------------------------------

    def start(self, target: LaunchTarget) -> Launch:
        return self._playback.start(target)

    def record_launch_check(
        self, session_id: int, ok: bool, position_s: int | None, duration_s: int | None, link_source: str | None
    ) -> Session:
        return Session.model_validate(
            self._playback.record_launch_check(session_id, ok, position_s, duration_s, link_source)
        )

    # --- sessions ------------------------------------------------------------

    def session(self, session_id: int) -> Session:
        with self._db() as conn:
            row = play_session.get(conn, session_id)
        if row is None:
            raise NotFound(f"session {session_id}")
        return Session.from_row(row)

    def current_sessions(self) -> CurrentSessions:
        """The open session to match or close out, and the films left unfinished to resume."""
        film = None
        with self._db() as conn:
            open_row = play_session.current(conn)
            keep = play_session.continue_watching(conn)
            open_session = None
            if open_row is not None:
                open_session = OpenSession(
                    **{name: open_row[name] for name in Session.model_fields},
                    library=SessionLibrary(
                        my_entry=_my_entry(library.latest_diary_entry(conn, open_row["film_id"])),
                        playlists=library.film_playlist_names(conn, open_row["film_id"]),
                    ),
                )
                if open_row["backdrop_url"] is None:
                    film = library.get_film(conn, open_row["film_id"])
        if film is not None and film["backdrop_url"] is None and film["tmdb_id"] is not None:
            open_session.backdrop_url = self._fetch_backdrop(film["id"], film["tmdb_id"])
        return CurrentSessions(
            open=open_session, continue_watching=[Session.from_row(r) for r in keep]
        )

    def _fetch_backdrop(self, film_id: int, tmdb_id: int) -> str | None:
        """First time a film without a stored backdrop is the open session (#171): fetch and store its details.

        Runs outside any DB transaction. A TMDB error stores nothing, so the next refresh retries; without an
        API key there is nothing to try.
        """
        try:
            details = self.tmdb.details(tmdb_id)
        except TmdbUnavailable:
            return None
        except TmdbNotFound:
            # TMDB has no such film: remember that nothing will change so we never ask again.
            with self._db() as conn:
                library.set_film_backdrop(conn, film_id, "")
            return None
        except TmdbError as e:
            log.info("backdrop for film %s: %s", film_id, e)
            return None
        with self._db() as conn:
            library.update_film_details(conn, film_id, details, self.now())
        return details.backdrop_url

    def _youtube_rental(self, film: Mapping) -> str | None:
        """Video id of the film on YouTube's store, which JustWatch CA never lists; cached per film.

        YouTube gives no release year, so the year only steers the search ranking: two films sharing a
        title take the top-ranked one.
        """
        checked = film["youtube_checked_at"]
        if checked is not None and not self._is_stale(checked):
            return film["youtube_video_id"] or None
        query = f"{film['title']} {film['year']}" if film["year"] else film["title"]
        try:
            videos, _ = self.youtube.search_paged(query, max_results=5, video_type="movie")
        except YouTubeError as e:
            log.info("YouTube rental for film %s: %s", film["id"], e)
            return None
        video_id = store_video_id(videos, film["title"])
        with self._db() as conn:
            library.set_film_youtube_rental(conn, film["id"], video_id, self.now())
        return video_id

    def attach(self, film_id: int, channel_id: str) -> Session:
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
            session_id = play_session.start(
                conn, film_id, service.id if service else None, "open", self.now(),
                manual=True, channel_id=channel_id,
            )
        return self.session(session_id)

    def record_progress(self, session_id: int, position_s: int | None, duration_s: int | None) -> Session:
        with self._db() as conn:
            self._open_session(conn, session_id)
            play_session.record_progress(conn, session_id, position_s, duration_s)
        return self.session(session_id)

    def _open_session(self, conn: sqlite3.Connection, session_id: int) -> sqlite3.Row:
        row = play_session.get(conn, session_id)
        if row is None:
            raise NotFound(f"session {session_id}")
        if row["status"] != "playing":
            raise Conflict(f"session {session_id} is already {row['status']}")
        return row

    def close(self, session_id: int, status: Literal["unfinished", "not_watched"]) -> Session:
        with self._db() as conn:
            self._open_session(conn, session_id)
            play_session.close(conn, session_id, status, self.now())
        return self.session(session_id)

    def log_film(
        self,
        film_id: int,
        req: LogRequest,
        *,
        session_id: int | None = None,
        key: str | None = None,
        entry_choice: watch.EntryChoice | None = None,
        entry_id: int | None = None,
        base: LogRequest | None = None,
    ) -> LogResult:
        """Log a watch of `film_id`, from its open session `session_id` when given.

        A repeat `key` returns the first result instead of logging again (#285).
        """
        def run() -> LogResult:
            return self._log_film(film_id, req, session_id, entry_choice, entry_id, base)

        if key is None:
            return run()
        return idempotency.once(self._db, key, f"log film {film_id}", self.now(), run, LogResult)

    def _log_film(
        self,
        film_id: int,
        req: LogRequest,
        session_id: int | None,
        entry_choice: watch.EntryChoice | None,
        entry_id: int | None,
        base: LogRequest | None,
    ) -> LogResult:
        with self._db() as conn:
            source: watch.FromSession | watch.Manual
            if session_id is None:
                if library.get_film(conn, film_id) is None:
                    raise NotFound(f"film {film_id}")
                source = watch.Manual()
            else:
                if self._open_session(conn, session_id)["film_id"] != film_id:
                    raise Conflict(f"session {session_id} is not a session of film {film_id}")
                source = watch.FromSession(session_id)
            entry_id = watch.record_watch(
                conn, film_id, req, source, self.now(),
                entry_choice=entry_choice, entry_id=entry_id, base=base,
            )
        self._diary_changed()
        with self._db() as conn:
            return LogResult.model_validate(library.log_result(conn, entry_id))

    def answer_seen(
        self, tmdb_id: int, status: str, *, rating: float | None = None,
        review: str | None = None, liked: bool = False,
    ) -> dict:
        if status not in seen_session.STATUSES:
            raise ValueError(f"unknown answer: {status!r}")
        if status == "seen" and rating is None:
            raise ValueError("a seen answer requires a rating")
        rating = check_rating(rating)
        now = self.now()
        with self._db() as conn:
            row = library.get_film_by_tmdb(conn, tmdb_id)
        if row is not None:
            film_id, title = row["id"], row["title"]
        else:
            film_id = identity.resolve_tmdb(self._db, self.tmdb, tmdb_id, now=now)
            with self._db() as conn:
                title = library.get_film(conn, film_id)["title"]
        with self._db() as conn:
            diary_entry_id = None
            if status in ("seen", "abandoned"):
                # A film already in the diary only gets its session answer recorded (#307).
                if library.latest_diary_entry(conn, film_id) is None:
                    tags = ("abandoned",) if status == "abandoned" else ()
                    req = LogRequest(
                        watched_date=datetime.fromisoformat(now).astimezone().date(),
                        rating=rating,
                        review=review,
                        liked=liked,
                        tags=tags,
                    )
                    diary_entry_id = watch.record_watch(conn, film_id, req, watch.SeenAnswer(), now)
            elif status == "vague":
                library.add_seen_film(conn, film_id, "session", now)
            library.record_session_answer(conn, film_id, status, now)
            result = {
                "film_id": film_id,
                "title": title,
                "status": status,
                "diary_entry_id": diary_entry_id,
            }
        if diary_entry_id is not None:
            self._diary_changed()
        return result

    def sync_letterboxd(self) -> SyncReport:
        report = self.sync.run()
        return SyncReport(
            synced=report.synced,
            updated=report.updated,
            deleted=report.deleted,
            failed=[SyncFailure(id=i, error=e) for i, e in report.failed],
            planned=report.planned,
        )

    def letterboxd_status(self) -> LetterboxdStatus:
        return LetterboxdStatus.model_validate(self.sync.status())

    # --- playlists, diary ----------------------------------------------------

    def playlists(self) -> list[PlaylistSummary]:
        with self._db() as conn:
            return [PlaylistSummary.from_row(r) for r in library.list_playlists(conn)]

    def playlist(
        self,
        playlist_id: int,
        offset: int = 0,
        limit: int | None = None,
        query: str = "",
        sort: library.PlaylistSort = "position",
    ) -> PlaylistDetail:
        """One page of a playlist's films. `query` keeps titles containing it, ignoring case and accents."""
        wanted = plain(query)
        with self._db() as conn:
            row = library.get_playlist(conn, playlist_id)
            if row is None:
                raise NotFound(f"playlist {playlist_id}")
            if wanted:
                # Accent folding can't run in SQL here; playlists are small enough to filter whole.
                matches = [
                    e for e in library.playlist_entries(conn, playlist_id, sort=sort) if wanted in plain(e["title"])
                ]
                total = len(matches)
                entries = matches[offset : None if limit is None else offset + limit]
            else:
                entries = library.playlist_entries(conn, playlist_id, offset, limit, sort)
                total = library.count_playlist_entries(conn, playlist_id)
            if not entries:
                return PlaylistDetail.paged([], offset, total, playlist=Playlist.from_row(row))
            stored = offer_store.fresh_many(
                conn, [e["justwatch_id"] for e in entries if e["justwatch_id"]], self.now()
            )
            links = library.links_by_tmdb(conn, {e["tmdb_id"] for e in entries if e["tmdb_id"]})
            subscribed = library.subscribed_ids(conn)
        toutv_ids = self._toutv_film_tmdb_ids() if "toutv" in subscribed else set()
        items = []
        for e in entries:
            offers = stored.get(e["justwatch_id"]) if e["justwatch_id"] else None
            available = None if offers is None else self._service_names(
                offers, subscribed, links.get(e["tmdb_id"], []),
                "toutv" in subscribed and e["tmdb_id"] in toutv_ids,
            )
            items.append(PlaylistEntry.from_row(e, available=available))
        return PlaylistDetail.paged(items, offset, total, playlist=Playlist.from_row(row))

    def add_to_playlist(self, playlist_id: int, film_id: int, note: str | None = None) -> Added:
        with self._db() as conn:
            if library.get_playlist(conn, playlist_id) is None:
                raise NotFound(f"playlist {playlist_id}")
            if library.get_film(conn, film_id) is None:
                raise NotFound(f"film {film_id}")
            added = library.add_playlist_entry(conn, playlist_id, film_id, self.now(), note)
        return Added(added=added)

    def set_playlist_note(self, playlist_id: int, film_id: int, note: str | None) -> None:
        with self._db() as conn:
            if library.get_playlist(conn, playlist_id) is None:
                raise NotFound(f"playlist {playlist_id}")
            if not library.set_playlist_entry_note(conn, playlist_id, film_id, note):
                raise NotFound(f"film {film_id} in playlist {playlist_id}")

    def remove_from_playlist(self, playlist_id: int, film_id: int) -> Removed:
        with self._db() as conn:
            if library.get_playlist(conn, playlist_id) is None:
                raise NotFound(f"playlist {playlist_id}")
            if not library.remove_playlist_entry(conn, playlist_id, film_id):
                raise NotFound(f"film {film_id} in playlist {playlist_id}")
        return Removed(removed=True)

    def create_playlist(
        self, name: str, description: str | None = None, remove_when_watched: bool = False
    ) -> PlaylistSummary:
        name = name.strip()
        if not name:
            raise ValueError("playlist name cannot be empty")
        with self._db() as conn:
            playlist_id = library.create_playlist(conn, name, description, remove_when_watched)
            row = library.playlist_summary(conn, playlist_id)
        return PlaylistSummary.from_row(row)

    def update_playlist(self, playlist_id: int, name: str | None = None) -> PlaylistSummary:
        with self._db() as conn:
            if library.get_playlist(conn, playlist_id) is None:
                raise NotFound(f"playlist {playlist_id}")
            if name is not None:
                name = name.strip()
                if not name:
                    raise ValueError("playlist name cannot be empty")
                library.rename_playlist(conn, playlist_id, name)
            row = library.playlist_summary(conn, playlist_id)
        return PlaylistSummary.from_row(row)

    def delete_playlist(self, playlist_id: int) -> None:
        with self._db() as conn:
            if not library.delete_playlist(conn, playlist_id):
                raise NotFound(f"playlist {playlist_id}")

    def move_playlist_entry(self, playlist_id: int, film_id: int, position: int) -> Moved:
        with self._db() as conn:
            if library.get_playlist(conn, playlist_id) is None:
                raise NotFound(f"playlist {playlist_id}")
            if not library.move_playlist_entry(conn, playlist_id, film_id, position):
                raise NotFound(f"film {film_id} in playlist {playlist_id}")
        return Moved(moved=True)

    def film_entry(self, film_id: int) -> MyEntry | None:
        """The film's latest diary entry, or None; the source of the log form's pre-fill (#307)."""
        with self._db() as conn:
            return _my_entry(library.latest_diary_entry(conn, film_id))

    def diary(self, offset: int = 0, limit: int | None = None) -> DiaryPage:
        with self._db() as conn:
            rows = library.list_diary(conn, offset, limit)
            total = library.count_diary(conn)
        return DiaryPage.paged([DiaryEntry.from_row(r) for r in rows], offset, total)

    def diary_entry(self, entry_id: int) -> DiaryEntry:
        with self._db() as conn:
            row = library.get_diary_entry(conn, entry_id)
        if row is None:
            raise NotFound(f"diary entry {entry_id}")
        return DiaryEntry.from_row(row)

    def update_diary(self, entry_id: int, req: LogRequest) -> DiaryEntry:
        with self._db() as conn:
            if not diary_entry.update(conn, entry_id, req):
                raise NotFound(f"diary entry {entry_id}")
        self._diary_changed()
        return self.diary_entry(entry_id)  # after the sync: an inline sync's state shows (#233)

    def edit_diary(self, entry_id: int, **changes: object) -> DiaryEntry:
        """Change only the given LogRequest fields of an entry, in one transaction; returns the entry."""
        with self._db() as conn:
            row = library.get_diary_entry(conn, entry_id)
            if row is None:
                raise NotFound(f"diary entry {entry_id}")
            diary_entry.update(conn, entry_id, replace(diary_entry.from_row(row), **changes))
        self._diary_changed()
        return self.diary_entry(entry_id)  # after the sync: an inline sync's state shows (#233)

    def delete_diary(self, entry_id: int) -> None:
        with self._db() as conn:
            if not library.delete_diary_entry(conn, entry_id):
                raise NotFound(f"diary entry {entry_id}")
        self._diary_changed()

    def mark_seen(self, film_id: int) -> None:
        with self._db() as conn:
            if library.get_film(conn, film_id) is None:
                raise NotFound(f"film {film_id}")
            library.add_seen_film(conn, film_id, "manual", self.now())

    def unmark_seen(self, film_id: int) -> bool:
        """False when the film was not marked seen."""
        with self._db() as conn:
            return library.remove_seen_film(conn, film_id)

    # --- recommendations ------------------------------------------------

    def recommendations(self) -> Recommendations:
        return Recommendations.model_validate(self.recommender.latest())

    def start_recommendation_refresh(self) -> int:
        return self.recommender.start_refresh()

    def run_recommendation_refresh(self, batch_id: int) -> None:
        try:
            self.recommender.run_refresh(batch_id)
        except Exception:
            log.exception("recommendation refresh %s failed", batch_id)

    # --- Offers refresh ------------------------------------------------------

    def start_offer_refresh(self) -> int | None:
        with self._db() as conn:
            return offer_store.start_run(conn, self.now())

    def run_offer_refresh(self, run_id: int) -> None:
        """Refresh the Offers of up to OFFER_REFRESH_LIMIT due Films, saving each as it arrives (ADR 0008)."""
        refreshed = 0
        error: str | None = None
        try:
            with self._db() as conn:
                due = offer_store.due(conn, self.now(), offer_store.OFFER_REFRESH_LIMIT)
            for film in due:
                try:
                    refreshed += self._refresh_film_offers(film)
                except JustWatchError as e:
                    log.warning("Offers for film %d skipped: %s", film.film_id, e)
        except Exception as e:
            error = str(e)
            raise
        finally:
            with self._db() as conn:
                offer_store.finish_run(conn, run_id, self.now(), refreshed, error)

    def _refresh_film_offers(self, film: offer_store.DueFilm) -> int:
        jw_id = film.justwatch_id
        match: JustWatchMatch | None = None
        if jw_id is None:
            match = self.justwatch.find_id(film.title, film.year, film.tmdb_id)
            if match is None:
                with self._db() as conn:
                    offer_store.store_miss(conn, film.film_id, self.now())
                return 0
            jw_id = match.id
        title = self.justwatch.title(jw_id)
        now = self.now()
        with self._db() as conn:
            if film.justwatch_id is None:
                jw_id = self._attach_justwatch_id(
                    conn, film.film_id, film.title, film.year, film.tmdb_id, match=match
                )
                if jw_id is None:
                    offer_store.store_miss(conn, film.film_id, now)
                    return 0
            offer_store.store(
                conn, jw_id, title.offers, now, details=title.details, rentals=title.rentals
            )
        return 1

    def refresh_recommendations(self) -> Recommendations:
        return Recommendations.model_validate(self.recommender.refresh())

    def recommendation_feedback(
        self,
        item_id: int,
        status: Literal["seen", "not_seen", "dismissed"],
        req: LogRequest | None = None,
        entry_choice: watch.EntryChoice | None = None,
        entry_id: int | None = None,
        base: LogRequest | None = None,
    ) -> FeedbackResult:
        result = self.recommender.feedback(
            item_id, status, req, entry_choice=entry_choice, entry_id=entry_id, base=base,
        )
        if result.get("diary_entry_id") is not None:
            self._diary_changed()
        return FeedbackResult.model_validate(result)

    def recommendation_reason(self, item_id: int, reason: Literal["known", "mood", "weak"]) -> ReasonResult:
        return ReasonResult.model_validate(self.recommender.set_reason(item_id, reason))

    def set_recommendation_mood(self, prompt: str, once: bool) -> MoodSet:
        return MoodSet.model_validate(self.recommender.set_mood(prompt, once))

    def run_recommendation_mood(self) -> None:
        try:
            self.recommender.run_mood()
        except Exception:
            log.exception("recommendation mood failed")

    def clear_recommendation_mood(self) -> Recommendations:
        return Recommendations.model_validate(self.recommender.clear_mood())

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

    def _fetch_toutv_titles(self) -> list[TouTvTitle]:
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
        return matched

    def toutv_titles(self, kind: TouTvKind = "film", offset: int = 0, limit: int | None = None) -> TouTvPage:
        with self._db() as conn:
            total = library.count_toutv_titles(conn, kind)
            rows = library.list_toutv_titles(conn, kind, offset, limit) if total else []
        if total == 0:
            self._fetch_toutv_titles()
            with self._db() as conn:
                total = library.count_toutv_titles(conn, kind)
                rows = library.list_toutv_titles(conn, kind, offset, limit)
        return TouTvPage.paged([TouTvTitleSchema.from_row(r) for r in rows], offset, total)

    def refresh_toutv_titles(self) -> list[TouTvTitleSchema]:
        return [TouTvTitleSchema.model_validate(t) for t in self._fetch_toutv_titles()]

    def youtube_search(self, query: str, cursor: str | None = None, limit: int = 30) -> YouTubePage:
        query = query.strip()
        if not query:
            raise ValueError("search query is empty")
        videos, next_token = self.youtube.search_paged(query, page_token=cursor, max_results=limit)
        return YouTubePage(
            items=[YouTubeVideoSchema.model_validate(v) for v in videos],
            has_more=next_token is not None,
            next=next_token,
            total=None,
        )

    def devices(self) -> list[DeviceRecord]:
        with self._db() as conn:
            return [DeviceRecord.from_row(r) for r in library.list_devices(conn)]

    def upsert_device(self, mac: str, name: str | None, location: str | None, model: str | None) -> DeviceRecord:
        with self._db() as conn:
            library.upsert_device(conn, mac, name=name, location=location, model=model, now=self.now())
            row = conn.execute(
                "SELECT mac, name, location, model, updated_at FROM device WHERE mac = ?", (mac,)
            ).fetchone()
        return DeviceRecord.from_row(row)

    def delete_device(self, mac: str) -> None:
        with self._db() as conn:
            library.delete_device(conn, mac)

    # --- remote --------------------------------------------------------------

    def press(self, key: str) -> None:
        self._remote.press(key)

    def remote_apps(self) -> list[RemoteApp]:
        return [RemoteApp.model_validate(a) for a in self._remote.remote_apps()]

    def app_icon(self, app_id: str) -> tuple[bytes, str]:
        return self._remote.app_icon(app_id)

    def launch_app(self, app_id: str) -> None:
        self._remote.launch_app(app_id)

    def remote_context(self) -> RemoteContext:
        return RemoteContext.model_validate(self._remote.remote_context())

    def services(self) -> list[ServiceInfo]:
        with self._db() as conn:
            states = {s.id: s for s in library.list_services(conn)}
        out = []
        for rule in RULES:
            st = states.get(rule.id)
            out.append(ServiceInfo(
                id=rule.id,
                name=rule.name,
                channel_id=st.channel_id if st else rule.channel_id,
                app_name_re=rule.app_name_re,
                deep_linkable=rule.url_re != "(?!)",
                subscribed=st.subscribed if st else False,
                priority=st.priority if st else 1000,
            ))
        return sorted(out, key=lambda s: s.priority)

    def set_services(self, ids: Sequence[str], channels: Mapping[str, str]) -> list[ServiceInfo]:
        known = {r.id for r in RULES}
        unknown = [s for s in ids if s not in known]
        if unknown:
            raise ValueError(f"unknown service(s): {', '.join(unknown)}")
        with self._db() as conn:
            library.set_subscribed(conn, ids)
            for service_id, channel_id in channels.items():
                library.set_channel_id(conn, service_id, channel_id)
        return self.services()

    def now_playing(self) -> NowPlaying:
        return NowPlaying.model_validate(self._remote.now_playing())

    # --- status --------------------------------------------------------------

    def tv_status(self) -> str:
        if self.remote:
            return "remote"
        try:
            info = self.roku().device_info()
            # Learning the MAC on a read is a cache fill (ADR 0006 allows TMDB/Offers/metadata caches), not
            # a user-state change; it only writes the file when the value actually changed.
            self._learn_mac(info)
        except RokuControlDisabled:
            return "control_disabled"
        except RokuError:
            return "unreachable"
        # The same rule as the phone (tv.ts nativeStatus): any power-mode other than PowerOn is standby.
        mode = info.get("power-mode")
        return "standby" if mode and mode != "PowerOn" else "connected"

    # --- wake ------------------------------------------------------------------

    def tv_wakeable(self, status: str) -> bool:
        """Whether the server can wake the TV: reachable now (PowerOn alone), or a known MAC for WoL."""
        if self.remote:
            return False
        return status in ("connected", "standby") or self._known_mac() is not None

    def _known_mac(self) -> str | None:
        """The TV's MAC for Wake-on-LAN: the configured override, else the one learned for this tv_ip."""
        if self.tv_mac:
            return self.tv_mac
        return self._saved_mac()

    def _saved_mac(self) -> str | None:
        if self._mac_loaded:
            return self._mac_cache
        self._mac_loaded = True
        self._mac_cache = self._read_saved_mac()
        return self._mac_cache

    def _read_saved_mac(self) -> str | None:
        try:
            data = json.loads(self.mac_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        # A MAC belongs to the IP it was saved with (wake-tv.ps1): ignore it once tv_ip changes.
        if data.get("ip") != self.tv_ip:
            return None
        return normalize_mac(data.get("mac"))

    def _learn_mac(self, info: dict[str, str]) -> None:
        # A configured override always wins in _known_mac, so nothing is ever learned (or written).
        if self.tv_mac:
            return
        mac = mac_from_device_info(info)
        if not mac or mac == self._known_mac():
            return
        self._mac_cache = mac
        self._mac_loaded = True
        try:
            self.mac_file.parent.mkdir(parents=True, exist_ok=True)
            self.mac_file.write_text(json.dumps({"ip": self.tv_ip, "mac": mac}) + "\n", encoding="utf-8")
        except OSError:
            pass

    def begin_wake(self) -> bool:
        """Start a wake if none is running; returns False when one is already in flight (double click)."""
        if self.remote:
            raise RemoteModeDisabled("the app controls the TV directly in remote mode")
        return self._wake_lock.acquire(blocking=False)

    def waking(self) -> bool:
        """Whether a wake is currently in flight."""
        return self._wake_lock.locked()

    def wake_error(self) -> str | None:
        """The last wake's failure reason, surfaced to the browser via health; None after a success or start."""
        return self._wake_error

    def run_wake(self) -> None:
        """The background wake: turn the screen on, or Wake-on-LAN when the network is asleep too."""
        self._wake_error = None
        try:
            self._wake_once()
        except Exception as e:  # a background wake must not lose its failure
            self._wake_error = str(e)
        finally:
            self._wake_lock.release()

    def _power_on(self, roku: Roku) -> bool:
        """Turn the screen on: learn the MAC, then PowerOn. False when the TV did not answer."""
        try:
            self._learn_mac(roku.device_info())
            roku.keypress("PowerOn")  # screen off but answering, or already on: no WoL needed
            return True
        except RokuControlDisabled:
            raise
        except RokuError:
            return False

    def _wake_once(self) -> None:
        roku = self.roku()
        if self._power_on(roku):
            return
        mac = self._known_mac()
        if not mac:
            raise RokuUnreachable(
                "TV's MAC address is unknown: turn it on once with its remote while it answers, "
                "or set tv_mac in config.toml"
            )
        if not self.tv_ip:
            raise RokuUnreachable("tv_ip is not set in config.toml")
        send_wake(mac, self.tv_ip, sleep=self.sleep)
        for _ in range(int(WAKE_TIMEOUT_S / WAKE_POLL_S)):
            self.sleep(WAKE_POLL_S)
            if self._power_on(roku):
                return
        raise RokuUnreachable("TV did not wake up")
