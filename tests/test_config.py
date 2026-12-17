from pathlib import Path

from tvhub.config import DEFAULT_SERVICES, Config, load_config


def test_missing_file_gives_defaults(tmp_path: Path) -> None:
    cfg = load_config(tmp_path / "nope.toml")
    assert cfg == Config()
    assert cfg.port == 8765
    assert cfg.services == DEFAULT_SERVICES
    assert cfg.country == "CA"


def test_values_are_read(tmp_path: Path) -> None:
    p = tmp_path / "config.toml"
    p.write_text(
        'tv_ip = "10.0.0.5"\nport = 9000\ndb_path = "x/y.db"\nservices = ["tubi"]\nlbd = "C:/bin/lbd.exe"\ncountry = "US"\n',
        encoding="utf-8",
    )
    cfg = load_config(p)
    assert cfg.tv_ip == "10.0.0.5"
    assert cfg.port == 9000
    assert cfg.db_path == Path("x/y.db")
    assert cfg.services == ("tubi",)
    assert cfg.lbd == "C:/bin/lbd.exe"
    assert cfg.host == "0.0.0.0"
    assert cfg.country == "US"
    assert cfg.service_rank == {}


def test_service_rank_is_read(tmp_path: Path) -> None:
    p = tmp_path / "config.toml"
    p.write_text('services = ["tubi", "crave"]\n[service_rank]\ncrave = 1\ntubi = 2\n', encoding="utf-8")
    cfg = load_config(p)
    assert cfg.service_rank == {"crave": 1, "tubi": 2}
