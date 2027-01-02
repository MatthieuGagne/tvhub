from pathlib import Path

import pytest

from tvhub.config import DEFAULT_FAVOURITE_DIRECTORS, Config, RecommendConfig, load_config


def test_default_env_file_is_read_at_call_time(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """conftest swaps the default .env per test; a default bound at import would read the repo's real one."""
    env = tmp_path / "other.env"
    env.write_text("TVHUB_API_TOKEN=sentinel\n", encoding="utf-8")
    monkeypatch.setattr("tvhub.config.DOTENV", env)
    assert load_config(tmp_path / "nope.toml").api_token == "sentinel"


def test_tests_never_see_the_repo_env_file(tmp_path: Path) -> None:
    assert load_config(tmp_path / "nope.toml").api_token is None


def test_missing_file_gives_defaults(tmp_path: Path) -> None:
    cfg = load_config(tmp_path / "nope.toml", env_file=tmp_path / "none.env")
    assert cfg == Config()
    assert cfg.port == 8765
    assert cfg.country == "CA"
    assert (cfg.recommend.slot_new, cfg.recommend.slot_gem, cfg.recommend.slot_classic) == (3, 5, 2)
    assert (cfg.recommend.deep_cut_votes, cfg.recommend.min_deep_cuts, cfg.recommend.min_recent) == (2000, 3, 2)
    assert cfg.recommend.mmr_lambda == 0.7
    assert cfg.recommend.favourite_directors == (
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
    assert cfg.recommend.favourite_directors == DEFAULT_FAVOURITE_DIRECTORS


def test_values_are_read(tmp_path: Path) -> None:
    p = tmp_path / "config.toml"
    p.write_text(
        'tv_ip = "10.0.0.5"\nport = 9000\ndb_path = "x/y.db"\nlbd = "C:/bin/lbd.exe"\ncountry = "US"\n',
        encoding="utf-8",
    )
    cfg = load_config(p)
    assert cfg.tv_ip == "10.0.0.5"
    assert cfg.port == 9000
    assert cfg.db_path == Path("x/y.db")
    assert cfg.lbd == "C:/bin/lbd.exe"
    assert cfg.host == "127.0.0.1"
    assert cfg.country == "US"


def test_recommend_section_is_read(tmp_path: Path) -> None:
    p = tmp_path / "config.toml"
    p.write_text(
        '[recommend]\nmodel = "deepseek-reasoner"\nslot_new = 2\nslot_gem = 5\nslot_classic = 3\n'
        'fame_votes = 4000\nnew_window_years = 3\n'
        'deep_cut_votes = 1500\nmin_deep_cuts = 4\nmin_recent = 3\nmmr_lambda = 0.5\n'
        'favourite_directors = ["Wong Kar-wai", "Denis Villeneuve"]\n'
        'cooldown_days = 14\nshown_ttl_days = 21\npool_target = 40\npool_floor = 12\n'
        'chunk_size = 8\nrefill_budget = 80\npool_max_age_days = 45\n',
        encoding="utf-8",
    )
    cfg = load_config(p)
    assert cfg.recommend.model == "deepseek-reasoner"
    assert cfg.recommend.slot_new == 2
    assert cfg.recommend.slot_gem == 5
    assert cfg.recommend.slot_classic == 3
    assert cfg.recommend.slot_new + cfg.recommend.slot_gem + cfg.recommend.slot_classic == 10
    assert cfg.recommend.fame_votes == 4000
    assert cfg.recommend.new_window_years == 3
    assert cfg.recommend.deep_cut_votes == 1500
    assert cfg.recommend.min_deep_cuts == 4
    assert cfg.recommend.min_recent == 3
    assert cfg.recommend.mmr_lambda == 0.5
    assert cfg.recommend.favourite_directors == ("Wong Kar-wai", "Denis Villeneuve")
    assert cfg.recommend.cooldown_days == 14
    assert cfg.recommend.shown_ttl_days == 21
    assert cfg.recommend.pool_target == 40
    assert cfg.recommend.pool_floor == 12
    assert cfg.recommend.chunk_size == 8
    assert cfg.recommend.refill_budget == 80
    assert cfg.recommend.pool_max_age_days == 45


def test_slot_gem_alone_keeps_other_slot_defaults(tmp_path: Path) -> None:
    p = tmp_path / "config.toml"
    p.write_text('[recommend]\nslot_gem = 6\n', encoding="utf-8")
    cfg = load_config(p)
    assert cfg.recommend.slot_gem == 6
    assert cfg.recommend.slot_new + cfg.recommend.slot_gem + cfg.recommend.slot_classic == 11


def test_recommend_taste_summary_loads(tmp_path: Path) -> None:
    p = tmp_path / "config.toml"
    p.write_text('[recommend]\ntaste_summary = "Loves westerns."\n', encoding="utf-8")
    cfg = load_config(p)
    assert cfg.recommend.taste_summary == "Loves westerns."


def test_recommend_defaults() -> None:
    rec = RecommendConfig()
    assert (rec.slot_new, rec.slot_gem, rec.slot_classic) == (3, 5, 2)
    assert rec.shown_ttl_days == 14
    assert rec.cooldown_days == 30
    assert rec.pool_target == 30
    assert rec.pool_floor == 10
    assert rec.chunk_size == 10
    assert rec.refill_budget == 100
    assert rec.pool_max_age_days == 60


def test_rate_limit_defaults() -> None:
    cfg = Config()
    assert cfg.justwatch_rate_rps == 2.0
    assert cfg.tmdb_rate_rps == 50.0
    assert cfg.toutv_rate_rps == 2.0


def test_rate_limits_are_read(tmp_path: Path) -> None:
    p = tmp_path / "config.toml"
    p.write_text(
        "justwatch_rate_rps = 1.5\ntmdb_rate_rps = 0.5\ntoutv_rate_rps = 3\n",
        encoding="utf-8",
    )
    cfg = load_config(p, env_file=tmp_path / "none.env")
    assert cfg.justwatch_rate_rps == 1.5
    assert cfg.tmdb_rate_rps == 0.5
    assert cfg.toutv_rate_rps == 3.0


def test_service_rank_is_rejected_with_fix(tmp_path: Path) -> None:
    p = tmp_path / "config.toml"
    p.write_text('services = ["tubi", "crave"]\n[service_rank]\ncrave = 1\n', encoding="utf-8")
    with pytest.raises(ValueError, match=r"service_rank.*services"):
        load_config(p)


def test_no_turso_section_means_local_mode(tmp_path: Path) -> None:
    p = tmp_path / "config.toml"
    p.write_text('port = 9000\n', encoding="utf-8")
    assert load_config(p, env_file=tmp_path / "none.env").turso is None


def test_turso_token_read_from_dotenv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TURSO_AUTH_TOKEN", raising=False)
    p = tmp_path / "config.toml"
    p.write_text('[turso]\nurl = "libsql://db-org.turso.io"\n', encoding="utf-8")
    env = tmp_path / ".env"
    env.write_text("TURSO_AUTH_TOKEN=from-file\n", encoding="utf-8")
    cfg = load_config(p, env_file=env)
    assert cfg.turso is not None
    assert cfg.turso.url == "libsql://db-org.turso.io"
    assert cfg.turso.auth_token == "from-file"
    assert "from-file" not in repr(cfg)


def test_turso_env_var_wins_over_dotenv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TURSO_AUTH_TOKEN", "from-env")
    p = tmp_path / "config.toml"
    p.write_text('[turso]\nurl = "libsql://db-org.turso.io"\n', encoding="utf-8")
    env = tmp_path / ".env"
    env.write_text("TURSO_AUTH_TOKEN=from-file\n", encoding="utf-8")
    assert load_config(p, env_file=env).turso.auth_token == "from-env"


def test_turso_without_token_refuses_to_start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TURSO_AUTH_TOKEN", raising=False)
    p = tmp_path / "config.toml"
    p.write_text('[turso]\nurl = "libsql://db-org.turso.io"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="TURSO_AUTH_TOKEN"):
        load_config(p, env_file=tmp_path / "none.env")


def test_turso_section_without_url_does_not_fall_back(tmp_path: Path) -> None:
    p = tmp_path / "config.toml"
    p.write_text("[turso]\n", encoding="utf-8")
    with pytest.raises(ValueError, match="url"):
        load_config(p, env_file=tmp_path / "none.env")


def test_turso_section_with_empty_url_does_not_fall_back(tmp_path: Path) -> None:
    p = tmp_path / "config.toml"
    p.write_text('[turso]\nurl = ""\n', encoding="utf-8")
    with pytest.raises(ValueError, match="url"):
        load_config(p, env_file=tmp_path / "none.env")


def test_scalar_turso_is_rejected(tmp_path: Path) -> None:
    p = tmp_path / "config.toml"
    p.write_text('turso = "libsql://x"\n', encoding="utf-8")
    with pytest.raises(ValueError):
        load_config(p, env_file=tmp_path / "none.env")


def test_tmdb_key_from_env_not_in_repr(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("TMDB_API_KEY", "k123")
    path = tmp_path / "config.toml"
    path.write_text("", encoding="utf-8")
    config = load_config(path, env_file=tmp_path / ".env")
    assert config.tmdb_api_key == "k123"
    assert "k123" not in repr(config)


def test_letterboxd_sync_defaults_off_and_is_read(tmp_path: Path) -> None:
    p = tmp_path / "config.toml"
    p.write_text("", encoding="utf-8")
    assert load_config(p, env_file=tmp_path / "none.env").letterboxd_sync is False
    p.write_text("[letterboxd]\nsync = true\n", encoding="utf-8")
    assert load_config(p, env_file=tmp_path / "none.env").letterboxd_sync is True


def test_letterboxd_section_must_be_table_with_bool_sync(tmp_path: Path) -> None:
    p = tmp_path / "config.toml"
    p.write_text('letterboxd = "yes"\n', encoding="utf-8")
    with pytest.raises(ValueError, match=r"\[letterboxd\]"):
        load_config(p, env_file=tmp_path / "none.env")
    p.write_text('[letterboxd]\nsync = "yes"\n', encoding="utf-8")
    with pytest.raises(ValueError, match=r"\[letterboxd\] sync"):
        load_config(p, env_file=tmp_path / "none.env")


def test_local_session_defaults_off_and_is_read(tmp_path: Path) -> None:
    assert Config().local_session is False
    p = tmp_path / "config.toml"
    p.write_text('local_session = true\n', encoding="utf-8")
    assert load_config(p, env_file=tmp_path / "none.env").local_session is True
def test_roku_mode_defaults_to_direct_and_no_token(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TVHUB_API_TOKEN", raising=False)
    path = tmp_path / "config.toml"
    path.write_text('tv_ip = "1.2.3.4"\n', encoding="utf-8")
    config = load_config(path, env_file=tmp_path / ".env")
    assert config.roku_mode == "direct"
    assert config.api_token is None


def test_remote_mode_and_token_from_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TVHUB_API_TOKEN", "s3cret")
    path = tmp_path / "config.toml"
    path.write_text('roku_mode = "remote"\n', encoding="utf-8")
    config = load_config(path, env_file=tmp_path / ".env")
    assert config.roku_mode == "remote"
    assert config.api_token == "s3cret"
    assert "s3cret" not in repr(config)


def test_token_from_dotenv_without_config_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TVHUB_API_TOKEN", raising=False)
    (tmp_path / ".env").write_text("TVHUB_API_TOKEN=fromfile\n", encoding="utf-8")
    assert load_config(tmp_path / "nope.toml", env_file=tmp_path / ".env").api_token == "fromfile"


def test_bad_roku_mode_rejected(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text('roku_mode = "cloud"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="roku_mode"):
        load_config(path, env_file=tmp_path / ".env")
