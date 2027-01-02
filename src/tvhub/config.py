import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal


RokuMode = Literal["direct", "remote"]

# A film below this many TMDB votes is a deep cut, for selection quotas and offline metrics alike.
DEEP_CUT_VOTES = 2000

DEFAULT_SERVICES: tuple[str, ...] = ("tubi", "prime", "crave")

DEFAULT_FAVOURITE_DIRECTORS: tuple[str, ...] = (
    "Quentin Tarantino",
    "Martin Scorsese",
    "David Lynch",
    "John Carpenter",
    "Joel Coen",
    "Ethan Coen",
    "Brian De Palma",
    "Lana Wachowski",
    "Lilly Wachowski",
    "Paul Thomas Anderson",
    "Paul Verhoeven",
    "David Cronenberg",
    "Stanley Kubrick",
    "Francis Ford Coppola",
    "Ingmar Bergman",
    "William Friedkin",
    "Ridley Scott",
    "Sergio Leone",
    "George Miller",
    "Peter Jackson",
    "Park Chan-wook",
    "Alejandro Jodorowsky",
    "Robert Eggers",
)


@dataclass(frozen=True)
class RecommendConfig:
    model: str = "deepseek-chat"
    slot_new: int = 3
    slot_gem: int = 5
    slot_classic: int = 2
    fame_votes: int = 5000
    new_window_years: int = 2
    deep_cut_votes: int = DEEP_CUT_VOTES
    min_deep_cuts: int = 3
    min_recent: int = 2
    mmr_lambda: float = 0.7
    favourite_directors: tuple[str, ...] = DEFAULT_FAVOURITE_DIRECTORS
    cooldown_days: int = 30
    shown_ttl_days: int = 14
    pool_target: int = 30
    pool_floor: int = 10
    chunk_size: int = 10
    refill_budget: int = 100
    pool_max_age_days: int = 60
    taste_summary: str = ""


@dataclass(frozen=True)
class TursoConfig:
    url: str
    auth_token: str = field(repr=False)


@dataclass(frozen=True)
class Config:
    tv_ip: str | None = None
    host: str = "127.0.0.1"
    port: int = 8765
    db_path: Path = Path("data/tvhub.db")
    lbd: str = "lbd"
    lbd_python: str | None = None
    country: str = "CA"
    letterboxd_sync: bool = False
    recommend: RecommendConfig = field(default_factory=RecommendConfig)
    turso: TursoConfig | None = None
    tmdb_api_key: str | None = field(default=None, repr=False)
    youtube_api_key: str | None = field(default=None, repr=False)
    youtube_relevance_language: str | None = None
    roku_mode: RokuMode = "direct"
    api_token: str | None = field(default=None, repr=False)
    local_session: bool = False
    tv_mac: str | None = None
    justwatch_rate_rps: float = 2.0
    tmdb_rate_rps: float = 50.0
    toutv_rate_rps: float = 2.0


# Every secret read from the environment or .env; tests clear them all so a developer's shell never leaks into a run.
SECRET_ENV_VARS = (
    "TMDB_API_KEY", "YOUTUBE_API_KEY", "YOUTUBE_RELEVANCE_LANGUAGE", "TVHUB_API_TOKEN", "TURSO_AUTH_TOKEN",
    "DEEPSEEK_API_KEY",
)

# Where secrets are read from when no env_file is given; tests point it at an empty file (#246).
DOTENV = Path(".env")


def read_dotenv(path: Path | None = None) -> dict[str, str]:
    """Parse a simple KEY=VALUE .env file (default `DOTENV`, read at call time); ignore comments and blank lines."""
    try:
        lines = (path if path is not None else DOTENV).read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    values: dict[str, str] = {}
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):]
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key:
            values[key] = value
    return values


def _secret(name: str, env_file: Path | None) -> str | None:
    return os.environ.get(name) or read_dotenv(env_file).get(name) or None


def normalize_api_token(token: str | None) -> str | None:
    """A usable API token, or None when it is missing (the one rule).

    Unset, empty and whitespace-only all count as missing; a present token is stripped of
    surrounding whitespace. serve, create_app and load_config all use this one rule.
    """
    if token is None:
        return None
    stripped = token.strip()
    return stripped or None


def load_config(path: Path, env_file: Path | None = None) -> Config:
    if not path.exists():
        return Config(
            tmdb_api_key=_secret("TMDB_API_KEY", env_file),
            youtube_api_key=_secret("YOUTUBE_API_KEY", env_file),
            youtube_relevance_language=_secret("YOUTUBE_RELEVANCE_LANGUAGE", env_file),
            api_token=normalize_api_token(_secret("TVHUB_API_TOKEN", env_file)),
        )
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    if "service_rank" in data:
        raise ValueError(
            f"{path}: [service_rank] is no longer supported. Delete it and order the `services` list "
            "instead: first = most preferred."
        )
    defaults = Config()
    rec = dict(data.get("recommend", {}))
    rec_defaults = RecommendConfig()
    recommend = RecommendConfig(
        model=str(rec.get("model", rec_defaults.model)),
        slot_new=int(rec.get("slot_new", rec_defaults.slot_new)),
        slot_gem=int(rec.get("slot_gem", rec_defaults.slot_gem)),
        slot_classic=int(rec.get("slot_classic", rec_defaults.slot_classic)),
        fame_votes=int(rec.get("fame_votes", rec_defaults.fame_votes)),
        new_window_years=int(rec.get("new_window_years", rec_defaults.new_window_years)),
        deep_cut_votes=int(rec.get("deep_cut_votes", rec_defaults.deep_cut_votes)),
        min_deep_cuts=int(rec.get("min_deep_cuts", rec_defaults.min_deep_cuts)),
        min_recent=int(rec.get("min_recent", rec_defaults.min_recent)),
        mmr_lambda=float(rec.get("mmr_lambda", rec_defaults.mmr_lambda)),
        favourite_directors=tuple(
            str(d) for d in rec.get("favourite_directors", rec_defaults.favourite_directors)
        ),
        cooldown_days=int(rec.get("cooldown_days", rec_defaults.cooldown_days)),
        shown_ttl_days=int(rec.get("shown_ttl_days", rec_defaults.shown_ttl_days)),
        pool_target=int(rec.get("pool_target", rec_defaults.pool_target)),
        pool_floor=int(rec.get("pool_floor", rec_defaults.pool_floor)),
        chunk_size=int(rec.get("chunk_size", rec_defaults.chunk_size)),
        refill_budget=int(rec.get("refill_budget", rec_defaults.refill_budget)),
        pool_max_age_days=int(rec.get("pool_max_age_days", rec_defaults.pool_max_age_days)),
        taste_summary=str(rec.get("taste_summary", rec_defaults.taste_summary)),
    )
    turso = None
    if (section := data.get("turso")) is not None:
        if not isinstance(section, dict):
            raise ValueError(f"{path}: [turso] must be a table with a url key, not a value.")
        url = str(section.get("url", "")).strip()
        if not url:
            raise ValueError(
                f"{path}: [turso] is present but url is missing or empty. Delete the section to use "
                f'the local database at db_path, or set url = "libsql://<database>-<org>.turso.io".'
            )
        token = _secret("TURSO_AUTH_TOKEN", env_file)
        if not token:
            raise ValueError(
                f"{path}: [turso] is configured but TURSO_AUTH_TOKEN is not set "
                f"(environment or {env_file or DOTENV})."
            )
        turso = TursoConfig(url=url, auth_token=token)
    letterboxd_sync = False
    if (section := data.get("letterboxd")) is not None:
        if not isinstance(section, dict):
            raise ValueError(f"{path}: [letterboxd] must be a table with a sync key, not a value.")
        sync = section.get("sync", False)
        if not isinstance(sync, bool):
            raise ValueError(f"{path}: [letterboxd] sync must be true or false.")
        letterboxd_sync = sync
    roku_mode = data.get("roku_mode", defaults.roku_mode)
    if roku_mode not in ("direct", "remote"):
        raise ValueError(f'{path}: roku_mode must be "direct" or "remote", not {roku_mode!r}.')
    local_session = data.get("local_session", defaults.local_session)
    if not isinstance(local_session, bool):
        raise ValueError(f"{path}: local_session must be true or false.")
    return Config(
        tv_ip=data.get("tv_ip", defaults.tv_ip),
        host=data.get("host", defaults.host),
        port=int(data.get("port", defaults.port)),
        db_path=Path(data.get("db_path", defaults.db_path)),
        lbd=data.get("lbd", defaults.lbd),
        lbd_python=data.get("lbd_python", defaults.lbd_python),
        country=data.get("country", defaults.country),
        letterboxd_sync=letterboxd_sync,
        recommend=recommend,
        turso=turso,
        tmdb_api_key=_secret("TMDB_API_KEY", env_file),
        youtube_api_key=_secret("YOUTUBE_API_KEY", env_file),
        youtube_relevance_language=_secret("YOUTUBE_RELEVANCE_LANGUAGE", env_file),
        roku_mode=roku_mode,
        api_token=normalize_api_token(_secret("TVHUB_API_TOKEN", env_file)),
        local_session=local_session,
        tv_mac=data.get("tv_mac", defaults.tv_mac),
        justwatch_rate_rps=float(data.get("justwatch_rate_rps", defaults.justwatch_rate_rps)),
        tmdb_rate_rps=float(data.get("tmdb_rate_rps", defaults.tmdb_rate_rps)),
        toutv_rate_rps=float(data.get("toutv_rate_rps", defaults.toutv_rate_rps)),
    )
