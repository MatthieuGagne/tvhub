import json
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from stub_tmdb import StubTmdb
from tvhub import db, library, seen_session
from tvhub.cli import films, main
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


@pytest.fixture
def conn(tmp_path: Path):
    c = db.connect(tmp_path / "t.db")
    yield c
    c.close()


def answer_row(conn, film_id: int):
    return conn.execute("SELECT * FROM seen_session_answer WHERE film_id = ?", (film_id,)).fetchone()


def diary_rows(conn):
    return conn.execute("SELECT * FROM diary_entry ORDER BY id").fetchall()


def test_film_row_gets_details_from_tmdb(conn) -> None:
    out = seen_session.answer(conn, make_tmdb(), 101, "not_seen", now=NOW)
    film = library.get_film(conn, out["film_id"])
    assert (film["title"], film["year"], film["poster_url"]) == (
        "Casino", 1995, "https://img/casino.jpg"
    )
    assert film["tmdb_id"] == 101
    assert out == {"film_id": film["id"], "title": "Casino", "status": "not_seen", "diary_entry_id": None}


def test_seen_with_rating_review_and_liked_adds_diary_entry(conn) -> None:
    out = seen_session.answer(
        conn, make_tmdb(), 101, "seen", rating=4.5, review="Great", liked=True, now=NOW
    )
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
    answer = answer_row(conn, out["film_id"])
    assert (answer["status"], answer["answered_at"]) == ("seen", NOW_ISO)


def test_abandoned_without_rating_adds_dated_diary_entry_with_tag(conn) -> None:
    out = seen_session.answer(conn, make_tmdb(), 101, "abandoned", now=NOW)
    entries = diary_rows(conn)
    assert len(entries) == 1
    entry = entries[0]
    assert out["diary_entry_id"] == entry["id"]
    assert entry["watched_date"] == "2026-12-19"
    assert entry["rating"] is None
    assert entry["tags"] == "abandoned"
    assert entry["origin"] == "app"
    assert entry["lb_sync_state"] == "pending"
    assert answer_row(conn, out["film_id"])["status"] == "abandoned"


def test_seen_without_rating_is_rejected_and_writes_nothing(conn) -> None:
    with pytest.raises(ValueError):
        seen_session.answer(conn, make_tmdb(), 101, "seen", now=NOW)
    assert diary_rows(conn) == []
    assert conn.execute("SELECT COUNT(*) FROM film").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM seen_session_answer").fetchone()[0] == 0


def test_vague_marks_seen_film_source_session_without_diary_entry(conn) -> None:
    out = seen_session.answer(conn, make_tmdb(), 101, "vague", now=NOW)
    assert out["diary_entry_id"] is None
    assert diary_rows(conn) == []
    seen = library.list_seen_films(conn)
    assert [(r["film_id"], r["source"], r["added_at"]) for r in seen] == [
        (out["film_id"], "session", NOW_ISO)
    ]
    assert answer_row(conn, out["film_id"])["status"] == "vague"


def test_not_seen_writes_only_the_answer_row(conn) -> None:
    out = seen_session.answer(conn, make_tmdb(), 101, "not_seen", now=NOW)
    assert out["diary_entry_id"] is None
    assert diary_rows(conn) == []
    assert library.list_seen_films(conn) == []
    wl = library.local_playlist_id(conn, library.WATCHLIST)
    assert library.playlist_entries(conn, wl) == []
    assert [tuple(r) for r in conn.execute("SELECT film_id, status, answered_at FROM seen_session_answer")] == [
        (out["film_id"], "not_seen", NOW_ISO)
    ]


def test_want_adds_to_local_playlist_and_reuses_it(conn) -> None:
    tmdb = make_tmdb()
    first = seen_session.answer(conn, tmdb, 101, "want", now=NOW)
    second = seen_session.answer(conn, tmdb, 102, "want", now=NOW)
    assert first["film_id"] != second["film_id"]
    playlists = library.list_playlists(conn)
    assert [(p["name"], p["source"]) for p in playlists] == [(library.WATCHLIST, "local")]
    entries = library.playlist_entries(conn, playlists[0]["id"])
    assert [e["tmdb_id"] for e in entries] == [101, 102]
    assert answer_row(conn, first["film_id"])["status"] == "want"
    assert answer_row(conn, second["film_id"])["status"] == "want"


def test_seen_answer_removes_from_watchlist(conn) -> None:
    tmdb = make_tmdb()
    seen_session.answer(conn, tmdb, 101, "want", now=NOW)
    seen_session.answer(conn, tmdb, 101, "seen", rating=4.0, now=NOW)
    wl = library.local_playlist_id(conn, library.WATCHLIST)
    assert library.playlist_entries(conn, wl) == []


def test_unknown_status_is_rejected(conn) -> None:
    with pytest.raises(ValueError):
        seen_session.answer(conn, make_tmdb(), 101, "bogus", now=NOW)
    assert conn.execute("SELECT COUNT(*) FROM film").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM seen_session_answer").fetchone()[0] == 0


def test_record_session_answer_upserts(conn) -> None:
    with conn:
        film_id = library.find_or_create_film(conn, title="Casino", year=1995, tmdb_id=101)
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


def test_excluded_film_ids_skips_both_want_and_not_seen(conn) -> None:
    tmdb = make_tmdb()
    not_seen = seen_session.answer(conn, tmdb, 101, "not_seen", now=NOW)
    want = seen_session.answer(conn, tmdb, 102, "want", now=NOW)
    tmdb_ids, titles = library.excluded_film_ids(conn, include_recommendation_exclusions_after=NOW_ISO)
    assert want["film_id"] != not_seen["film_id"]
    assert 102 not in tmdb_ids and "goodfellas" not in titles
    assert 101 not in tmdb_ids and "casino" not in titles


def test_candidates_excludes_known_films_and_respects_limit(conn) -> None:
    tmdb = make_tmdb()
    for fid in (201, 202, 203, 204, 501, 502, 503, 504):
        movie(tmdb, fid, f"Film {fid}", 1980, "Dir", ("Horror",))
    # diary
    in_diary = seen_session.answer(conn, tmdb, 201, "seen", rating=4.0, now=NOW)
    # seen_film
    in_seen = seen_session.answer(conn, tmdb, 202, "vague", now=NOW)
    # any session answer
    answered = seen_session.answer(conn, tmdb, 203, "not_seen", now=NOW)
    # Watchlist entry (even without an answer row, e.g. a legacy entry)
    want = seen_session.answer(conn, tmdb, 204, "want", now=NOW)
    conn.execute("DELETE FROM seen_session_answer WHERE film_id = ?", (want["film_id"],))
    tmdb.discover_results = [
        TmdbMovie(fid, f"Film {fid}", 1980, 7.0, 5000) for fid in (201, 202, 203, 204, 501, 502, 503, 504)
    ]
    assert in_diary["film_id"] and in_seen["film_id"] and answered["film_id"]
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


def test_candidates_without_theme_uses_the_pool_from_five_star_seeds(conn) -> None:
    tmdb = make_tmdb()
    movie(tmdb, 101, "Casino", 1995, "Martin Scorsese", ("Drama", "Crime"))
    movie(tmdb, 500, "Pool Film", 2001, "Some Director", ("Drama",))
    seed = seen_session.answer(conn, tmdb, 101, "seen", rating=5.0, now=NOW)
    assert seed["film_id"]
    tmdb.recs[101] = [TmdbMovie(500, "Pool Film", 2001, 8.0, 6000)]
    tmdb.top = []
    out = seen_session.candidates(conn, tmdb)
    assert out == [{
        "tmdb_id": 500, "title": "Pool Film", "year": 2001,
        "director": "Some Director", "genres": ["Drama"],
    }]
    assert "recommendations" in tmdb.calls


def test_candidates_without_theme_raises_when_tmdb_is_down(conn) -> None:
    tmdb = make_tmdb()
    movie(tmdb, 101, "Casino", 1995, "Martin Scorsese", ("Drama", "Crime"))
    seen_session.answer(conn, tmdb, 101, "seen", rating=5.0, now=NOW)
    tmdb.fail = True
    with pytest.raises(TmdbError):
        seen_session.candidates(conn, tmdb)


def write_config(tmp_path: Path) -> str:
    path = tmp_path / "tvhub.toml"
    path.write_text(f'db_path = "{(tmp_path / "cli.db").as_posix()}"\n', encoding="utf-8")
    return str(path)


def run_cli(monkeypatch: pytest.MonkeyPatch, tmdb: StubTmdb, cfg: str, *argv: str) -> None:
    monkeypatch.setattr(films, "make_tmdb", lambda config: tmdb)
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
