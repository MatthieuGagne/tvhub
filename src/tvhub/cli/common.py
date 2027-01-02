"""Helpers and error policy shared by CLI commands."""

import argparse
from datetime import date
from typing import Literal

from .. import diary_entry, library
from ..core import Hub
from ..errors import NotFound
from ..failures import CATALOGUE
from ..models import LogRequest, check_rating
from ..schemas import LogResult, MyEntry

# Failures the CLI reports as one line instead of a traceback.
EXPECTED_ERRORS: tuple[type[Exception], ...] = tuple(CATALOGUE)


def add_film_refs(parser: argparse.ArgumentParser, *, many: bool = False) -> None:
    help_ = "film id, tmdb:<id> or title"
    if many:
        parser.add_argument("refs", nargs="+", metavar="ref", help=help_)
    else:
        parser.add_argument("ref", help=help_)


def add_log_options(parser: argparse.ArgumentParser) -> None:
    """The diary fields of a new entry; read back with log_request()."""
    parser.add_argument("--date", type=date.fromisoformat, default=None, help="watched date (default: today)")
    parser.add_argument("--rating", type=float, help="0.5 to 5.0 in steps of 0.5")
    parser.add_argument("--review")
    parser.add_argument("--tags", default=None, help="comma-separated")
    parser.add_argument("--like", action="store_true")
    parser.add_argument("--rewatch", action="store_true")
    parser.add_argument("--edit", action="store_true", help="edit the existing entry instead of logging a new one")


def entry_choice(args: argparse.Namespace) -> Literal["edit", "rewatch"] | None:
    if args.edit:
        return "edit"
    if args.rewatch:
        return "rewatch"
    return None


def log_request(args: argparse.Namespace) -> LogRequest:
    return LogRequest(
        watched_date=args.date or date.today(),
        rating=check_rating(args.rating),
        review=args.review,
        liked=args.like,
        rewatch=args.rewatch,
        tags=diary_entry.parse_tags(args.tags),
    )


def merged_request(existing: MyEntry, args: argparse.Namespace) -> tuple[LogRequest, LogRequest]:
    """A re-log/edit request that keeps the entry's fields the CLI did not pass, and its `base` snapshot (#307)."""
    base = LogRequest(
        watched_date=date.fromisoformat(existing.watched_date),
        rating=existing.rating,
        review=existing.review_text,
        liked=existing.liked,
        tags=diary_entry.parse_tags(existing.tags),
    )
    req = LogRequest(
        watched_date=args.date or date.today(),
        rating=check_rating(args.rating) if args.rating is not None else existing.rating,
        review=args.review if args.review is not None else existing.review_text,
        liked=args.like or existing.liked,
        rewatch=args.rewatch,
        tags=diary_entry.parse_tags(args.tags) if args.tags is not None else base.tags,
    )
    return req, base


def log_with_choice(
    hub: Hub, film_id: int, args: argparse.Namespace, *, session_id: int | None = None
) -> LogResult:
    """`diary add` / `log` entry point: refuse a duplicate, merge a re-log/edit (#307)."""
    choice = entry_choice(args)
    existing = hub.film_entry(film_id)
    if existing is None:
        # A first-time log never names an entry choice; `--rewatch` still marks the fresh entry.
        return hub.log_film(film_id, log_request(args), session_id=session_id)
    if choice is None:
        raise SystemExit(f"film already has a diary entry (entry {existing.id}); use --edit or --rewatch")
    req, base = merged_request(existing, args)
    return hub.log_film(
        film_id, req, session_id=session_id, entry_choice=choice, entry_id=existing.id, base=base,
    )


def year_str(year: int | None) -> str:
    return str(year) if year is not None else "?"


def add_yes(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--yes", action="store_true", help="confirm this destructive change")


def require_yes(args: argparse.Namespace, action: str) -> None:
    if not args.yes:
        where = "the Sandbox" if args.sandbox else "the Live database"
        raise ValueError(f"{action} is destructive on {where}; re-run with --yes")


def resolve_playlist(hub: Hub, ref: str) -> int:
    """Playlist id, or a name (case-insensitive, must be unique)."""
    playlists = hub.playlists()
    cleaned = ref.strip()
    if cleaned.isdigit() and any(p.id == int(cleaned) for p in playlists):
        return int(cleaned)
    matches = [p.id for p in playlists if p.name.casefold() == cleaned.casefold()]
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
