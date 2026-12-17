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
    tmdb_id: int | None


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
