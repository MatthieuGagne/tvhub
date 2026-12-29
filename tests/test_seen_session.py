import json
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from hubs import build_hub
from stub_tmdb import StubTmdb
from tvhub import db, identity, library, play_session, seen_session, wiring
from tvhub.cli import main
from tvhub.resolver import RULES
from tvhub.tmdb import TmdbDetails, TmdbError, TmdbMovie

NOW = datetime(2026, 12, 19, 20, 30, tzinfo=timezone.utc)
NOW_ISO = "2026-12-19T20:30:00+00:00"


def make_tmdb() -> StubTmdb:
    tmdb = StubTmdb()
    tmdb.movies[101] = TmdbDetails(
        101, "Casino", 1995, 178, "Martin Scorsese", None, poster_url="https://img/casino.jpg"
    )
    tmdb.movies[102] = TmdbDetails(102, "Goodfellas", 1990, 146, "Martin Scorsese", None)
    return tmdb


def make_hub(tmp_path: Path, tmdb: StubTmdb | None = None):
    return build_hub(tmp_path / "t.db", tmdb=tmdb if tmdb is not None else make_tmdb(), now=lambda: NOW_ISO)


@pytest.fixture
def conn(tmp_path: Path):
    c = db.connect(tmp_path / "t.db")
    yield c
    c.close()


def answer_row(conn, film_id: int):
    return conn.execute("SELECT * FROM seen_session_answer WHERE film_id = ?", (film_id,)).fetchone()


def diary_rows(conn):
    return conn.execute("SELECT * FROM diary_entry ORDER BY id").fetchall()


def seen_rows(conn) -> list[tuple]:
    return [tuple(r) for r in conn.execute("SELECT film_id, source, added_at FROM seen_film ORDER BY film_id")]


def test_film_row_gets_details_from_tmdb(tmp_path: Path) -> None:
    hub = make_hub(tmp_path)
    out = hub.answer_seen(101, "not_seen")
    with hub.database.connect() as conn:
        film = library.get_film(conn, out["film_id"])
        assert (film["title"], film["year"], film["poster_url"]) == (
            "Casino", 1995, "https://img/casino.jpg"
        )
        assert film["tmdb_id"] == 101
        assert out == {"film_id": film["id"], "title": "Casino", "status": "not_seen", "diary_entry_id": None}


def test_seen_with_rating_review_and_liked_adds_diary_entry(tmp_path: Path) -> None:
    hub = make_hub(tmp_path)
    out = hub.answer_seen(101, "seen", rating=4.5, review="Great", liked=True)
    with hub.database.connect() as conn:
        entries = diary_rows(conn)
        assert len(entries) == 1
        entry = entries[0]
        assert out["diary_entry_id"] == entry["id"]
        assert entry["film_id"] == out["film_id"]
        assert entry["watched_date"] == "2026-12-19"
        assert entry["rating"] == 4.5
        assert entry["review_text"] == "Great"
        assert entry["liked"] == 1
        assert entry["tags"] is None
        assert entry["origin"] == "app"
        assert entry["lb_sync_state"] == "pending"
        assert seen_rows(conn) == [(out["film_id"], "diary", NOW_ISO)]
        answer = answer_row(conn, out["film_id"])
        assert (answer["status"], answer["answered_at"]) == ("seen", NOW_ISO)


def test_seen_answer_finishes_the_films_sessions(tmp_path: Path) -> None:
    hub = make_hub(tmp_path)
    with hub.database.connect() as conn:
        library.sync_services(conn, RULES, ["tubi"])
        film_id = identity.find_or_create(conn, title="Casino", year=1995, tmdb_id=101)
        playing = play_session.start(conn, film_id, "tubi", "open", NOW_ISO)
        unfinished = play_session.start(conn, film_id, "tubi", "open", NOW_ISO)
        play_session.close(conn, unfinished, "unfinished", NOW_ISO)
    hub.answer_seen(101, "seen", rating=4.0)
    with hub.database.connect() as conn:
        assert play_session.get(conn, playing)["status"] == "finished"
        assert play_session.get(conn, unfinished)["status"] == "finished"


def test_abandoned_without_rating_adds_dated_diary_entry_with_tag(tmp_path: Path) -> None:
    hub = make_hub(tmp_path)
    out = hub.answer_seen(101, "abandoned")
    with hub.database.connect() as conn:
        entries = diary_rows(conn)
        assert len(entries) == 1
        entry = entries[0]
        assert out["diary_entry_id"] == entry["id"]
        assert entry["watched_date"] == "2026-12-19"
        assert entry["rating"] is None
        assert entry["tags"] == "abandoned"
        assert entry["origin"] == "app"
        assert entry["lb_sync_state"] == "pending"
        assert seen_rows(conn) == [(out["film_id"], "diary", NOW_ISO)]
        assert answer_row(conn, out["film_id"])["status"] == "abandoned"


def test_seen_watched_date_uses_local_date_of_hub_clock(tmp_path: Path) -> None:
    now = "2026-12-19T02:00:00+00:00"
    expected = datetime.fromisoformat(now).astimezone().date().isoformat()
    hub = build_hub(tmp_path / "t.db", tmdb=make_tmdb(), now=lambda: now)
    hub.answer_seen(101, "seen", rating=4.0)
    with hub.database.connect() as conn:
        entry = diary_rows(conn)[0]
    assert entry["watched_date"] == expected


def test_seen_without_rating_is_rejected_and_writes_nothing(tmp_path: Path) -> None:
    hub = make_hub(tmp_path)
    with pytest.raises(ValueError):
        hub.answer_seen(101, "seen")
    with hub.database.connect() as conn:
        assert diary_rows(conn) == []
        assert conn.execute("SELECT COUNT(*) FROM film").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM seen_session_answer").fetchone()[0] == 0


def test_vague_marks_seen_film_source_session_without_diary_entry(tmp_path: Path) -> None:
    hub = make_hub(tmp_path)
    out = hub.answer_seen(101, "vague")
    with hub.database.connect() as conn:
        assert out["diary_entry_id"] is None
        assert diary_rows(conn) == []
        assert seen_rows(conn) == [(out["film_id"], "session", NOW_ISO)]
        assert answer_row(conn, out["film_id"])["status"] == "vague"


def test_not_seen_writes_only_the_answer_row(tmp_path: Path) -> None:
    hub = make_hub(tmp_path)
    out = hub.answer_seen(101, "not_seen")
    with hub.database.connect() as conn:
        assert out["diary_entry_id"] is None
        assert diary_rows(conn) == []
        assert seen_rows(conn) == []
        wl = library.local_playlist_id(conn, library.WATCHLIST)
        assert library.playlist_entries(conn, wl) == []
        assert [tuple(r) for r in conn.execute("SELECT film_id, status, answered_at FROM seen_session_answer")] == [
            (out["film_id"], "not_seen", NOW_ISO)
        ]


def test_want_adds_to_local_playlist_and_reuses_it(tmp_path: Path) -> None:
    hub = make_hub(tmp_path)
    first = hub.answer_seen(101, "want")
    second = hub.answer_seen(102, "want")
    assert first["film_id"] != second["film_id"]
    with hub.database.connect() as conn:
        playlists = library.list_playlists(conn)
        assert [(p["name"], p["source"]) for p in playlists] == [(library.WATCHLIST, "local")]
        entries = library.playlist_entries(conn, playlists[0]["id"])
        assert [e["tmdb_id"] for e in entries] == [101, 102]
        assert answer_row(conn, first["film_id"])["status"] == "want"
        assert answer_row(conn, second["film_id"])["status"] == "want"


def test_seen_answer_removes_from_watchlist(tmp_path: Path) -> None:
    hub = make_hub(tmp_path)
    hub.answer_seen(101, "want")
    hub.answer_seen(101, "seen", rating=4.0)
    with hub.database.connect() as conn:
        wl = library.local_playlist_id(conn, library.WATCHLIST)
        assert library.playlist_entries(conn, wl) == []


def test_unknown_status_is_rejected(tmp_path: Path) -> None:
    hub = make_hub(tmp_path)
    with pytest.raises(ValueError):
        hub.answer_seen(101, "bogus")
    with hub.database.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM film").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM seen_session_answer").fetchone()[0] == 0


def test_record_session_answer_upserts(conn) -> None:
    with conn:
        film_id = identity.find_or_create(conn, title="Casino", year=1995, tmdb_id=101)
        library.record_session_answer(conn, film_id, "not_seen", NOW_ISO)
        library.record_session_answer(conn, film_id, "want", "2026-12-20T00:00:00+00:00")
    row = answer_row(conn, film_id)
    assert (row["status"], row["answered_at"]) == ("want", "2026-12-20T00:00:00+00:00")


def test_local_playlist_id_finds_or_creates(conn) -> None:
    with conn:
        pid = library.local_playlist_id(conn, "Mine")
        assert library.local_playlist_id(conn, "Mine") == pid
        other = library.local_playlist_id(conn, "Other")
    assert other != pid
    assert library.get_playlist(conn, pid)["source"] == "local"


def movie(tmdb: StubTmdb, tmdb_id: int, title: str, year: int, director: str, genres: tuple[str, ...]) -> None:
    tmdb.movies[tmdb_id] = TmdbDetails(tmdb_id, title, year, 100, director, None, genres=genres)


def test_excluded_film_ids_skips_both_want_and_not_seen(tmp_path: Path) -> None:
    hub = make_hub(tmp_path)
    not_seen = hub.answer_seen(101, "not_seen")
    want = hub.answer_seen(102, "want")
    with hub.database.connect() as conn:
        tmdb_ids, titles = library.excluded_film_ids(conn, include_recommendation_exclusions_after=NOW_ISO)
    assert want["film_id"] != not_seen["film_id"]
    assert 102 not in tmdb_ids and "goodfellas" not in titles
    assert 101 not in tmdb_ids and "casino" not in titles


def test_candidates_excludes_known_films_and_respects_limit(tmp_path: Path) -> None:
    tmdb = make_tmdb()
    for fid in (201, 202, 203, 204, 501, 502, 503, 504):
        movie(tmdb, fid, f"Film {fid}", 1980, "Dir", ("Horror",))
    hub = make_hub(tmp_path, tmdb)
    # diary
    in_diary = hub.answer_seen(201, "seen", rating=4.0)
    # seen_film
    in_seen = hub.answer_seen(202, "vague")
    # any session answer
    answered = hub.answer_seen(203, "not_seen")
    # Watchlist entry (even without an answer row, e.g. a legacy entry)
    want = hub.answer_seen(204, "want")
    with hub.database.connect() as conn:
        conn.execute("DELETE FROM seen_session_answer WHERE film_id = ?", (want["film_id"],))
    tmdb.discover_results = [
        TmdbMovie(fid, f"Film {fid}", 1980, 7.0, 5000) for fid in (201, 202, 203, 204, 501, 502, 503, 504)
    ]
    assert in_diary["film_id"] and in_seen["film_id"] and answered["film_id"]
    with hub.database.connect() as conn:
        out = seen_session.candidates(conn, tmdb, genre="horror", decade=1980, limit=2)
    assert [c["tmdb_id"] for c in out] == [501, 502]


def test_candidates_discover_passes_genre_decade_and_fills_details(conn) -> None:
    tmdb = make_tmdb()
    movie(tmdb, 301, "The Shining", 1980, "Stanley Kubrick", ("Horror", "Thriller"))
    tmdb.discover_results = [TmdbMovie(301, "The Shining", 1980, 8.4, 20000)]
    out = seen_session.candidates(conn, tmdb, genre="horror", decade=1980)
    assert out == [{
        "tmdb_id": 301, "title": "The Shining", "year": 1980,
        "director": "Stanley Kubrick", "genres": ["Horror", "Thriller"],
    }]
    call = tmdb.discover_calls[-1]
    assert call["genre_id"] == 27
    assert call["year_from"] == 1980
    assert call["year_to"] == 1989


def test_candidates_person_resolves_id_then_discovers(conn) -> None:
    tmdb = make_tmdb()
    tmdb.people["David Lynch"] = 5602
    movie(tmdb, 302, "Blue Velvet", 1986, "David Lynch", ("Crime", "Mystery"))
    tmdb.discover_results = [TmdbMovie(302, "Blue Velvet", 1986, 7.6, 5000)]
    out = seen_session.candidates(conn, tmdb, person="David Lynch")
    assert [c["tmdb_id"] for c in out] == [302]
    assert "search_person" in tmdb.calls
    call = tmdb.discover_calls[-1]
    assert call["person_id"] == 5602


def test_candidates_unknown_genre_lists_valid_names(conn) -> None:
    with pytest.raises(ValueError) as exc:
        seen_session.candidates(conn, make_tmdb(), genre="bogus")
    assert "horror" in str(exc.value)
    assert "western" in str(exc.value)


def test_candidates_without_theme_uses_the_pool_from_five_star_seeds(tmp_path: Path) -> None:
    tmdb = make_tmdb()
    movie(tmdb, 101, "Casino", 1995, "Martin Scorsese", ("Drama", "Crime"))
    movie(tmdb, 500, "Pool Film", 2001, "Some Director", ("Drama",))
    hub = make_hub(tmp_path, tmdb)
    seed = hub.answer_seen(101, "seen", rating=5.0)
    assert seed["film_id"]
    tmdb.recs[101] = [TmdbMovie(500, "Pool Film", 2001, 8.0, 6000)]
    tmdb.top = []
    with hub.database.connect() as conn:
        out = seen_session.candidates(conn, tmdb)
    assert out == [{
        "tmdb_id": 500, "title": "Pool Film", "year": 2001,
        "director": "Some Director", "genres": ["Drama"],
    }]
    assert "recommendations" in tmdb.calls


def test_candidates_without_theme_raises_when_tmdb_is_down(tmp_path: Path) -> None:
    tmdb = make_tmdb()
    movie(tmdb, 101, "Casino", 1995, "Martin Scorsese", ("Drama", "Crime"))
    hub = make_hub(tmp_path, tmdb)
    hub.answer_seen(101, "seen", rating=5.0)
    tmdb.fail = True
    with pytest.raises(TmdbError):
        with hub.database.connect() as conn:
            seen_session.candidates(conn, tmdb)


def write_config(tmp_path: Path) -> str:
    path = tmp_path / "tvhub.toml"
    path.write_text(f'db_path = "{(tmp_path / "cli.db").as_posix()}"\n', encoding="utf-8")
    return str(path)


def run_cli(monkeypatch: pytest.MonkeyPatch, tmdb: StubTmdb, cfg: str, *argv: str) -> None:
    monkeypatch.setattr(wiring, "tmdb", lambda config: tmdb)
    main(["--config", cfg, *argv])


def test_cli_answer_want_prints_json_naming_the_playlist(tmp_path: Path, monkeypatch, capsys) -> None:
    run_cli(monkeypatch, make_tmdb(), write_config(tmp_path), "films", "answer", "101", "want")
    out = json.loads(capsys.readouterr().out)
    assert out["title"] == "Casino"
    assert out["status"] == "want"
    assert out["playlist"] == "Watchlist"
    conn = db.connect(tmp_path / "cli.db")
    try:
        playlists = library.list_playlists(conn)
    finally:
        conn.close()
    assert [(p["name"], p["source"]) for p in playlists] == [(library.WATCHLIST, "local")]


def test_cli_answer_seen_uses_local_today_and_flags(tmp_path: Path, monkeypatch, capsys) -> None:
    before = date.today()
    run_cli(
        monkeypatch, make_tmdb(), write_config(tmp_path),
        "films", "answer", "101", "seen", "--rating", "4.5", "--review", "Great", "--liked",
    )
    after = date.today()
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "seen"
    assert out["diary_entry_id"] is not None
    conn = db.connect(tmp_path / "cli.db")
    try:
        entry = conn.execute("SELECT * FROM diary_entry").fetchone()
        film = library.get_film(conn, out["film_id"])
        answer = conn.execute("SELECT * FROM seen_session_answer").fetchone()
    finally:
        conn.close()
    assert before.isoformat() <= entry["watched_date"] <= after.isoformat()
    assert (entry["rating"], entry["review_text"], entry["liked"]) == (4.5, "Great", 1)
    assert datetime.fromisoformat(film["fetched_at"]).tzinfo is not None
    assert datetime.fromisoformat(answer["answered_at"]).tzinfo is not None


def test_cli_seen_candidates_prints_json_array_respecting_limit(tmp_path: Path, monkeypatch, capsys) -> None:
    tmdb = make_tmdb()
    ids = (201, 202, 203)
    for fid in ids:
        movie(tmdb, fid, f"Film {fid}", 1980, "Dir", ("Horror",))
    tmdb.discover_results = [TmdbMovie(fid, f"Film {fid}", 1980, 7.0, 5000) for fid in ids]
    run_cli(
        monkeypatch, tmdb, write_config(tmp_path),
        "films", "seen-candidates", "--genre", "horror", "--decade", "1980", "--limit", "2",
    )
    out = json.loads(capsys.readouterr().out)
    assert isinstance(out, list)
    assert [c["tmdb_id"] for c in out] == [201, 202]


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (("answer", "101", "bogus"), "unknown answer"),
        (("answer", "101", "seen"), "requires a rating"),
        (("answer", "101", "seen", "--rating", "3.3"), "rating"),
        (("answer", "101", "seen", "--rating", "5.5"), "rating"),
        (("answer", "101", "seen", "--rating", "0"), "rating"),
        (("seen-candidates", "--genre", "bogus"), "unknown genre"),
        (("seen-candidates", "--person", "Nobody"), "no person found on TMDB"),
    ],
)
def test_cli_errors_print_error_and_exit_1(tmp_path, monkeypatch, capsys, argv, message) -> None:
    with pytest.raises(SystemExit) as exc:
        run_cli(monkeypatch, make_tmdb(), write_config(tmp_path), "films", *argv)
    assert exc.value.code == 1
    err = capsys.readouterr().err
    assert err.startswith("error: ")
    assert message in err


def test_cli_seen_candidates_tmdb_outage_prints_error_and_exit_1(tmp_path, monkeypatch, capsys) -> None:
    tmdb = make_tmdb()
    movie(tmdb, 101, "Casino", 1995, "Martin Scorsese", ("Drama",))
    tmdb.fail = True
    with pytest.raises(SystemExit) as exc:
        run_cli(
            monkeypatch, tmdb, write_config(tmp_path),
            "films", "seen-candidates", "--genre", "horror",
        )
    assert exc.value.code == 1
    err = capsys.readouterr().err
    assert err.startswith("error: ") and "stub failure" in err


@pytest.mark.parametrize("status", ["vague", "not_seen"])
def test_changing_a_want_answer_takes_the_film_off_the_watchlist(tmp_path: Path, status: str) -> None:
    hub = make_hub(tmp_path)
    hub.answer_seen(101, "want")
    hub.answer_seen(101, status)
    with hub.database.connect() as conn:
        wl = library.local_playlist_id(conn, library.WATCHLIST)
        assert library.playlist_entries(conn, wl) == []


def test_answer_keeps_a_watchlist_entry_the_session_did_not_add(tmp_path: Path) -> None:
    hub = make_hub(tmp_path)
    hub.answer_seen(101, "not_seen")
    with hub.database.connect() as conn:
        film_id = library.get_film_by_tmdb(conn, 101)["id"]
        wl = library.local_playlist_id(conn, library.WATCHLIST)
        library.add_playlist_entry(conn, wl, film_id, NOW_ISO)
    hub.answer_seen(101, "vague")
    with hub.database.connect() as conn:
        assert [e["tmdb_id"] for e in library.playlist_entries(conn, wl)] == [101]


@pytest.mark.parametrize("rating", [0.0, 5.5, 3.3])
def test_answer_rejects_a_rating_off_the_half_star_scale(tmp_path: Path, rating: float) -> None:
    hub = make_hub(tmp_path)
    with pytest.raises(ValueError, match="steps of 0.5"):
        hub.answer_seen(101, "seen", rating=rating)
    with hub.database.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM seen_session_answer").fetchone()[0] == 0


def test_candidates_round_a_decade_down(conn) -> None:
    tmdb = make_tmdb()
    tmdb.discover_results = []
    seen_session.candidates(conn, tmdb, decade=1985)
    call = tmdb.discover_calls[-1]
    assert (call["year_from"], call["year_to"]) == (1980, 1989)


def test_candidates_without_theme_names_a_failed_tmdb_request(conn, monkeypatch) -> None:
    monkeypatch.setattr(seen_session, "build_pool", lambda *a: None)
    with pytest.raises(TmdbError, match="request failed") as e:
        seen_session.candidates(conn, make_tmdb())
    assert "unavailable" not in str(e.value).lower()
