from pathlib import Path

import pytest

from fake_roku import FakeRoku
from hubs import build_hub
from stub_justwatch import StubJustWatch
from stub_tmdb import StubTmdb
from tvhub import library
from tvhub.letterboxd import Letterboxd
from tvhub.roku import Roku
from tvhub.tmdb import TmdbDetails


def no_lbd(args: list[str]) -> str:
    raise AssertionError(f"lbd called: {args}")


@pytest.fixture
def hub(tmp_path: Path):
    tmdb = StubTmdb()
    tmdb.movies[348] = TmdbDetails(348, "Alien", 1979, 117, "Ridley Scott", None)
    fake = FakeRoku()
    h = build_hub(
        tmp_path / "t.db", ["tubi"], letterboxd=Letterboxd(no_lbd), justwatch=StubJustWatch(),
        roku=lambda: Roku("x", transport=fake.transport), sleep=lambda s: None, tmdb=tmdb,
    )
    h.startup()
    return h, tmdb


def test_tmdb_ref_creates_film_with_details(hub) -> None:
    h, _ = hub
    film = h.film_detail("tmdb:348")["film"]
    assert (film["title"], film["year"], film["runtime"], film["director"], film["tmdb_id"]) == ("Alien", 1979, 117, "Ridley Scott", 348)
    assert film["letterboxd_slug"] is None


def test_same_tmdb_ref_reuses_film(hub) -> None:
    h, _ = hub
    assert h.resolve_ref("tmdb:348") == h.resolve_ref("tmdb:348")


def test_open_by_id(hub) -> None:
    h, _ = hub
    fid = h.resolve_ref("tmdb:348")
    assert h.film(fid)["film"]["id"] == fid


def test_tmdb_down_uses_hints(hub) -> None:
    h, tmdb = hub
    tmdb.fail = True
    film = h.film_detail("tmdb:999", title="Hinted", year=2001)["film"]
    assert (film["title"], film["year"], film["tmdb_id"]) == ("Hinted", 2001, 999)


def test_letterboxd_link_is_never_a_ref(hub) -> None:
    h, _ = hub
    with h.database.connect() as conn:
        library.find_or_create_film(conn, title="Heat", year=1995, letterboxd_slug="heat")
    with pytest.raises(ValueError, match="Search by title"):
        h.resolve_ref("https://letterboxd.com/film/heat/")


def test_stale_film_row_refreshes_from_the_details_call(hub) -> None:
    h, tmdb = hub
    with h.database.connect() as conn:
        fid = library.find_or_create_film(conn, title="Old", year=1900, tmdb_id=348)
    film = h.film(fid)["film"]
    assert (film["title"], film["year"], film["runtime"], film["director"]) == ("Alien", 1979, 117, "Ridley Scott")
    h.film(fid)
    assert tmdb.calls == ["details", "french_title", "details", "french_title"]


def test_find_or_create_keeps_ref_owned_by_other_row(hub, caplog) -> None:
    h, _ = hub
    with caplog.at_level("WARNING", logger="tvhub.library"):
        with h.database.connect() as conn:
            a = library.find_or_create_film(conn, title="A", year=2000, justwatch_id="tm1")
            b = library.find_or_create_film(conn, title="B", year=2001, tmdb_id=5)
            c = library.find_or_create_film(conn, title="B", year=2001, tmdb_id=5, justwatch_id="tm1")
            assert c == b
            assert library.get_film(conn, b)["justwatch_id"] is None
    assert f"keeping existing justwatch_id; 'tm1' is already on film {a}" in caplog.text


def test_find_or_create_never_duplicates(hub) -> None:
    h, _ = hub
    with h.database.connect() as conn:
        a = library.find_or_create_film(conn, title="X", year=2000, justwatch_id="tm1")
        b = library.find_or_create_film(conn, title="X", year=2000, tmdb_id=5, justwatch_id="tm1")
        c = library.find_or_create_film(conn, title="X", year=2000, tmdb_id=5)
        assert a == b == c
        assert library.get_film(conn, a)["tmdb_id"] == 5  # missing reference filled in

def test_justwatch_hint_reuses_film_without_tmdb_id(hub) -> None:
    h, _ = hub
    with h.database.connect() as conn:
        existing = library.find_or_create_film(conn, title="Alien", year=1979, justwatch_id="tm99")
    resolved = h.resolve_ref("tmdb:348", title="Alien", year=1979, justwatch_id="tm99")
    assert resolved == existing
    with h.database.connect() as conn:
        rows = conn.execute("SELECT id, tmdb_id FROM film").fetchall()
    assert [(r["id"], r["tmdb_id"]) for r in rows] == [(existing, 348)]
