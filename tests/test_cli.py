from pathlib import Path

import pytest

from fake_roku import FakeRoku
from hubs import build_hub
from stub_justwatch import StubJustWatch
from stub_tmdb import StubTmdb
from tvhub import library
from tvhub.cli.common import resolve_cli_ref
from tvhub.letterboxd import Letterboxd
from tvhub.models import SearchHit
from tvhub.roku import Roku
from tvhub.tmdb import TmdbDetails


def no_lbd(args: list[str]) -> str:
    raise AssertionError(f"lbd called: {args}")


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
        film_id = library.find_or_create_film(conn, title="Heat", year=1995)
    assert resolve_cli_ref(hub, str(film_id)) == film_id


def test_resolve_cli_ref_accepts_tmdb_ref(env) -> None:
    hub, _ = env
    film_id = resolve_cli_ref(hub, "tmdb:348")
    assert hub.film(film_id)["film"]["title"] == "Alien"


def test_resolve_cli_ref_falls_back_to_first_search_hit(env) -> None:
    hub, jw = env
    jw.search_results = [SearchHit("Alien", 1979, None, 348, "tm-1")]
    film_id = resolve_cli_ref(hub, "alien")
    assert hub.film(film_id)["film"]["title"] == "Alien"
    assert jw.search_calls == ["alien"]


def test_resolve_cli_ref_skips_search_hits_without_tmdb_id(env) -> None:
    hub, jw = env
    jw.search_results = [
        SearchHit("No TMDB", 2000, None, None, "tm-0"),
        SearchHit("Alien", 1979, None, 348, "tm-1"),
    ]
    film_id = resolve_cli_ref(hub, "alien")
    assert hub.film(film_id)["film"]["title"] == "Alien"


def test_resolve_cli_ref_falls_back_from_missing_film_id_to_title(env) -> None:
    hub, jw = env
    hub.tmdb.movies[530915] = TmdbDetails(530915, "1917", 2019, 119, "Sam Mendes", None)
    jw.search_results = [SearchHit("1917", 2019, None, 530915, "tm-2")]
    film_id = resolve_cli_ref(hub, "1917")
    assert hub.film(film_id)["film"]["title"] == "1917"
    assert jw.search_calls == ["1917"]


def test_resolve_cli_ref_exits_when_no_search_hits(env) -> None:
    hub, _ = env
    with pytest.raises(SystemExit, match="no film found"):
        resolve_cli_ref(hub, "nothing")

def test_resolve_cli_ref_passes_justwatch_hint(env) -> None:
    hub, jw = env
    with hub.database.connect() as conn:
        existing = library.find_or_create_film(conn, title="Alien", year=1979, justwatch_id="tm-1")
    jw.search_results = [SearchHit("Alien", 1979, None, 348, "tm-1")]
    assert resolve_cli_ref(hub, "alien") == existing
    with hub.database.connect() as conn:
        rows = conn.execute("SELECT id, tmdb_id FROM film").fetchall()
    assert [(r["id"], r["tmdb_id"]) for r in rows] == [(existing, 348)]
