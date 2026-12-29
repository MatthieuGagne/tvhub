from pathlib import Path

import pytest

from tvhub import db, identity, library, play_session
from tvhub.resolver import RULES

NOW = "2026-12-16T20:00:00+00:00"
LATER = "2026-12-16T21:00:00+00:00"


@pytest.fixture
def conn(tmp_path: Path):
    c = db.connect(tmp_path / "t.db")
    with c:
        library.sync_services(c, RULES, ["tubi"])
    yield c
    c.close()


def new_film(conn, n: int = 0) -> int:
    return identity.find_or_create(conn, title=f"Film {n}", year=1980 + n, letterboxd_slug=f"film-{n}")


def test_session_lifecycle(conn) -> None:
    with conn:
        fid = new_film(conn)
        sid = play_session.start(conn, fid, "tubi", "deep_link", NOW)
    current = play_session.current(conn)
    assert current["id"] == sid and current["title"] == "Film 0" and current["launch_check"] == "pending"
    with conn:
        play_session.record_launch_check(conn, sid, "ok")
        play_session.record_progress(conn, sid, 61, 6540)
        play_session.close(conn, sid, "unfinished", LATER)
    row = play_session.get(conn, sid)
    assert (row["status"], row["launch_check"], row["last_position_s"], row["duration_s"], row["ended_at"]) == (
        "unfinished", "ok", 61, 6540, LATER,
    )
    assert play_session.current(conn) is None
    assert play_session.get(conn, 999) is None


def test_rows_carry_year_channel_and_runtime(conn) -> None:
    with conn:
        fid = new_film(conn)
        conn.execute("UPDATE film SET runtime = 91 WHERE id = ?", (fid,))
        sid = play_session.start(conn, fid, "tubi", "open", NOW, channel_id="41468")
    row = play_session.get(conn, sid)
    assert (row["year"], row["channel_id"], row["runtime"]) == (1980, "41468", 91)


def test_start_retires_the_open_session(conn) -> None:
    with conn:
        first = play_session.start(conn, new_film(conn, 0), "tubi", "open", NOW)
        second = play_session.start(conn, new_film(conn, 1), "tubi", "open", LATER)
    assert play_session.get(conn, first)["status"] == "unfinished"
    assert play_session.get(conn, first)["ended_at"] == LATER
    assert play_session.current(conn)["id"] == second


def test_closing_the_newer_session_does_not_revive_the_older(conn) -> None:
    with conn:
        play_session.start(conn, new_film(conn, 0), "tubi", "open", NOW)
        second = play_session.start(conn, new_film(conn, 1), "tubi", "open", LATER)
        play_session.close(conn, second, "not_watched", LATER)
    assert play_session.current(conn) is None


def test_manual_start_needs_no_launch_check(conn) -> None:
    with conn:
        sid = play_session.start(conn, new_film(conn), None, "open", NOW, manual=True)
    row = play_session.get(conn, sid)
    assert (row["manual"], row["launch_check"], row["service_id"]) == (1, "ok", None)


def test_continue_watching_is_latest_unfinished_per_film(conn) -> None:
    with conn:
        fid = new_film(conn)
        s1 = play_session.start(conn, fid, "tubi", "open", NOW)
        play_session.close(conn, s1, "unfinished", NOW)
    assert [r["id"] for r in play_session.continue_watching(conn)] == [s1]
    with conn:
        s2 = play_session.start(conn, fid, "tubi", "open", LATER)
    # the latest session is open, not unfinished: the film leaves Continue watching
    assert play_session.continue_watching(conn) == []
    with conn:
        play_session.close(conn, s2, "unfinished", LATER)
    assert [r["id"] for r in play_session.continue_watching(conn)] == [s2]


def test_closing_unfinished_trims_continue_watching(conn) -> None:
    sessions = []
    with conn:
        for n in range(play_session.CONTINUE_WATCHING_LIMIT + 1):
            sid = play_session.start(conn, new_film(conn, n), "tubi", "open", NOW)
            play_session.close(conn, sid, "unfinished", NOW)
            sessions.append(sid)
        finished = play_session.start(conn, new_film(conn, 0), "tubi", "open", LATER)
        play_session.close(conn, finished, "finished", LATER)
    # equal timestamps, so most-recent-first is highest id
    assert [r["id"] for r in play_session.continue_watching(conn)] == sessions[:0:-1]
    assert play_session.get(conn, sessions[0]) is None  # deleted, not just hidden
    assert play_session.get(conn, finished)["status"] == "finished"


def test_start_trims_continue_watching(conn) -> None:
    with conn:
        oldest = play_session.start(conn, new_film(conn, 0), "tubi", "open", NOW)
        for n in range(1, play_session.CONTINUE_WATCHING_LIMIT + 1):
            play_session.start(conn, new_film(conn, n), "tubi", "open", NOW)  # retires the previous one
        play_session.start(conn, new_film(conn, 99), "tubi", "open", LATER)
    assert len(play_session.continue_watching(conn)) == play_session.CONTINUE_WATCHING_LIMIT
    assert play_session.get(conn, oldest) is None


def test_starting_a_continue_watching_film_keeps_the_other(conn) -> None:
    with conn:
        b, x, a = new_film(conn, 0), new_film(conn, 1), new_film(conn, 2)
        kept_x = play_session.start(conn, x, "tubi", "open", NOW)
        play_session.close(conn, kept_x, "unfinished", NOW)
        old_b = play_session.start(conn, b, "tubi", "open", NOW)  # more recent than X
        play_session.close(conn, old_b, "unfinished", NOW)
        playing_a = play_session.start(conn, a, "tubi", "open", NOW)
        play_session.start(conn, b, "tubi", "open", LATER)  # resumes B, leaves A unfinished
    assert [r["id"] for r in play_session.continue_watching(conn)] == [playing_a, kept_x]


def test_finish_for_watch(conn) -> None:
    with conn:
        fid, other = new_film(conn, 0), new_film(conn, 1)
        unfinished = play_session.start(conn, fid, "tubi", "open", NOW)
        play_session.close(conn, unfinished, "unfinished", NOW)
        other_unfinished = play_session.start(conn, other, "tubi", "open", NOW)
        play_session.close(conn, other_unfinished, "unfinished", NOW)
        target = play_session.start(conn, fid, "tubi", "open", NOW)
        play_session.finish_for_watch(conn, fid, LATER, entry_id=None, session_id=target)
    assert play_session.get(conn, target)["status"] == "finished"
    assert play_session.get(conn, unfinished)["status"] == "finished"
    assert play_session.get(conn, other_unfinished)["status"] == "unfinished"
