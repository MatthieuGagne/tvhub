from datetime import date

import pytest

from tvhub import db, diary_entry, identity, syncstate
from tvhub.models import LogRequest

NOW = "2026-12-21T13:00:00+00:00"


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "t.db")
    try:
        with c:
            fid = identity.find_or_create(c, title="Alien", year=1979, letterboxd_slug="alien")
            diary_entry.insert(c, fid, LogRequest(date(2026, 12, 1), tags=("a", "b")), origin="app")
        yield c
    finally:
        c.close()


def stored(conn, entry_id=1):
    return conn.execute("SELECT * FROM diary_entry WHERE id = ?", (entry_id,)).fetchone()


@pytest.mark.parametrize(
    ("tags", "expected"),
    [(["a", "", "b"], ("a", "b")), ([" a ", " b"], ("a", "b")), (["", " "], ()), ([], ())],
)
def test_clean_tags_strips_and_drops_empty(tags, expected) -> None:
    assert diary_entry.clean_tags(tags) == expected


@pytest.mark.parametrize(("raw", "expected"), [("a,,b", ("a", "b")), (" a , b ", ("a", "b")), ("", ()), (None, ())])
def test_from_row_applies_the_tag_rule(conn, raw, expected) -> None:
    conn.execute("UPDATE diary_entry SET tags = ? WHERE id = 1", (raw,))
    assert diary_entry.from_row(stored(conn)).tags == expected


def test_insert_then_from_row_round_trips(conn) -> None:
    req = LogRequest(date(2026, 12, 2), rating=3.5, review="Fine.", liked=True, rewatch=True, tags=("x", "y"))
    entry_id = diary_entry.insert(conn, stored(conn)["film_id"], req, origin="app")
    assert diary_entry.from_row(stored(conn, entry_id)) == req


def test_update_marks_synced_entry_dirty(conn) -> None:
    syncstate.posted(conn, 1, NOW, "https://boxd.it/abc")
    assert diary_entry.update(conn, 1, LogRequest(date(2026, 12, 1), rating=4.0)) is True
    assert stored(conn)["rating"] == 4.0
    assert syncstate.current_state(conn, 1) == "dirty"


def test_update_leaves_pending_entry_pending(conn) -> None:
    assert diary_entry.update(conn, 1, LogRequest(date(2026, 12, 1), rating=4.0)) is True
    assert syncstate.current_state(conn, 1) == "pending"


def test_update_refuses_deleted_entry(conn) -> None:
    syncstate.deleted(conn, 1)
    assert diary_entry.update(conn, 1, LogRequest(date(2026, 12, 1), rating=4.0)) is False
    assert stored(conn)["rating"] is None
