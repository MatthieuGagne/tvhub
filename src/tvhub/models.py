from dataclasses import dataclass
from datetime import date
from typing import Literal


@dataclass(frozen=True)
class SearchHit:
    title: str
    year: int | None
    poster_url: str | None
    tmdb_id: int
    justwatch_id: str
    available: tuple[str, ...] = ()  # display names of subscribed services carrying the title
    seen: bool = False
    rating: float | None = None  # most recent diary rating
    liked: bool = False


TouTvKind = Literal["film", "serie"]


@dataclass(frozen=True)
class TouTvTitle:
    kind: TouTvKind
    slug: str
    key: str
    title: str
    info: str
    tier: str
    image_url: str = ""  # landscape card art, "" when TOU.TV has none
    tmdb_id: int | None = None
    year: int | None = None
    poster_url: str | None = None  # TMDB 2:3 poster, None when unmatched


@dataclass(frozen=True)
class YouTubeVideo:
    video_id: str
    title: str
    channel: str
    thumbnail_url: str = ""


@dataclass(frozen=True)
class StreamOffer:
    """One playable offer from JustWatch."""

    service_id: str  # JustWatch package technicalName, e.g. "tubitv", "amazonprimevideo"
    service_name: str  # JustWatch package clearName
    target_url: str  # the service's own URL for the title


@dataclass(frozen=True)
class LogRequest:
    watched_date: date
    rating: float | None = None
    review: str | None = None
    liked: bool = False
    rewatch: bool = False
    tags: tuple[str, ...] = ()


PlanKind = Literal["deep_link", "open"]
LinkSource = Literal["manual", "auto"]


@dataclass(frozen=True)
class ServiceState:
    id: str  # tvhub service id, e.g. "tubi"
    name: str
    channel_id: str | None
    subscribed: bool
    priority: int


@dataclass(frozen=True)
class WatchOption:
    """One service offering a film, for the Film screen's where-to-watch list."""

    service_name: str
    subscribed: bool


@dataclass(frozen=True)
class Link:
    service_id: str
    content_id: str
    media_type: str
    source: LinkSource
    verified: bool


@dataclass(frozen=True)
class Plan:
    service_id: str
    service_name: str
    kind: PlanKind
    channel_id: str
    content_id: str | None
    media_type: str | None
    post_launch_key: str | None
    link_source: LinkSource | None
    verified: bool
