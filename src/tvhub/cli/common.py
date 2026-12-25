"""Factories and error policy shared by CLI commands."""

import argparse
from dataclasses import replace

from .. import library
from ..config import Config
from ..core import Conflict, Hub, NotFound
from ..deepseek import DeepSeekClient, DeepSeekError
from ..errors import DbUnreachable
from ..justwatch import JustWatch, JustWatchError
from ..letterboxd import Letterboxd, LbdError, entry_runner, subprocess_runner
from ..roku import Roku, RokuError, RokuUnreachable
from ..tmdb import Tmdb, TmdbError
from ..toutv import TouTv, TouTvError
from ..youtube import YouTube

# Failures the CLI reports as one line instead of a traceback.
EXPECTED_ERRORS: tuple[type[Exception], ...] = (
    RokuError, LbdError, DeepSeekError, JustWatchError, TouTvError, TmdbError, ValueError, NotFound, Conflict,
    DbUnreachable,
)


def make_roku(config: Config) -> Roku:
    if not config.tv_ip:
        raise RokuUnreachable("tv_ip is not set in config.toml (run: tvhub probe discover)")
    return Roku(config.tv_ip)


def make_letterboxd(config: Config) -> Letterboxd:
    return Letterboxd(subprocess_runner(config.lbd), entry=entry_runner(config.lbd_python))


def make_justwatch(config: Config) -> JustWatch:
    return JustWatch(country=config.country, rate=config.justwatch_rate_rps)


def make_toutv(config: Config) -> TouTv:
    return TouTv(rate=config.toutv_rate_rps)


def make_tmdb(config: Config) -> Tmdb:
    return Tmdb(config.tmdb_api_key, rate=config.tmdb_rate_rps)


def make_youtube(config: Config) -> YouTube:
    return YouTube(
        config.youtube_api_key,
        region_code=config.country,
        relevance_language=config.youtube_relevance_language,
    )


def make_hub(config: Config) -> Hub:
    return Hub(
        config.db_path, make_letterboxd(config), make_justwatch(config), lambda: make_roku(config),
        toutv=make_toutv(config),
        tmdb=make_tmdb(config),
        youtube=make_youtube(config),
        deepseek=DeepSeekClient(model=config.recommend.model),
        recommend_config=config.recommend,
        turso=config.turso,
        letterboxd_sync=config.letterboxd_sync,
        roku_mode=config.roku_mode,
    )


def add_db_group(parent: argparse.ArgumentParser) -> argparse._SubParsersAction:
    """Subcommands under `parent`, each taking --db before or after the subcommand name."""
    add_db_option(parent)
    return parent.add_subparsers(dest=f"{parent.prog.split()[-1]}_cmd")


def add_db_option(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--db", choices=("local", "prod"), default="local", help=_DB_HELP)


def add_db_leaf(group: argparse._SubParsersAction, name: str, **kwargs) -> argparse.ArgumentParser:
    leaf = group.add_parser(name, **kwargs)
    # SUPPRESS: an omitted leaf --db keeps the group's value instead of resetting it to local.
    leaf.add_argument("--db", choices=("local", "prod"), default=argparse.SUPPRESS, help=_DB_HELP)
    return leaf


_DB_HELP = "local: the SQLite file at db_path, no sync (default); prod: the shared Turso database"


def add_yes(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--yes", action="store_true", help="confirm this destructive change")


def require_yes(args: argparse.Namespace, action: str) -> None:
    if not args.yes:
        raise ValueError(f"{action} is destructive on the {args.db} database; re-run with --yes")


def make_target_hub(config: Config, args: argparse.Namespace) -> Hub:
    """A Hub on the database named by --db, never the one [turso]'s presence implies."""
    if args.db == "prod":
        if config.turso is None:
            raise ValueError("--db prod needs a [turso] section in the config")
    else:
        config = replace(config, turso=None)
    hub = make_hub(config)
    hub.startup()
    return hub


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
        with hub._db() as conn:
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
