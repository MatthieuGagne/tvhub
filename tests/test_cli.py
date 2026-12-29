import json
from pathlib import Path

import pytest

from fake_roku import FakeRoku
from hubs import build_hub, no_lbd
from stub_justwatch import StubJustWatch
from stub_tmdb import StubTmdb
from tvhub import identity, library, wiring
from tvhub.cli import main
from tvhub.cli.common import resolve_cli_ref
from tvhub.letterboxd import Letterboxd
from tvhub.models import SearchHit
from tvhub.roku import Roku
from tvhub.tmdb import TmdbDetails


@pytest.fixture
def env(tmp_path: Path):
    tmdb = StubTmdb()
    tmdb.movies[348] = TmdbDetails(348, "Alien", 1979, 117, "Ridley Scott", None)
    jw = StubJustWatch()
    hub = build_hub(
        tmp_path / "t.db",
        ["tubi"],
        letterboxd=Letterboxd(no_lbd),
        justwatch=jw,
        roku=lambda: Roku("x", transport=FakeRoku().transport),
        sleep=lambda _: None,
        tmdb=tmdb,
    )
    hub.startup()
    return hub, jw


def test_resolve_cli_ref_accepts_film_id(env) -> None:
    hub, _ = env
    with hub.database.connect() as conn:
        film_id = identity.find_or_create(conn, title="Heat", year=1995)
    assert resolve_cli_ref(hub, str(film_id)) == film_id


def test_resolve_cli_ref_accepts_tmdb_ref(env) -> None:
    hub, _ = env
    film_id = resolve_cli_ref(hub, "tmdb:348")
    assert hub.film(film_id).film.title == "Alien"


def test_resolve_cli_ref_falls_back_to_first_search_hit(env) -> None:
    hub, jw = env
    jw.search_results = [SearchHit("Alien", 1979, None, 348, "tm-1")]
    film_id = resolve_cli_ref(hub, "alien")
    assert hub.film(film_id).film.title == "Alien"
    assert jw.search_calls == ["alien"]


def test_resolve_cli_ref_skips_search_hits_without_tmdb_id(env) -> None:
    hub, jw = env
    jw.search_results = [
        SearchHit("No TMDB", 2000, None, None, "tm-0"),
        SearchHit("Alien", 1979, None, 348, "tm-1"),
    ]
    film_id = resolve_cli_ref(hub, "alien")
    assert hub.film(film_id).film.title == "Alien"


def test_resolve_cli_ref_falls_back_from_missing_film_id_to_title(env) -> None:
    hub, jw = env
    hub.tmdb.movies[530915] = TmdbDetails(530915, "1917", 2019, 119, "Sam Mendes", None)
    jw.search_results = [SearchHit("1917", 2019, None, 530915, "tm-2")]
    film_id = resolve_cli_ref(hub, "1917")
    assert hub.film(film_id).film.title == "1917"
    assert jw.search_calls == ["1917"]


def test_resolve_cli_ref_exits_when_no_search_hits(env) -> None:
    hub, _ = env
    with pytest.raises(SystemExit, match="no film found"):
        resolve_cli_ref(hub, "nothing")

def test_resolve_cli_ref_passes_justwatch_hint(env) -> None:
    hub, jw = env
    with hub.database.connect() as conn:
        existing = identity.find_or_create(conn, title="Alien", year=1979, justwatch_id="tm-1")
    jw.search_results = [SearchHit("Alien", 1979, None, 348, "tm-1")]
    assert resolve_cli_ref(hub, "alien") == existing
    with hub.database.connect() as conn:
        rows = conn.execute("SELECT id, tmdb_id FROM film").fetchall()
    assert [(r["id"], r["tmdb_id"]) for r in rows] == [(existing, 348)]


def _cli_play_fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str):
    fake = FakeRoku()
    hub = build_hub(
        tmp_path / "t.db", ["tubi"], letterboxd=Letterboxd(no_lbd), justwatch=StubJustWatch(),
        roku=lambda: Roku("x", transport=fake.transport), sleep=lambda s: None, roku_mode=mode,
    )
    hub.startup()
    with hub.database.connect() as conn:
        identity.find_or_create(
            conn, title="Night of the Living Dead", year=1968, tmdb_id=10331,
            letterboxd_slug="night-of-the-living-dead",
        )
    hub.film_detail("tmdb:10331")
    monkeypatch.setattr(wiring, "hub", lambda config, sandbox: hub)
    config = tmp_path / "config.toml"
    config.write_text(f'db_path = "{(tmp_path / "t.db").as_posix()}"\n', encoding="utf-8")
    return hub, fake, config


def test_play_cli_direct_launches_and_verifies(tmp_path: Path, monkeypatch, capsys) -> None:
    hub, fake, config = _cli_play_fixture(tmp_path, monkeypatch, "direct")
    fake.state = "play"
    fake.calls.clear()
    main(["--config", str(config), "--sandbox", "play", "tmdb:10331"])
    assert "playing ✓" in capsys.readouterr().out
    assert ("POST", "/launch/41468?contentId=675222&mediaType=movie") in fake.calls
    assert hub.current_sessions().open.launch_check == "ok"


def test_play_cli_remote_does_not_touch_the_tv_or_record_a_check(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    hub, fake, config = _cli_play_fixture(tmp_path, monkeypatch, "remote")
    fake.calls.clear()
    main(["--config", str(config), "--sandbox", "play", "tmdb:10331"])
    out = capsys.readouterr().out
    assert "remote" in out and "phone" in out
    assert fake.calls == []
    assert hub.current_sessions().open.launch_check == "pending"


def test_openapi_command_writes_typed_schema(tmp_path: Path) -> None:
    out = tmp_path / "openapi.json"
    main(["--config", str(tmp_path / "none.toml"), "openapi", "--out", str(out)])
    schemas = json.loads(out.read_text(encoding="utf-8"))["components"]["schemas"]
    assert schemas["DiaryEntry"]["properties"]["liked"]["type"] == "boolean"
