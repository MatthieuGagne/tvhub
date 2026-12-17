from datetime import date
from pathlib import Path

import pytest

from tvhub import db, library
from tvhub.models import FilmInfo, Link, LogRequest
from tvhub.resolver import RULES

NOW = "2026-12-16T20:00:00+00:00"
LATER = "2026-12-16T21:00:00+00:00"
INFO = FilmInfo("the-thing", "The Thing", 1982, "https://p/230", 109, "John Carpenter", 1091)


@pytest.fixture
def conn(tmp_path: Path):
    c = db.connect(tmp_path / "t.db")
    with c:
        library.sync_services(c, RULES, ["tubi"])
    yield c
    c.close()


def test_upsert_film_is_idempotent_and_updates(conn) -> None:
    with conn:
        a = library.upsert_film(conn, INFO, NOW)
        library.set_justwatch_match(conn, a, "tm123", "https://images.justwatch.com/poster/1/s332/film.jpg")
        b = library.upsert_film(conn, FilmInfo("the-thing", "The Thing (1982)", 1982, None, 109, None, 1091), LATER)
    assert a == b
    row = library.get_film(conn, a)
    assert row["title"] == "The Thing (1982)"
    assert row["fetched_at"] == LATER
    assert (row["tmdb_id"], row["justwatch_id"]) == (1091, "tm123")  # re-fetch keeps the JustWatch match
    assert row["poster_url"] == "https://images.justwatch.com/poster/1/s332/film.jpg"
    assert library.get_film_by_slug(conn, "the-thing")["id"] == a
    assert library.get_film_by_slug(conn, "nope") is None


def test_sync_services_subscription_and_priority(conn) -> None:
    tubi = library.get_service(conn, "tubi")
    assert (tubi.subscribed, tubi.priority, tubi.channel_id) == (True, 0, "41468")
    with conn:
        library.sync_services(conn, RULES, [])
    assert library.list_services(conn, subscribed_only=True) == []
    assert library.get_service(conn, "tubi").priority == 1000


def test_sync_services_rejects_unknown(conn) -> None:
    with pytest.raises(ValueError, match="netflix"):
        library.sync_services(conn, RULES, ["netflix"])


def test_auto_link_upsert_resets_verification_on_change(conn) -> None:
    with conn:
        fid = library.upsert_film(conn, INFO, NOW)
        library.upsert_auto_link(conn, fid, "tubi", "1", "movie")
        library.mark_verified(conn, fid, "tubi", "auto", NOW)
        library.upsert_auto_link(conn, fid, "tubi", "1", "movie")
    assert library.list_links(conn, fid) == [Link("tubi", "1", "movie", "auto", True)]
    with conn:
        library.upsert_auto_link(conn, fid, "tubi", "2", "movie")
    assert library.list_links(conn, fid) == [Link("tubi", "2", "movie", "auto", False)]


def test_session_lifecycle(conn) -> None:
    with conn:
        fid = library.upsert_film(conn, INFO, NOW)
        s1 = library.create_session(conn, fid, "tubi", "deep_link", NOW)
        s2 = library.create_session(conn, fid, "tubi", "open", LATER)
    latest = library.latest_open_session(conn)
    assert latest["id"] == s2 and latest["title"] == "The Thing" and latest["launch_check"] == "pending"
    with conn:
        library.set_launch_check(conn, s2, "ok")
        library.update_session_progress(conn, s2, 61, 6540)
        library.close_session(conn, s2, "unfinished", LATER)
    row = library.get_session(conn, s2)
    assert (row["status"], row["launch_check"], row["last_position_s"], row["duration_s"], row["ended_at"]) == (
        "unfinished", "ok", 61, 6540, LATER,
    )
    assert library.latest_open_session(conn)["id"] == s1
    assert library.get_session(conn, 999) is None


def test_diary_pending_roundtrip(conn) -> None:
    req = LogRequest(date(2026, 12, 16), rating=4.5, review="Wow", liked=True, tags=("horror", "remake"))
    with conn:
        fid = library.upsert_film(conn, INFO, NOW)
        e1 = library.add_diary_entry(conn, fid, req, origin="app", post_state="pending")
        e2 = library.add_diary_entry(conn, fid, LogRequest(date(2026, 12, 17)), origin="app", post_state="pending")
        library.set_diary_post_state(conn, e2, "posted", NOW)
    assert library.pending_diary_entries(conn) == [(e1, "the-thing", req)]


def test_sync_services_keeps_discovered_channel(conn) -> None:
    with conn:
        library.sync_services(conn, RULES, ["tubi", "crave"])
        library.set_channel_id(conn, "crave", "12345")
        library.sync_services(conn, RULES, ["tubi", "crave"])
    assert library.get_service(conn, "crave").channel_id == "12345"
