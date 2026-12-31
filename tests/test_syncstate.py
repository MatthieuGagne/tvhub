from datetime import date

import pytest

from tvhub import db, diary_entry, identity, syncstate
from tvhub.models import LogRequest

NOW = "2026-12-21T13:00:00+00:00"
LATER = "2026-12-21T13:20:00+00:00"


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "t.db")
    try:
        with c:
            fid = identity.find_or_create(c, title="Alien", year=1979, letterboxd_slug="alien")
            diary_entry.insert(c, fid, LogRequest(date(2026, 12, 1)), origin="app")
        yield c
    finally:
        c.close()


def row(conn, entry_id=1):
    return conn.execute("SELECT * FROM diary_entry WHERE id = ?", (entry_id,)).fetchone()


def test_claim_post_marks_syncing_and_second_claim_is_lost(conn) -> None:
    claimed = syncstate.claim_post(conn, 1, NOW)
    assert claimed["lb_sync_state"] == "syncing"
    assert syncstate.claim_post(conn, 1, NOW) is None


def test_failed_post_can_be_reclaimed(conn) -> None:
    syncstate.claim_post(conn, 1, NOW)
    syncstate.failed(conn, 1, "boom")
    r = row(conn)
    assert (r["lb_sync_state"], r["lb_error"], r["lb_claimed_at"]) == ("failed", "boom", None)
    assert syncstate.claim_post(conn, 1, NOW) is not None


def test_stale_claim_is_released(conn) -> None:
    syncstate.claim_post(conn, 1, NOW)
    assert syncstate.release_stale(conn, NOW) == 0
    assert syncstate.release_stale(conn, LATER) == 1
    assert row(conn)["lb_sync_state"] == "pending"


def test_release_marks_pending(conn) -> None:
    syncstate.claim_post(conn, 1, NOW)
    syncstate.release(conn, 1)
    assert row(conn)["lb_sync_state"] == "pending"


def test_edit_marks_dirty_and_stale_apply_keeps_it_dirty(conn) -> None:
    syncstate.posted(conn, 1, NOW, "https://boxd.it/abc")
    conn.execute("UPDATE diary_entry SET lb_sync_state = 'dirty' WHERE id = 1")
    claimed = syncstate.claim_change(conn, 1, NOW)
    assert claimed is not None
    assert syncstate.edit_applied(conn, claimed, NOW) is True
    assert syncstate.current_state(conn, 1) == "synced"
    conn.execute("UPDATE diary_entry SET lb_sync_state = 'dirty' WHERE id = 1")
    stale = syncstate.entry(conn, 1)
    diary_entry.update(conn, 1, LogRequest(date(2026, 12, 2)))
    assert syncstate.edit_applied(conn, stale, NOW) is False
    assert syncstate.current_state(conn, 1) == "dirty"


def test_claim_change_lost_to_fresh_claim(conn) -> None:
    syncstate.posted(conn, 1, NOW, "x")
    conn.execute("UPDATE diary_entry SET lb_sync_state = 'dirty' WHERE id = 1")
    assert syncstate.claim_change(conn, 1, NOW) is not None
    assert syncstate.claim_change(conn, 1, NOW) is None


def test_delete_marks_deleted_once(conn) -> None:
    assert syncstate.deleted(conn, 1) is True
    assert syncstate.deleted(conn, 1) is False
