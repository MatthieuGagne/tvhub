"""Which database and which providers a command gets: the one place a Config becomes a wired tvhub."""

from pathlib import Path

from .config import Config
from .core import Hub, HubSettings, Providers, utcnow
from .db import Database
from .deepseek import DeepSeekClient
from .justwatch import JustWatch
from .letterboxd import Letterboxd, entry_runner, subprocess_runner
from .pluto import Pluto
from .roku import Roku, RokuUnreachable
from .sync import Sync
from .tmdb import Tmdb
from .toutv import TouTv
from .youtube import YouTube


def sandbox_path(db_path: Path) -> Path:
    """The Sandbox file next to the Live database file: data/tvhub.db -> data/tvhub.sandbox.db."""
    return db_path.with_name(f"{db_path.stem}.sandbox{db_path.suffix}")


def database(config: Config, *, sandbox: bool) -> Database:
    if sandbox:
        path = sandbox_path(config.db_path)
        assert path != config.db_path
        return Database(path, None, sandbox=True)
    return Database(config.db_path, config.turso)


def letterboxd(config: Config) -> Letterboxd:
    return Letterboxd(subprocess_runner(config.lbd), entry=entry_runner(config.lbd_python))


def justwatch(config: Config) -> JustWatch:
    return JustWatch(country=config.country, rate=config.justwatch_rate_rps)


def tmdb(config: Config) -> Tmdb:
    return Tmdb(config.tmdb_api_key, rate=config.tmdb_rate_rps)


def roku(config: Config) -> Roku:
    if not config.tv_ip:
        raise RokuUnreachable("tv_ip is not set in config.toml (run: tvhub probe discover)")
    return Roku(config.tv_ip)


def providers(config: Config) -> Providers:
    return Providers(
        letterboxd=letterboxd(config),
        justwatch=justwatch(config),
        roku=lambda: roku(config),
        toutv=TouTv(rate=config.toutv_rate_rps),
        pluto=Pluto(),
        tmdb=tmdb(config),
        youtube=YouTube(
            config.youtube_api_key,
            region_code=config.country,
            relevance_language=config.youtube_relevance_language,
        ),
        deepseek=DeepSeekClient(model=config.recommend.model),
    )


def _make_sync(config: Config, target: Database, client: Letterboxd, *, sandbox: bool) -> Sync:
    return Sync(target.connect, client, utcnow, enabled=config.letterboxd_sync, sandbox=sandbox)


def sync(config: Config, *, sandbox: bool) -> Sync:
    return _make_sync(config, database(config, sandbox=sandbox), letterboxd(config), sandbox=sandbox)


def hub(config: Config, *, sandbox: bool) -> Hub:
    target = database(config, sandbox=sandbox)
    services = providers(config)
    settings = HubSettings(
        recommend=config.recommend,
        roku_mode=config.roku_mode,
        tv_ip=config.tv_ip,
        tv_mac=config.tv_mac,
        mac_file=config.db_path.with_name("tvhub.tv-mac"),
    )
    return Hub(target, services, settings, sync=_make_sync(config, target, services.letterboxd, sandbox=sandbox))
