"""HTTP response models: the one place a database row becomes what the phone receives.

Row-backed models convert with from_row, which reads exactly the model's fields, so a new
column changes no response until a model declares it, and SQLite 0/1 becomes bool.
"""

from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict

from .models import PlanKind, TouTvKind
from .syncstate import SyncState


class Schema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    @classmethod
    def from_row(cls, row: Any, **extra: Any) -> Self:
        return cls.model_validate({
            **{name: row[name] for name in cls.model_fields if name not in extra},
            **extra,
        })


class Page[T](Schema):
    items: list[T]
    has_more: bool
    next: str | None
    total: int | None

    @classmethod
    def paged(cls, items: list[T], offset: int, total: int, **extra: Any) -> Self:
        """A page of an offset-paged local list of `total` items."""
        has_more = offset + len(items) < total
        return cls(items=items, has_more=has_more, total=total,
                   next=str(offset + len(items)) if has_more else None, **extra)


class MyEntry(Schema):
    id: int
    watched_date: str
    rating: float | None
    liked: bool
    review_text: str | None
    tags: str | None


class LogResult(Schema):
    diary_entry_id: int
    lb_sync_state: SyncState


class DiaryEntry(Schema):
    id: int
    film_id: int
    watched_date: str
    rating: float | None
    liked: bool
    rewatch: bool
    review_text: str | None
    tags: str | None
    origin: str
    lb_sync_state: SyncState
    lb_error: str | None
    title: str
    year: int | None
    letterboxd_slug: str | None
    poster_url: str | None


class DiaryPage(Page[DiaryEntry]):
    pass


class DiaryDeleted(Schema):
    deleted: int


class Film(Schema):
    id: int
    title: str
    year: int | None
    poster_url: str | None
    runtime: int | None
    director: str | None
    tmdb_id: int | None
    justwatch_id: str | None
    letterboxd_slug: str | None


class Plan(Schema):
    service_id: str
    service_name: str
    kind: PlanKind
    channel_id: str
    content_id: str | None
    media_type: str | None
    post_launch_key: str | None
    link_source: Literal["manual", "auto"] | None
    target_url: str | None = None


class WatchOption(Schema):
    service_name: str
    subscribed: bool
    vf: bool


class RentalApp(Schema):
    service_id: str
    service_name: str
    content_id: str | None


class RentalOffer(Schema):
    service_id: str
    service_name: str
    kind: Literal["rent", "buy"]
    price: str
    qualities: list[str]
    vf: bool
    tv: RentalApp | None  # None: the store has no Roku app


class FilmDetails(Schema):
    overview: str | None
    cast: list[str]
    trailer_key: str | None
    french_title: str | None
    genres: list[str]
    countries: list[str]
    imdb_score: float | None
    imdb_votes: int | None
    tmdb_score: float | None
    jw_score: float | None


class FilmDetail(Schema):
    film: Film
    plans: list[Plan]
    where_to_watch: list[WatchOption]
    rentals: list[RentalOffer]
    youtube_rental: str | None
    details: FilmDetails
    my_entry: MyEntry | None


class SearchHit(Schema):
    title: str
    year: int | None
    poster_url: str | None
    tmdb_id: int | None
    justwatch_id: str
    available: list[str]
    seen: bool
    rating: float | None
    liked: bool


class SearchPage(Page[SearchHit]):
    pass


class SimilarFilm(Schema):
    film_id: int | None
    tmdb_id: int
    title: str
    year: int | None
    poster_url: str | None
    available: list[str] | None


class LovedFilm(Schema):
    film_id: int
    tmdb_id: int
    title: str
    year: int | None
    poster_url: str | None
    rating: float


class FilmSimilar(Schema):
    seen: bool
    similar: list[SimilarFilm]
    loved: list[LovedFilm]


class Session(Schema):
    id: int
    film_id: int
    service_id: str | None
    plan: str
    status: Literal["playing", "finished", "unfinished", "not_watched"]
    started_at: str
    last_position_s: int | None
    duration_s: int | None
    launch_check: Literal["pending", "ok", "failed"]
    diary_entry_id: int | None
    manual: bool
    title: str
    poster_url: str | None
    backdrop_url: str | None
    year: int | None
    runtime: int | None
    channel_id: str | None


class SessionLibrary(Schema):
    my_entry: MyEntry | None
    playlists: list[str]


class OpenSession(Session):
    library: SessionLibrary


class CurrentSessions(Schema):
    open: OpenSession | None
    continue_watching: list[Session]


class PostLaunch(Schema):
    key: str
    settle_s: float
    attempts: int
    retry_s: float


class EcpAction(Schema):
    channel_id: str
    params: dict[str, str] | None
    post_launch: PostLaunch | None
    verify_delay_s: float | None
    channel_timeout_s: float
    channel_poll_s: float
    player_poll_s: float


class LaunchResult(Schema):
    plan: Plan
    session_id: int | None
    action: EcpAction | None


class Playlist(Schema):
    id: int
    name: str
    description: str | None
    source: Literal["local", "letterboxd"]
    remove_when_watched: bool


class PlaylistSummary(Playlist):
    film_count: int
    poster_url: str | None


class PlaylistEntry(Film):
    position: int
    note: str | None
    available: list[str] | None


class PlaylistDetail(Page[PlaylistEntry]):
    playlist: Playlist


class Added(Schema):
    added: bool


class Removed(Schema):
    removed: bool


class Moved(Schema):
    moved: bool


class Deleted(Schema):
    deleted: bool


RecommendationSlot = Literal["new", "gem", "classic"]


class RecommendationItem(Schema):
    id: int
    batch_id: int
    position: int
    film_id: int
    title: str
    year: int | None
    poster_url: str | None
    available: str | None
    source: Literal["llm", "tmdb", "letterboxd", "both"]
    score: float
    pool_score: float | None
    llm_confidence: float | None
    reason: str
    slot: RecommendationSlot | None
    taste_score: float | None
    ranker_fit: float | None
    vote_average: float | None
    vote_count: int | None
    feedback_reason: Literal["known", "mood", "weak"] | None
    feedback: Literal["seen", "not_seen", "dismissed"] | None
    feedback_at: str | None


class MaybeLaterItem(RecommendationItem):
    batch_created_at: str


class RecommendationStats(Schema):
    drops: dict[str, int]
    slots: dict[RecommendationSlot, int]
    degraded: bool


class RecommendationBatch(Schema):
    id: int
    created_at: str
    status: str
    model: str | None
    error: str | None
    note: str | None
    stats: RecommendationStats | None


class MoodParsed(Schema):
    anchors: list[str]
    genres: list[str]
    keywords: list[tuple[int, str]]
    era: tuple[int | None, int | None] | None
    runtime_max: int | None
    countries: list[str]
    popularity: str | None
    vibe: str | None


class MoodState(Schema):
    prompt: str
    once: bool
    parsed: MoodParsed | None
    loosened: list[str]
    status: Literal["parsing", "filling", "ok", "error"]
    error: str | None


class Recommendations(Schema):
    status: Literal["running", "ok", "failed"] | None
    error: str | None
    last_error: str | None
    running_since: str | None
    batch: RecommendationBatch | None
    items: list[RecommendationItem]
    maybe_later: list[MaybeLaterItem]
    queue_size: int
    mood: MoodState | None


class RefreshStarted(Schema):
    status: Literal["running"]
    batch_id: int


class OfferRefresh(Schema):
    status: Literal["started", "running"]


class MoodSet(Schema):
    mood: MoodState


class ReasonResult(Schema):
    item: RecommendationItem | None


class FeedbackResult(ReasonResult):
    diary_entry_id: int | None = None
    lb_sync_state: SyncState | None = None


class Health(Schema):
    tv: Literal["connected", "standby", "unreachable", "control_disabled", "remote"]
    wakeable: bool = False
    waking: bool = False
    wake_error: str | None = None


class WakeStarted(Schema):
    waking: bool = True


class SyncFailure(Schema):
    id: int
    error: str


class SyncReport(Schema):
    synced: int
    updated: int
    deleted: int
    failed: list[SyncFailure]
    planned: list[int]


class LetterboxdStatus(Schema):
    enabled: bool
    counts: dict[str, int]


class TouTvTitle(Schema):
    kind: TouTvKind
    slug: str
    key: str
    title: str
    info: str
    tier: str
    image_url: str
    tmdb_id: int | None
    year: int | None
    poster_url: str | None


class TouTvPage(Page[TouTvTitle]):
    pass


class YouTubeVideo(Schema):
    video_id: str
    title: str
    channel: str
    thumbnail_url: str


class YouTubePage(Page[YouTubeVideo]):
    pass


class DeviceRecord(Schema):
    mac: str
    name: str | None
    location: str | None
    model: str | None
    updated_at: str


class DeviceDeleted(Schema):
    deleted: str


class ServiceInfo(Schema):
    id: str
    name: str
    channel_id: str | None
    app_name_re: str
    deep_linkable: bool
    subscribed: bool
    priority: int


class RemoteContext(Schema):
    subscribed_channels: list[str]


class KeyPressed(Schema):
    key: str


class RemoteApp(Schema):
    id: str
    name: str
    subscribed: bool


class AppLaunched(Schema):
    app_id: str


class NowPlayingApp(Schema):
    id: str
    name: str


class NowPlaying(Schema):
    app: NowPlayingApp | None
    state: str
    position_s: int | None
    duration_s: int | None
