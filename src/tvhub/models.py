from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class FilmInfo:
    slug: str
    title: str
    year: int | None
    poster_url: str | None
    runtime: int | None
    director: str | None


@dataclass(frozen=True)
class StreamOffer:
    """One 'stream' option from `lbd watch`, with the service's own URL."""

    service_id: str  # lbd/JustWatch id, e.g. "tubi-tv", "amazon-prime-video", "crave"
    service_name: str
    target_url: str


@dataclass(frozen=True)
class LogRequest:
    watched_date: date
    rating: float | None = None
    review: str | None = None
    liked: bool = False
    rewatch: bool = False
    tags: tuple[str, ...] = ()
