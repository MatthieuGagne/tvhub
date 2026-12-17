import tomllib
from dataclasses import dataclass, field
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
    service_rank: dict[str, int] = field(default_factory=dict)  # lower is better; 1 = first pick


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
        service_rank={str(k): int(v) for k, v in dict(data.get("service_rank", {})).items()},
    )
