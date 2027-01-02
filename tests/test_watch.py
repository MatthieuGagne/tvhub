from datetime import date
from pathlib import Path

import pytest

from tvhub import db, diary_entry, identity, library, play_session, syncstate, watch
from tvhub.errors import Conflict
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
        target = play_session.start(conn, fid, "tubi", "open", NOW)
        other_playing = play_session.start(conn, fid, "tubi", "open", NOW)
        other_unfinished = play_session.start(conn, fid, "tubi", "open", NOW)
        play_session.close(conn, other_unfinished, "unfinished", NOW)
        other_film_session = play_session.start(conn, other_film, "tubi", "open", NOW)
        entry_id = watch.record_watch(
            conn, fid, LogRequest(date(2026, 12, 19), rating=4.0), watch.FromSession(target), LATER
        )
    target_row = play_session.get(conn, target)
    assert (target_row["status"], target_row["ended_at"], target_row["diary_entry_id"]) == (
        "finished", LATER, entry_id,
    )
    assert play_session.get(conn, other_playing)["status"] == "finished"
    unfinished_row = play_session.get(conn, other_unfinished)
    assert (unfinished_row["status"], unfinished_row["diary_entry_id"]) == ("finished", None)
    assert play_session.get(conn, other_film_session)["status"] == "playing"
    assert diary_row(conn, entry_id)["film_id"] == fid
    assert seen_rows(conn) == [(fid, "diary", LATER)]


@pytest.mark.parametrize("origin", [watch.Manual(), watch.SeenAnswer()])
def test_manual_and_seen_answer_write_the_full_watch(conn, origin) -> None:
    with conn:
        fid = new_film(conn)
        watchlist(conn, fid)
        playing = play_session.start(conn, fid, "tubi", "open", NOW)
        unfinished = play_session.start(conn, fid, "tubi", "open", NOW)
        play_session.close(conn, unfinished, "unfinished", NOW)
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
    assert play_session.get(conn, playing)["status"] == "finished"
    assert play_session.get(conn, unfinished)["status"] == "finished"
    assert play_session.get(conn, playing)["diary_entry_id"] is None


def test_rewatch_overwrites_latest_entry_and_marks_it_dirty(conn) -> None:
    with conn:
        fid = new_film(conn)
        # Two entries for one film: the older duplicate a pre-#307 app could have created.
        old = diary_entry.insert(conn, fid, LogRequest(date(2019, 6, 3), rating=4.5), origin="app")
        latest = diary_entry.insert(conn, fid, LogRequest(date(2020, 1, 1), rating=4.0), origin="app")
        syncstate.posted(conn, latest, NOW, "abc")
        again = watch.record_watch(
            conn,
            fid,
            LogRequest(date(2026, 12, 20), rating=5.0, liked=True, rewatch=True, review="New"),
            watch.Manual(),
            LATER,
            entry_choice="rewatch",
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


def count_entries(conn, film_id: int) -> int:
    return conn.execute("SELECT COUNT(*) FROM diary_entry WHERE film_id = ?", (film_id,)).fetchone()[0]


def test_old_request_on_an_existing_entry_is_refused(conn) -> None:
    """An already-installed app's request (no entry_choice) never duplicates or overwrites, rewatch or not (#307)."""
    with conn:
        fid = new_film(conn)
        entry = watch.record_watch(
            conn, fid, LogRequest(date(2020, 1, 1), rating=4.5, review="Keep", liked=True, tags=("a",)),
            watch.Manual(), NOW,
        )
        for req in (LogRequest(date(2026, 12, 20), rating=1.0), LogRequest(date(2026, 12, 20), rating=1.0, rewatch=True)):
            with pytest.raises(Conflict):
                watch.record_watch(conn, fid, req, watch.Manual(), LATER)
    row = diary_row(conn, entry)
    assert (row["rating"], row["review_text"], row["liked"], row["tags"]) == (4.5, "Keep", 1, "a")
    assert count_entries(conn, fid) == 1


def test_edit_updates_latest_and_keeps_date_rewatch_and_untouched_fields(conn) -> None:
    with conn:
        fid = new_film(conn)
        entry = watch.record_watch(
            conn, fid, LogRequest(date(2020, 1, 1), rating=4.5, review="Keep", liked=True, rewatch=True, tags=("a",)),
            watch.Manual(), NOW,
        )
        base = diary_entry.from_row(diary_row(conn, entry))
        again = watch.record_watch(
            conn, fid, LogRequest(date(2026, 1, 1), rating=5.0, review="Keep", liked=True, tags=("a",)),
            watch.Manual(), LATER, entry_choice="edit", entry_id=entry, base=base,
        )
    assert again == entry
    row = diary_row(conn, entry)
    assert (row["watched_date"], row["rating"], row["review_text"], row["liked"], row["rewatch"], row["tags"]) == (
        "2020-01-01", 5.0, "Keep", 1, 1, "a",
    )
    assert count_entries(conn, fid) == 1


def test_rewatch_updates_latest_with_today_and_preserves_fields(conn) -> None:
    with conn:
        fid = new_film(conn)
        entry = watch.record_watch(
            conn, fid, LogRequest(date(2020, 1, 1), rating=4.5, review="Keep", liked=True, tags=("a",)),
            watch.Manual(), NOW,
        )
        base = diary_entry.from_row(diary_row(conn, entry))
        again = watch.record_watch(
            conn, fid, LogRequest(date(2026, 12, 20), rating=5.0, review="Keep", liked=True, tags=("a",)),
            watch.Manual(), LATER, entry_choice="rewatch", entry_id=entry, base=base,
        )
    assert again == entry
    row = diary_row(conn, entry)
    assert (row["watched_date"], row["rating"], row["review_text"], row["liked"], row["rewatch"], row["tags"]) == (
        "2026-12-20", 5.0, "Keep", 1, 1, "a",
    )
    assert count_entries(conn, fid) == 1


@pytest.mark.parametrize("choice", ["edit", "rewatch"])
def test_edit_or_rewatch_without_an_entry_is_refused(conn, choice) -> None:
    with conn:
        fid = new_film(conn)
        with pytest.raises(Conflict):
            watch.record_watch(conn, fid, LogRequest(date(2026, 12, 20)), watch.Manual(), NOW, entry_choice=choice)
    assert count_entries(conn, fid) == 0


def test_edit_refused_when_a_newer_entry_exists(conn) -> None:
    with conn:
        fid = new_film(conn)
        old = diary_entry.insert(conn, fid, LogRequest(date(2020, 1, 1)), origin="app")
        diary_entry.insert(conn, fid, LogRequest(date(2021, 1, 1)), origin="app")
        with pytest.raises(Conflict):
            watch.record_watch(
                conn, fid, LogRequest(date(2026, 12, 20), rating=5.0), watch.Manual(), LATER,
                entry_choice="edit", entry_id=old,
            )


def test_edit_refused_when_the_entry_changed_elsewhere(conn) -> None:
    with conn:
        fid = new_film(conn)
        entry = watch.record_watch(conn, fid, LogRequest(date(2020, 1, 1), rating=4.5), watch.Manual(), NOW)
        base = diary_entry.from_row(diary_row(conn, entry))
        diary_entry.update(conn, entry, LogRequest(date(2020, 1, 1), rating=2.0))
        with pytest.raises(Conflict):
            watch.record_watch(
                conn, fid, LogRequest(date(2020, 1, 1), rating=5.0), watch.Manual(), LATER,
                entry_choice="edit", entry_id=entry, base=base,
            )
    assert diary_row(conn, entry)["rating"] == 2.0


def test_edit_accepts_an_entry_whose_review_is_an_empty_string(conn) -> None:
    with conn:
        fid = new_film(conn)
        entry = diary_entry.insert(conn, fid, LogRequest(date(2020, 1, 1), review=""), origin="app")
        assert diary_row(conn, entry)["review_text"] == ""
        # The form loads review_text="" and sends base.review="" which the request body normalizes to None.
        base = LogRequest(date(2020, 1, 1), rating=None, review=None, liked=False, tags=())
        again = watch.record_watch(
            conn, fid, LogRequest(date(2020, 1, 1), rating=4.0, review=None), watch.Manual(), LATER,
            entry_choice="edit", entry_id=entry, base=base,
        )
    assert again == entry
    assert diary_row(conn, entry)["rating"] == 4.0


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
