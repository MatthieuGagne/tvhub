import tomllib
from dataclasses import dataclass
from pathlib import Path

DEFAULT_SERVICES: tuple[str, ...] = ("tubi", "prime", "crave")


@dataclass(frozen=True)
class Config:
    tv_ip: str | None = None
    host: str = "0.0.0.0"
    port: int = 8765
    db_path: Path = Path("data/tvhub.db")
    services: tuple[str, ...] = DEFAULT_SERVICES
    lbd: str = "lbd"
    country: str = "CA"


def load_config(path: Path) -> Config:
    if not path.exists():
        return Config()
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    defaults = Config()
    return Config(
        tv_ip=data.get("tv_ip", defaults.tv_ip),
        host=data.get("host", defaults.host),
        port=int(data.get("port", defaults.port)),
        db_path=Path(data.get("db_path", defaults.db_path)),
        services=tuple(data.get("services", defaults.services)),
        lbd=data.get("lbd", defaults.lbd),
        country=data.get("country", defaults.country),
    )
