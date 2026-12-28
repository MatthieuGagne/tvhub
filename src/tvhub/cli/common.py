"""Helpers and error policy shared by CLI commands."""

import argparse
from datetime import date

from .. import library
from ..core import Conflict, Hub, NotFound
from ..deepseek import DeepSeekError
from ..errors import DbUnreachable, SandboxNotSynced
from ..justwatch import JustWatchError
from ..letterboxd import LbdError
from ..models import LogRequest
from ..roku import RokuError
from ..tmdb import TmdbError
from ..toutv import TouTvError

# Failures the CLI reports as one line instead of a traceback.
EXPECTED_ERRORS: tuple[type[Exception], ...] = (
    RokuError, LbdError, DeepSeekError, JustWatchError, TouTvError, TmdbError, ValueError, NotFound, Conflict,
    DbUnreachable, SandboxNotSynced,
)


def add_film_refs(parser: argparse.ArgumentParser, *, many: bool = False) -> None:
    help_ = "film id, tmdb:<id> or title"
    if many:
        parser.add_argument("refs", nargs="+", metavar="ref", help=help_)
    else:
        parser.add_argument("ref", help=help_)


def add_log_options(parser: argparse.ArgumentParser) -> None:
    """The diary fields of a new entry; read back with log_request()."""
    parser.add_argument("--date", type=date.fromisoformat, default=date.today(), help="watched date (default: today)")
    parser.add_argument("--rating", type=float, help="0.5 to 5.0 in steps of 0.5")
    parser.add_argument("--review")
    parser.add_argument("--tags", default="", help="comma-separated")
    parser.add_argument("--like", action="store_true")
    parser.add_argument("--rewatch", action="store_true")


def log_request(args: argparse.Namespace) -> LogRequest:
    return LogRequest(
        watched_date=args.date,
        rating=check_rating(args.rating),
        review=args.review,
        liked=args.like,
        rewatch=args.rewatch,
        tags=split_tags(args.tags),
    )


def split_tags(value: str) -> tuple[str, ...]:
    return tuple(t.strip() for t in value.split(",") if t.strip())


def year_str(year: int | None) -> str:
    return str(year) if year is not None else "?"


def add_yes(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--yes", action="store_true", help="confirm this destructive change")


def require_yes(args: argparse.Namespace, action: str) -> None:
    if not args.yes:
        where = "the Sandbox" if args.sandbox else "the Live database"
        raise ValueError(f"{action} is destructive on {where}; re-run with --yes")


def check_rating(rating: float | None) -> float | None:
    if rating is None:
        return None
    if not 0.5 <= rating <= 5.0 or abs(rating * 2 - round(rating * 2)) > 1e-9:
        raise ValueError(f"rating must be between 0.5 and 5.0 in steps of 0.5, got {rating}")
    return rating


def resolve_playlist(hub: Hub, ref: str) -> int:
    """Playlist id, or a name (case-insensitive, must be unique)."""
    playlists = hub.playlists()
    cleaned = ref.strip()
    if cleaned.isdigit() and any(p["id"] == int(cleaned) for p in playlists):
        return int(cleaned)
    matches = [p["id"] for p in playlists if p["name"].casefold() == cleaned.casefold()]
    if len(matches) == 1:
        return matches[0]
    if matches:
        raise ValueError(f"several playlists are named {ref!r}; use its id ({', '.join(map(str, matches))})")
    raise NotFound(f"playlist {ref!r}")


def resolve_cli_ref(hub: Hub, ref: str) -> int:
    """Film id, tmdb:<id>, or a title (first search hit)."""
    cleaned = ref.strip()
    if cleaned.isdigit():
        with hub.database.connect() as conn:
            if library.get_film(conn, int(cleaned)) is not None:
                return int(cleaned)
        return _resolve_by_title(hub, ref)
    try:
        return hub.resolve_ref(cleaned)
    except ValueError:
        return _resolve_by_title(hub, ref)


def _resolve_by_title(hub: Hub, ref: str) -> int:
    hits = [h for h in hub.search(ref) if h.tmdb_id is not None]
    if not hits:
        raise SystemExit(f"no film found for {ref!r}")
    hit = hits[0]
    return hub.resolve_ref(f"tmdb:{hit.tmdb_id}", hit.title, hit.year, justwatch_id=hit.justwatch_id)
