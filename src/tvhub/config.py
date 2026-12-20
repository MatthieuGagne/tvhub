import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from .deepseek import read_dotenv

RokuMode = Literal["direct", "remote"]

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
    slot_new: int = 4
    slot_gem: int = 8
    slot_classic: int = 3
    fame_votes: int = 5000
    new_window_years: int = 2
    new_min_votes: int = 50
    gem_min_votes: int = 150
    favourite_directors: tuple[str, ...] = DEFAULT_FAVOURITE_DIRECTORS
    cooldown_days: int = 30
    # Local playlists whose films count like "Want it" answers: taste input and labelled candidates.
    want_playlists: tuple[str, ...] = ("Fantasia picks",)

    @property
    def batch_size(self) -> int:
        return self.slot_new + self.slot_gem + self.slot_classic


@dataclass(frozen=True)
class TursoConfig:
    url: str
    auth_token: str = field(repr=False)


@dataclass(frozen=True)
class Config:
    tv_ip: str | None = None
    host: str = "0.0.0.0"
    port: int = 8765
    db_path: Path = Path("data/tvhub.db")
    services: tuple[str, ...] = DEFAULT_SERVICES
    lbd: str = "lbd"
    country: str = "CA"
    letterboxd_sync: bool = False
    recommend: RecommendConfig = field(default_factory=RecommendConfig)
    turso: TursoConfig | None = None
    tmdb_api_key: str | None = field(default=None, repr=False)
    roku_mode: RokuMode = "direct"
    api_token: str | None = field(default=None, repr=False)


def _secret(name: str, env_file: Path) -> str | None:
    return os.environ.get(name) or read_dotenv(env_file).get(name) or None


def load_config(path: Path, env_file: Path = Path(".env")) -> Config:
    if not path.exists():
        return Config(
            tmdb_api_key=_secret("TMDB_API_KEY", env_file), api_token=_secret("TVHUB_API_TOKEN", env_file)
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
        new_min_votes=int(rec.get("new_min_votes", rec_defaults.new_min_votes)),
        gem_min_votes=int(rec.get("gem_min_votes", rec_defaults.gem_min_votes)),
        favourite_directors=tuple(
            str(d) for d in rec.get("favourite_directors", rec_defaults.favourite_directors)
        ),
        cooldown_days=int(rec.get("cooldown_days", rec_defaults.cooldown_days)),
        want_playlists=tuple(str(p) for p in rec.get("want_playlists", rec_defaults.want_playlists)),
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
                f"(environment or {env_file})."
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
    return Config(
        tv_ip=data.get("tv_ip", defaults.tv_ip),
        host=data.get("host", defaults.host),
        port=int(data.get("port", defaults.port)),
        db_path=Path(data.get("db_path", defaults.db_path)),
        services=tuple(data.get("services", defaults.services)),
        lbd=data.get("lbd", defaults.lbd),
        country=data.get("country", defaults.country),
        letterboxd_sync=letterboxd_sync,
        recommend=recommend,
        turso=turso,
        tmdb_api_key=_secret("TMDB_API_KEY", env_file),
        roku_mode=roku_mode,
        api_token=_secret("TVHUB_API_TOKEN", env_file),
    )
