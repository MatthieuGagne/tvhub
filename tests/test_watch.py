from datetime import date
from pathlib import Path

import pytest

from tvhub import db, identity, library, watch
from tvhub.models import LogRequest
from tvhub.resolver import RULES

NOW = "2026-12-19T20:30:00+00:00"
LATER = "2026-12-19T21:00:00+00:00"


@pytest.fixture
def conn(tmp_path: Path):
    c = db.connect(tmp_path / "t.db")
    with c:
        library.sync_services(c, RULES, ["tubi"])
    yield c
    c.close()


def new_film(conn, title: str = "Casino", slug: str = "casino") -> int:
    return identity.find_or_create(conn, title=title, year=1995, letterboxd_slug=slug)


def diary_row(conn, entry_id: int):
    return conn.execute("SELECT * FROM diary_entry WHERE id = ?", (entry_id,)).fetchone()


def seen_rows(conn) -> list[tuple]:
    return [tuple(r) for r in conn.execute("SELECT film_id, source, added_at FROM seen_film ORDER BY film_id")]


def watchlist(conn, film_id: int) -> int:
    pid = library.local_playlist_id(conn, "Watchlist")
    library.add_playlist_entry(conn, pid, film_id, NOW)
    return pid


def test_from_session_finishes_target_and_other_sessions_of_the_film(conn) -> None:
    with conn:
        fid = new_film(conn)
        other_film = new_film(conn, "Other", "other")
        target = library.create_session(conn, fid, "tubi", "open", NOW)
        other_playing = library.create_session(conn, fid, "tubi", "open", NOW)
        other_unfinished = library.create_session(conn, fid, "tubi", "open", NOW)
        library.close_session(conn, other_unfinished, "unfinished", NOW)
        other_film_session = library.create_session(conn, other_film, "tubi", "open", NOW)
        entry_id = watch.record_watch(
            conn, fid, LogRequest(date(2026, 12, 19), rating=4.0), watch.FromSession(target), LATER
        )
    target_row = library.get_session(conn, target)
    assert (target_row["status"], target_row["ended_at"], target_row["diary_entry_id"]) == (
        "finished", LATER, entry_id,
    )
    assert library.get_session(conn, other_playing)["status"] == "finished"
    unfinished_row = library.get_session(conn, other_unfinished)
    assert (unfinished_row["status"], unfinished_row["diary_entry_id"]) == ("finished", None)
    assert library.get_session(conn, other_film_session)["status"] == "playing"
    assert diary_row(conn, entry_id)["film_id"] == fid
    assert seen_rows(conn) == [(fid, "diary", LATER)]


@pytest.mark.parametrize("origin", [watch.Manual(), watch.SeenAnswer()])
def test_manual_and_seen_answer_write_the_full_watch(conn, origin) -> None:
    with conn:
        fid = new_film(conn)
        watchlist(conn, fid)
        playing = library.create_session(conn, fid, "tubi", "open", NOW)
        unfinished = library.create_session(conn, fid, "tubi", "open", NOW)
        library.close_session(conn, unfinished, "unfinished", NOW)
        entry_id = watch.record_watch(
            conn, fid, LogRequest(date(2026, 12, 19), rating=4.5, review="Great", liked=True), origin, LATER
        )
    row = diary_row(conn, entry_id)
    assert (row["film_id"], row["watched_date"], row["rating"], row["liked"], row["review_text"]) == (
        fid, "2026-12-19", 4.5, 1, "Great",
    )
    assert (row["tags"], row["origin"], row["lb_sync_state"]) == (None, "app", "pending")
    assert seen_rows(conn) == [(fid, "diary", LATER)]
    assert library.film_playlist_names(conn, fid) == []
    assert library.get_session(conn, playing)["status"] == "finished"
    assert library.get_session(conn, unfinished)["status"] == "finished"
    assert library.get_session(conn, playing)["diary_entry_id"] is None


def test_rewatch_overwrites_latest_entry_and_marks_it_dirty(conn) -> None:
    with conn:
        fid = new_film(conn)
        old = watch.record_watch(conn, fid, LogRequest(date(2019, 6, 3), rating=4.5), watch.Manual(), NOW)
        latest = watch.record_watch(conn, fid, LogRequest(date(2020, 1, 1), rating=4.0), watch.Manual(), NOW)
        library.mark_synced(conn, latest, NOW, lb_entry_id="abc")
        again = watch.record_watch(
            conn,
            fid,
            LogRequest(date(2026, 12, 20), rating=5.0, liked=True, rewatch=True, review="New"),
            watch.Manual(),
            LATER,
        )
    assert again == latest
    rows = {r["id"]: r for r in conn.execute("SELECT * FROM diary_entry WHERE film_id = ?", (fid,))}
    assert set(rows) == {old, latest}
    row = rows[latest]
    assert (row["watched_date"], row["rating"], row["liked"], row["rewatch"], row["review_text"]) == (
        "2026-12-20", 5.0, 1, 1, "New",
    )
    assert (row["lb_sync_state"], row["lb_entry_id"]) == ("dirty", "abc")
    assert rows[old]["rating"] == 4.5


def test_rewatch_without_a_prior_entry_inserts(conn) -> None:
    with conn:
        fid = new_film(conn)
        entry_id = watch.record_watch(conn, fid, LogRequest(date(2026, 12, 1), rewatch=True), watch.Manual(), NOW)
    row = diary_row(conn, entry_id)
    assert (row["lb_sync_state"], row["rewatch"]) == ("pending", 1)


def test_abandoned_keeps_playlists_and_still_marks_seen(conn) -> None:
    with conn:
        fid = new_film(conn)
        watchlist(conn, fid)
        entry_id = watch.record_watch(
            conn, fid, LogRequest(date(2026, 12, 19), tags=("abandoned",)), watch.SeenAnswer(), LATER
        )
    assert diary_row(conn, entry_id)["tags"] == "abandoned"
    assert seen_rows(conn) == [(fid, "diary", LATER)]
    assert library.film_playlist_names(conn, fid) == ["Watchlist"]
