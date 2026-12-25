"""Factories and error policy shared by CLI commands."""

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
