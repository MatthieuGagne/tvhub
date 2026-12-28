from pathlib import Path

import pytest

from fake_roku import FakeRoku
from hubs import build_hub, no_lbd
from stub_justwatch import StubJustWatch
from tvhub import backfill, db, identity, library
from tvhub.letterboxd import Letterboxd
from tvhub.roku import Roku
from tvhub.resolver import RULES
from tvhub.tmdb import TmdbDetails, TmdbError, TmdbMovie
from stub_tmdb import StubTmdb

NOW = "2026-12-28T12:00:00+00:00"


@pytest.fixture
def conn(tmp_path: Path):
    c = db.connect(tmp_path / "t.db")
    with c:
        library.sync_services(c, RULES, ["tubi"])
    yield c
    c.close()


def test_attach_returns_conflict_when_other_row_owns_id(conn) -> None:
    with conn:
        a = identity.find_or_create(conn, title="A", year=2000, justwatch_id="tm1")
        b = identity.find_or_create(conn, title="B", year=2001, tmdb_id=5)
        conflicts = identity.attach(conn, b, justwatch_id="tm1")
    assert conflicts == [identity.Conflict("justwatch_id", "tm1", a)]
    assert library.get_film(conn, b)["justwatch_id"] is None


def test_attach_never_overwrites_different_value_on_same_row(conn) -> None:
    with conn:
        a = identity.find_or_create(conn, title="A", year=2000, justwatch_id="tm1")
        conflicts = identity.attach(conn, a, justwatch_id="tm2")
    assert conflicts == [identity.Conflict("justwatch_id", "tm2", None)]
    assert library.get_film(conn, a)["justwatch_id"] == "tm1"


def test_attach_same_value_is_not_a_conflict(conn) -> None:
    with conn:
        a = identity.find_or_create(conn, title="A", year=2000, letterboxd_slug="a")
        assert identity.attach(conn, a, letterboxd_slug="a") == []


def test_find_or_create_reuses_and_fills_missing_id(conn) -> None:
    with conn:
        a = identity.find_or_create(conn, title="X", year=2000, justwatch_id="tm1")
        b = identity.find_or_create(conn, title="X", year=2000, tmdb_id=5, justwatch_id="tm1")
        c = identity.find_or_create(conn, title="X", year=2000, tmdb_id=5)
    assert a == b == c
    assert library.get_film(conn, a)["tmdb_id"] == 5


def test_find_or_create_keeps_ref_owned_by_other_row(conn, caplog) -> None:
    with conn:
        a = identity.find_or_create(conn, title="A", year=2000, justwatch_id="tm1")
        b = identity.find_or_create(conn, title="B", year=2001, tmdb_id=5)
    with caplog.at_level("WARNING", logger="tvhub.identity"):
        with conn:
            c = identity.find_or_create(conn, title="B", year=2001, tmdb_id=5, justwatch_id="tm1")
    assert c == b
    assert library.get_film(conn, b)["justwatch_id"] is None
    assert f"keeping existing justwatch_id; 'tm1' is already on film {a}" in caplog.text


def test_resolve_tmdb_creates_and_reuses(conn) -> None:
    tmdb = StubTmdb()
    tmdb.movies[348] = TmdbDetails(348, "Alien", 1979, 117, "Ridley Scott", None)
    with conn:
        first = identity.resolve_tmdb(lambda: conn, tmdb, 348, now=NOW)
        second = identity.resolve_tmdb(lambda: conn, tmdb, 348, now=NOW)
    assert first == second
    film = library.get_film(conn, first)
    assert (film["title"], film["year"], film["fetched_at"]) == ("Alien", 1979, NOW)
    assert tmdb.calls == ["details"]


def test_resolve_tmdb_outage_uses_hints_and_requires_them(conn) -> None:
    tmdb = StubTmdb()
    tmdb.fail = True
    with conn:
        fid = identity.resolve_tmdb(lambda: conn, tmdb, 999, now=NOW, title="Hinted", year=2001)
        film = library.get_film(conn, fid)
        assert (film["title"], film["year"], film["tmdb_id"]) == ("Hinted", 2001, 999)
        with pytest.raises(TmdbError):
            identity.resolve_tmdb(lambda: conn, tmdb, 1000, now=NOW)


def _hub(tmp_path: Path, jw_id: str | None = "tm1"):
    tmdb = StubTmdb()
    tmdb.movies[348] = TmdbDetails(348, "Alien", 1979, 117, "Ridley Scott", None)
    fake = FakeRoku()
    h = build_hub(
        tmp_path / "t.db", ["tubi"], letterboxd=Letterboxd(no_lbd),
        justwatch=StubJustWatch(jw_id=jw_id),
        roku=lambda: Roku("x", transport=fake.transport), sleep=lambda s: None, tmdb=tmdb,
    )
    h.startup()
    return h, tmdb


def test_film_does_not_show_a_justwatch_id_owned_by_another_film(tmp_path: Path) -> None:
    h, _ = _hub(tmp_path, jw_id="tm1")
    with h.database.connect() as conn:
        owner = identity.find_or_create(conn, title="Owner", year=2000, justwatch_id="tm1")
        fid = identity.find_or_create(conn, title="Alien", year=1979, tmdb_id=348)
    film = h.film(fid)["film"]
    assert film["justwatch_id"] is None
    with h.database.connect() as conn:
        assert library.get_film(conn, fid)["justwatch_id"] is None
        assert library.get_film(conn, owner)["justwatch_id"] == "tm1"


def test_resolve_ref_creates_and_refetches_through_identity(tmp_path: Path) -> None:
    h, tmdb = _hub(tmp_path, jw_id=None)
    fid = h.resolve_ref("tmdb:348", title="Alien", year=1979, justwatch_id="tm99")
    with h.database.connect() as conn:
        film = library.get_film(conn, fid)
    assert (film["title"], film["tmdb_id"], film["justwatch_id"]) == ("Alien", 348, "tm99")
    assert tmdb.calls == ["details"]


def test_answer_seen_still_raises_during_tmdb_outage(tmp_path: Path) -> None:
    h, tmdb = _hub(tmp_path)
    tmdb.fail = True
    with pytest.raises(TmdbError):
        h.answer_seen(999, "not_seen")


def test_backfill_apply_records_attach_conflict_instead_of_raising(conn, monkeypatch) -> None:
    tmdb = StubTmdb()
    tmdb.search_results["Alien"] = [TmdbMovie(348, "Alien", 1979)]
    with conn:
        fid = identity.find_or_create(conn, title="Alien", year=1979)
        owner = identity.find_or_create(conn, title="Other Alien", year=1979)

    def take_id(_conn, _film_id, **_):
        with conn:
            conn.execute("UPDATE film SET tmdb_id = 348 WHERE id = ?", (owner,))
        return [identity.Conflict("tmdb_id", 348, owner)]

    monkeypatch.setattr(identity, "attach", take_id)
    result = backfill.backfill_tmdb(lambda: conn, tmdb, apply=True)
    assert result.matched == []
    assert [(match.film_id, other) for match, other in result.conflicts] == [(fid, owner)]
