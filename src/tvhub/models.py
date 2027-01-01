import json
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import date
from typing import Literal


@dataclass(frozen=True)
class SearchHit:
    title: str
    year: int | None
    poster_url: str | None
    tmdb_id: int
    justwatch_id: str
    available: tuple[str, ...] = ()  # display names of subscribed services carrying the title, " VF" if French audio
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
    french_audio: bool = False  # JustWatch lists "fr" audio; False also when JustWatch lists no languages
    available_to: str | None = None  # ISO date (YYYY-MM-DD) the offer leaves the service, or None if open-ended


def dump_offers(offers: Sequence[StreamOffer]) -> str:
    return json.dumps([asdict(offer) for offer in offers])


def load_offers(raw: str) -> list[StreamOffer]:
    return [StreamOffer(**item) for item in json.loads(raw)]


RentalKind = Literal["rent", "buy"]


@dataclass(frozen=True)
class RentalOffer:
    """One store's rent or buy offer for a film, all qualities merged."""

    service_id: str  # JustWatch package technicalName, e.g. "itunes"
    service_name: str  # JustWatch package clearName, e.g. "Apple TV Store"
    kind: RentalKind
    price: str  # JustWatch's formatted lowest price, e.g. "CA$ 6.99"
    qualities: tuple[str, ...]  # "SD", "HD", "4K", lowest first
    vf: bool  # any of the store's offers of this kind has French audio
    url: str | None = None  # the store's page for the film (standardWebURL); None in rows cached before #184


@dataclass(frozen=True)
class RentalApp:
    """The Roku app that rents a film on the TV."""

    service_id: str  # the app's id in resolver.RENTAL_STORE_APPS, e.g. "prime"
    service_name: str
    content_id: str | None  # the film in that app; None opens the app's home


def check_rating(rating: float | None) -> float | None:
    if rating is None:
        return None
    if not 0.5 <= rating <= 5.0 or abs(rating * 2 - round(rating * 2)) > 1e-9:
        raise ValueError(f"rating must be between 0.5 and 5.0 in steps of 0.5, got {rating}")
    return rating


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
    vf: bool = False  # one of the service's offers has French audio


@dataclass(frozen=True)
class Link:
    service_id: str
    content_id: str
    media_type: str
    source: LinkSource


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
    target_url: str | None = None
