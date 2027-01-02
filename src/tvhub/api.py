"""FastAPI routes. Thin: every route delegates to Hub."""

import hmac
import logging
from datetime import date
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastapi import BackgroundTasks, Depends, FastAPI, Header, Request
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import diary_entry
from .config import normalize_api_token
from .core import Hub
from .session import SESSION_COOKIE, allowed_hostname, is_loopback
from .failures import CATALOGUE
from .library import PlaylistSort
from .models import LogRequest
from .playback import FilmTarget, Launch, RentalTarget, TouTvTarget, YouTubeTarget
from .watch import EntryChoice
from .schemas import (
    Added,
    AppLaunched,
    CurrentSessions,
    Deleted,
    DeviceDeleted,
    DeviceRecord,
    DiaryDeleted,
    DiaryEntry,
    DiaryPage,
    FeedbackResult,
    FilmDetail,
    FilmSimilar,
    Health,
    KeyPressed,
    LaunchResult,
    LetterboxdStatus,
    LogResult,
    MoodSet,
    Moved,
    MyEntry,
    NowPlaying,
    OfferRefresh,
    Playlist,
    PlaylistDetail,
    PlaylistSummary,
    ReasonResult,
    Recommendations,
    RefreshStarted,
    RemoteApp,
    RemoteContext,
    Removed,
    SearchPage,
    ServiceInfo,
    Session,
    SyncReport,
    TouTvPage,
    TouTvTitle,
    WakeStarted,
    YouTubePage,
)

log = logging.getLogger(__name__)


def _page_limit(limit: int | None, maximum: int) -> int:
    if limit is None:
        return 30
    return min(max(limit, 1), maximum)


def _launch_response(launch: Launch, background: BackgroundTasks) -> LaunchResult:
    if launch.finish is not None:
        background.add_task(launch.finish)
    return LaunchResult.model_validate(launch)


class PlayBody(BaseModel):
    service_id: str
    kind: Literal["deep_link", "open"]


class RentalLaunchBody(BaseModel):
    service_id: str
    content_id: str | None = None


class LaunchCheckBody(BaseModel):
    ok: bool
    position_s: int | None = None
    duration_s: int | None = None
    link_source: str | None = None


class _LogFields:
    """The LogRequest conversion LogBody and FeedbackBody share. Each declares the fields itself:
    annotations here would become pydantic fields and reorder the app's schema (ADR 0004)."""

    def log_request(self) -> LogRequest:
        return LogRequest(
            watched_date=self.watched_date or date.today(),  # FeedbackBody's date is optional
            rating=self.rating,
            review=(self.review or "").strip() or None,
            liked=self.liked,
            rewatch=self.rewatch,
            tags=diary_entry.clean_tags(self.tags),
        )


class LogBody(_LogFields, BaseModel):
    watched_date: date
    rating: float | None = Field(default=None, ge=0.5, le=5.0, multiple_of=0.5)
    review: str | None = None
    liked: bool = False
    rewatch: bool = False
    tags: list[str] = []


class FilmLogBody(LogBody):
    session_id: int | None = Field(
        default=None, description="The open session this watch comes from; it finishes and links to the diary entry."
    )
    entry_choice: EntryChoice | None = Field(
        default=None, description="The app's explicit choice when the film already has an entry; its absence is an old-style request (#307)."
    )
    entry_id: int | None = Field(default=None, description="The entry the form loaded; the save is refused if it is no longer the latest.")
    base: LogBody | None = Field(default=None, description="The entry's fields as the form loaded them, to detect a change made elsewhere.")


class AddFilmBody(BaseModel):
    film_id: int


class CreatePlaylistBody(BaseModel):
    name: str
    description: str | None = None


class UpdatePlaylistBody(BaseModel):
    name: str | None = None


class MoveFilmBody(BaseModel):
    position: int


class CloseBody(BaseModel):
    status: Literal["unfinished", "not_watched"]


class AttachBody(BaseModel):
    film_id: int
    channel_id: str


class ProgressBody(BaseModel):
    position_s: int | None = None
    duration_s: int | None = None


class DeviceBody(BaseModel):
    name: str | None = None
    location: str | None = None
    model: str | None = None


class FeedbackBody(_LogFields, BaseModel):
    status: Literal["seen", "not_seen", "dismissed"]
    watched_date: date | None = None
    rating: float | None = Field(default=None, ge=0.5, le=5.0, multiple_of=0.5)
    review: str | None = None
    liked: bool = False
    rewatch: bool = False
    tags: list[str] = []
    entry_choice: EntryChoice | None = None
    entry_id: int | None = None
    base: LogBody | None = None


class ReasonBody(BaseModel):
    reason: Literal["known", "mood", "weak"]


class MoodBody(BaseModel):
    prompt: str
    once: bool = False


class ServiceItem(BaseModel):
    id: str
    channel_id: str | None = None


class ServicesBody(BaseModel):
    services: list[ServiceItem]


WRITE_METHODS = ("POST", "PUT", "PATCH", "DELETE")


def _origin_matches(origin: str | None, host_header: str, port: int) -> bool:
    """The request's Origin is the loopback origin it is addressed to (scheme + host + port)."""
    if not origin:
        return False
    name = allowed_hostname(host_header, port)
    if name is None:
        return False
    try:
        parts = urlsplit(origin)
        # `.hostname`/`.port` raise ValueError on a malformed authority (e.g. a non-numeric port).
        return parts.scheme == "http" and parts.hostname == name and parts.port == port
    except ValueError:
        return False


def _cookie_ok(request: Request, port: int) -> bool:
    """A session cookie is honoured only for the PC's own loopback browser on a same-origin request.

    Rejects a rebinding host (wrong Host), another LAN device (wrong peer), a page on another local
    port (Sec-Fetch-Site is `same-site`, not `same-origin`) and, for writes, a foreign Origin.
    """
    host_header = request.headers.get("host", "")
    if allowed_hostname(host_header, port) is None:
        return False
    if not is_loopback(request.client.host if request.client else None):
        return False
    if (request.headers.get("sec-fetch-site") or "").lower() != "same-origin":
        return False
    if request.method in WRITE_METHODS and not _origin_matches(request.headers.get("origin"), host_header, port):
        return False
    return True


def _authorized(request: Request, expected_bearer: bytes | None, expected_cookie: bytes | None, port: int) -> bool:
    if expected_bearer is not None:
        given = request.headers.get("authorization", "").encode()
        if hmac.compare_digest(given, expected_bearer):
            return True
    if expected_cookie is None:
        return False
    cookie = request.cookies.get(SESSION_COOKIE, "").encode()
    if not hmac.compare_digest(cookie, expected_cookie):
        return False
    return _cookie_ok(request, port)


def _drop_conditional_headers(request: Request) -> None:
    headers = request.scope.get("headers")
    if headers:
        request.scope["headers"] = [
            (key, value) for key, value in headers if key not in (b"if-none-match", b"if-modified-since")
        ]


def create_app(
    hub: Hub,
    static_dir: Path | None = None,
    api_token: str | None = None,
    *,
    local_session: bool = False,
    port: int = 8765,
    session_secret: str | None = None,
) -> FastAPI:
    api_token = normalize_api_token(api_token)

    async def request_defer(background: BackgroundTasks):
        with hub.defer_to(background.add_task):
            yield

    app = FastAPI(title="tvhub", dependencies=[Depends(request_defer)])

    # The gate is always installed: without a token only the PC's own loopback browser, carrying the
    # session cookie minted below, is authorised. A non-loopback request without the token is refused.
    expected = f"Bearer {api_token}".encode() if api_token else None
    expected_cookie = session_secret.encode() if (local_session and session_secret) else None

    @app.middleware("http")
    async def require_token(request: Request, call_next):
        if request.url.path.startswith("/api/"):
            if not _authorized(request, expected, expected_cookie, port):
                return JSONResponse({"error": "unauthorized", "detail": "missing or wrong token"}, status_code=401)
        return await call_next(request)

    if local_session and session_secret:

        @app.middleware("http")
        async def mint_session_cookie(request: Request, call_next):
            path = request.url.path
            if path.startswith("/api/"):
                return await call_next(request)
            host_header = request.headers.get("host", "")
            peer = request.client.host if request.client else None
            if allowed_hostname(host_header, port) is None or not is_loopback(peer):
                return await call_next(request)
            # Only the HTML document needs the forced 200 (so a revalidated cached index.html still
            # mints the cookie); stripping the headers on assets would defeat their 304 revalidation.
            if path == "/" or path.endswith(".html"):
                _drop_conditional_headers(request)
            response = await call_next(request)
            if path == "/" or path.endswith(".html"):
                response.set_cookie(SESSION_COOKIE, session_secret, httponly=True, samesite="strict", path="/")
            return response

    # FastAPI picks the handler of the most specific class in the exception's MRO.
    for exc_type, http in CATALOGUE.items():
        if http is None:
            continue
        status, code = http

        def handler(_: Request, exc: Exception, status: int = status, code: str = code) -> JSONResponse:
            # Log only genuine server bugs (500). The 502/503 entries are expected upstream
            # conditions (TV unreachable, TMDB/DeepSeek/Letterboxd unavailable) and their `str(exc)`
            # can carry personal data (film titles), so they must not be logged at ERROR.
            if status == 500:
                log.error("%s -> HTTP %d %s", type(exc).__name__, status, code, exc_info=exc)
            return JSONResponse({"error": code, "detail": str(exc)}, status_code=status)

        app.add_exception_handler(exc_type, handler)

    @app.get("/api/health")
    def health() -> Health:
        status = hub.tv_status()
        return Health(tv=status, wakeable=hub.tv_wakeable(status), waking=hub.waking(), wake_error=hub.wake_error())

    @app.get("/api/films")
    def film(
        ref: str, title: str | None = None, year: int | None = None, justwatch_id: str | None = None
    ) -> FilmDetail:
        return hub.film_detail(ref, title, year, justwatch_id)

    @app.get("/api/films/{film_id}")
    def film_by_id(film_id: int) -> FilmDetail:
        return hub.film(film_id)

    @app.get("/api/films/{film_id}/similar")
    def film_similar(film_id: int) -> FilmSimilar:
        return hub.similar(film_id)

    @app.get("/api/search")
    def search(q: str = "", cursor: str | None = None, limit: int | None = None) -> SearchPage:
        return hub.search_paged(q, cursor, _page_limit(limit, 50))

    @app.post("/api/films/{film_id}/play")
    def play(film_id: int, body: PlayBody, background: BackgroundTasks) -> LaunchResult:
        return _launch_response(
            hub.start(FilmTarget(film_id, body.service_id, body.kind)), background
        )

    @app.get("/api/sessions/current")
    def current_sessions() -> CurrentSessions:
        return hub.current_sessions()

    @app.get("/api/sessions/{session_id}")
    def session(session_id: int) -> Session:
        return hub.session(session_id)

    @app.post("/api/sessions/{session_id}/launch-check")
    def launch_check(session_id: int, body: LaunchCheckBody) -> Session:
        return hub.record_launch_check(session_id, body.ok, body.position_s, body.duration_s, body.link_source)

    @app.post("/api/films/{film_id}/log")
    def log_film(
        film_id: int, body: FilmLogBody, idempotency_key: str | None = Header(default=None)
    ) -> LogResult:
        base = body.base.log_request() if body.base is not None else None
        return hub.log_film(
            film_id, body.log_request(), session_id=body.session_id, key=idempotency_key,
            entry_choice=body.entry_choice, entry_id=body.entry_id, base=base,
        )

    @app.get("/api/films/{film_id}/entry")
    def film_entry(film_id: int) -> MyEntry | None:
        return hub.film_entry(film_id)

    @app.post("/api/sessions/{session_id}/close")
    def close(session_id: int, body: CloseBody) -> Session:
        return hub.close(session_id, body.status)

    @app.post("/api/sessions/attach")
    def attach(body: AttachBody) -> Session:
        return hub.attach(body.film_id, body.channel_id)

    @app.post("/api/sessions/{session_id}/progress")
    def progress(session_id: int, body: ProgressBody) -> Session:
        return hub.record_progress(session_id, body.position_s, body.duration_s)

    @app.get("/api/playlists")
    def playlists() -> list[PlaylistSummary]:
        return hub.playlists()

    @app.get("/api/playlists/{playlist_id}")
    def playlist(
        playlist_id: int, offset: int = 0, limit: int | None = None, q: str = "", sort: PlaylistSort = "position"
    ) -> PlaylistDetail:
        return hub.playlist(playlist_id, max(0, offset), _page_limit(limit, 100), q, sort)

    @app.post("/api/playlists/{playlist_id}/films")
    def add_to_playlist(playlist_id: int, body: AddFilmBody) -> Added:
        return hub.add_to_playlist(playlist_id, body.film_id)

    @app.delete("/api/playlists/{playlist_id}/films/{film_id}")
    def remove_from_playlist(playlist_id: int, film_id: int) -> Removed:
        return hub.remove_from_playlist(playlist_id, film_id)

    @app.post("/api/playlists")
    def create_playlist(body: CreatePlaylistBody) -> Playlist:
        return hub.create_playlist(body.name, body.description)

    @app.patch("/api/playlists/{playlist_id}")
    def update_playlist(playlist_id: int, body: UpdatePlaylistBody) -> Playlist:
        return hub.update_playlist(playlist_id, body.name)

    @app.delete("/api/playlists/{playlist_id}")
    def delete_playlist(playlist_id: int) -> Deleted:
        hub.delete_playlist(playlist_id)
        return Deleted(deleted=True)

    @app.post("/api/playlists/{playlist_id}/films/{film_id}/move")
    def move_film(playlist_id: int, film_id: int, body: MoveFilmBody) -> Moved:
        return hub.move_playlist_entry(playlist_id, film_id, body.position)

    @app.get("/api/diary")
    def diary(offset: int = 0, limit: int | None = None) -> DiaryPage:
        return hub.diary(max(0, offset), _page_limit(limit, 100))

    @app.patch("/api/diary/{entry_id}")
    def update_diary(entry_id: int, body: LogBody) -> DiaryEntry:
        return hub.update_diary(entry_id, body.log_request())

    @app.delete("/api/diary/{entry_id}")
    def delete_diary(entry_id: int) -> DiaryDeleted:
        hub.delete_diary(entry_id)
        return DiaryDeleted(deleted=entry_id)

    @app.post("/api/letterboxd/sync")
    def letterboxd_sync() -> SyncReport:
        return hub.sync_letterboxd()

    @app.get("/api/letterboxd/status")
    def letterboxd_status() -> LetterboxdStatus:
        return hub.letterboxd_status()

    @app.get("/api/recommendations")
    def recommendations() -> Recommendations:
        return hub.recommendations()

    @app.post("/api/recommendations/refresh")
    def refresh_recommendations(background: BackgroundTasks) -> RefreshStarted:
        batch_id = hub.start_recommendation_refresh()
        background.add_task(hub.run_recommendation_refresh, batch_id)
        return RefreshStarted(status="running", batch_id=batch_id)


    @app.post("/api/offers/refresh")
    def refresh_offers(background: BackgroundTasks) -> OfferRefresh:
        run_id = hub.start_offer_refresh()
        if run_id is None:
            return OfferRefresh(status="running")
        background.add_task(hub.run_offer_refresh, run_id)
        return OfferRefresh(status="started")

    @app.post("/api/recommendations/mood", status_code=202)
    def set_recommendation_mood(body: MoodBody, background: BackgroundTasks) -> MoodSet:
        result = hub.set_recommendation_mood(body.prompt, body.once)
        background.add_task(hub.run_recommendation_mood)
        return result

    @app.delete("/api/recommendations/mood")
    def clear_recommendation_mood() -> Recommendations:
        return hub.clear_recommendation_mood()

    @app.post("/api/recommendations/{item_id}/feedback")
    def recommendation_feedback(item_id: int, body: FeedbackBody) -> FeedbackResult:
        req = body.log_request() if body.status == "seen" else None
        base = body.base.log_request() if body.base is not None else None
        return hub.recommendation_feedback(
            item_id, body.status, req, entry_choice=body.entry_choice, entry_id=body.entry_id, base=base,
        )

    @app.post("/api/recommendations/{item_id}/reason")
    def recommendation_reason(item_id: int, body: ReasonBody) -> ReasonResult:
        return hub.recommendation_reason(item_id, body.reason)

    @app.get("/api/toutv/titles")
    def toutv_titles(kind: Literal["film", "serie"] = "film", offset: int = 0, limit: int | None = None) -> TouTvPage:
        return hub.toutv_titles(kind, max(0, offset), _page_limit(limit, 100))

    @app.post("/api/toutv/refresh")
    def toutv_refresh() -> list[TouTvTitle]:
        return hub.refresh_toutv_titles()

    @app.post("/api/toutv/titles/{kind}/{slug}/launch")
    def toutv_launch(
        kind: Literal["film", "serie"], slug: str, background: BackgroundTasks
    ) -> LaunchResult:
        return _launch_response(hub.start(TouTvTarget(kind, slug)), background)

    @app.get("/api/youtube/search")
    def youtube_search(q: str = "", cursor: str | None = None, limit: int | None = None) -> YouTubePage:
        return hub.youtube_search(q, cursor, _page_limit(limit, 50))

    @app.post("/api/youtube/videos/{video_id}/launch")
    def youtube_launch(video_id: str, background: BackgroundTasks) -> LaunchResult:
        return _launch_response(hub.start(YouTubeTarget(video_id)), background)

    @app.post("/api/rentals/launch")
    def rental_launch(body: RentalLaunchBody, background: BackgroundTasks) -> LaunchResult:
        return _launch_response(hub.start(RentalTarget(body.service_id, body.content_id)), background)

    @app.get("/api/devices")
    def devices() -> list[DeviceRecord]:
        return hub.devices()

    @app.put("/api/devices/{mac}")
    def upsert_device(mac: str, body: DeviceBody) -> DeviceRecord:
        return hub.upsert_device(mac, body.name, body.location, body.model)

    @app.delete("/api/devices/{mac}")
    def delete_device(mac: str) -> DeviceDeleted:
        hub.delete_device(mac)
        return DeviceDeleted(deleted=mac)

    @app.get("/api/services")
    def services() -> list[ServiceInfo]:
        return hub.services()

    @app.put("/api/services")
    def set_services(body: ServicesBody) -> list[ServiceInfo]:
        ids = [it.id for it in body.services]
        channels = {it.id: it.channel_id for it in body.services if it.channel_id}
        return hub.set_services(ids, channels)

    @app.get("/api/remote/context")
    def remote_context() -> RemoteContext:
        return hub.remote_context()

    @app.post("/api/remote/key/{key:path}")
    def press(key: str) -> KeyPressed:
        hub.press(key)
        return KeyPressed(key=key)

    @app.get("/api/remote/apps")
    def remote_apps() -> list[RemoteApp]:
        return hub.remote_apps()

    @app.get("/api/remote/apps/{app_id}/icon")
    def app_icon(app_id: str) -> Response:
        content, media_type = hub.app_icon(app_id)
        return Response(content, media_type=media_type, headers={"cache-control": "max-age=86400"})

    @app.post("/api/remote/apps/{app_id}/launch")
    def launch_app(app_id: str) -> AppLaunched:
        hub.launch_app(app_id)
        return AppLaunched(app_id=app_id)

    @app.get("/api/now-playing")
    def now_playing() -> NowPlaying:
        return hub.now_playing()

    @app.post("/api/tv/wake")
    def wake_tv(background: BackgroundTasks) -> WakeStarted:
        if hub.begin_wake():
            background.add_task(hub.run_wake)
        return WakeStarted(waking=True)

    @app.middleware("http")
    async def cache_policy(request: Request, call_next):
        response = await call_next(request)
        path = request.url.path
        if path.startswith("/api/") and "cache-control" not in response.headers:
            # The Android WebView otherwise serves stale API JSON from its HTTP cache.
            response.headers["Cache-Control"] = "no-store"
        elif path == "/" or path.endswith(".html"):
            response.headers["Cache-Control"] = "no-cache"
        return response

    if static_dir is not None and static_dir.is_dir():
        app.mount("/", StaticFiles(directory=static_dir, html=True), name="ui")
    return app
