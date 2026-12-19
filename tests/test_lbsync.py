import threading
from contextlib import contextmanager
from datetime import date
from pathlib import Path

import pytest

from tvhub import db, library
from tvhub.lbsync import LetterboxdSync
from tvhub.letterboxd import LbdError, LbdMissing, LbdNotFound
from tvhub.models import LogRequest

NOW = "2026-12-21T13:00:00+00:00"


class FakeLetterboxd:
    def __init__(self) -> None:
        self.posted: list[tuple[str, date]] = []
        self.logged: list[LogRequest] = []
        self.lock = threading.Lock()
        self.fail_slugs: set[str] = set()
        self.missing_slugs: set[str] = set()
        self.slugs = {348: "alien"}

    def log(self, slug: str, req: LogRequest, *, dry_run: bool = False) -> str:
        if slug in self.fail_slugs:
            raise LbdError("log", "session expired")
        if slug in self.missing_slugs:
            raise LbdMissing("log", "film not found")
        with self.lock:
            self.posted.append((slug, req.watched_date))
            self.logged.append(req)
        return '{"id": "lb-%d"}' % len(self.posted)

    def slug_for_tmdb(self, tmdb_id: int) -> str:
        if tmdb_id not in self.slugs:
            raise LbdNotFound("web get", "no film")
        return self.slugs[tmdb_id]


@pytest.fixture
def setup(tmp_path: Path):
    path = tmp_path / "t.db"

    @contextmanager
    def connect():
        conn = db.connect(path)
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    with connect() as conn:
        alien = library.find_or_create_film(conn, title="Alien", year=1979, tmdb_id=348)
        orphan = library.find_or_create_film(conn, title="Orphan", year=None)
        e1 = library.add_diary_entry(conn, alien, LogRequest(date(2026, 12, 1), rating=5.0), origin="app")
        e2 = library.add_diary_entry(conn, orphan, LogRequest(date(2026, 12, 2)), origin="app")
    lb = FakeLetterboxd()
    return connect, lb, LetterboxdSync(connect, lb, lambda: NOW), (e1, e2)


def state(connect, entry_id):
    with connect() as conn:
        return conn.execute("SELECT * FROM diary_entry WHERE id = ?", (entry_id,)).fetchone()


def test_posts_pending_and_resolves_slug(setup) -> None:
    connect, lb, sync, (e1, e2) = setup
    report = sync.run()
    assert lb.posted == [("alien", date(2026, 12, 1))]
    assert (state(connect, e1)["lb_sync_state"], state(connect, e1)["lb_entry_id"]) == ("synced", "lb-1")
    assert state(connect, e2)["lb_sync_state"] == "failed"
    assert "not on Letterboxd" in state(connect, e2)["lb_error"]
    assert report.synced == 1 and [f[0] for f in report.failed] == [e2]
    with connect() as conn:
        assert library.get_film_by_tmdb(conn, 348)["letterboxd_slug"] == "alien"


def test_dry_run_writes_nothing(setup) -> None:
    connect, lb, sync, (e1, _) = setup
    assert set(sync.run(dry_run=True).planned) == set(setup[3])
    assert lb.posted == [] and state(connect, e1)["lb_sync_state"] == "pending"


def test_failed_entries_retry(setup) -> None:
    connect, lb, sync, (e1, _) = setup
    lb.fail_slugs.add("alien")
    sync.run()
    assert state(connect, e1)["lb_sync_state"] == "failed"
    lb.fail_slugs.clear()
    sync.run()
    assert state(connect, e1)["lb_sync_state"] == "synced"


def test_concurrent_runs_post_once(setup) -> None:
    connect, lb, _, (e1, _) = setup
    runs = [LetterboxdSync(connect, lb, lambda: NOW) for _ in range(4)]
    errors: list[BaseException] = []

    def call(run) -> None:
        try:
            run.run()
        except BaseException as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=call, args=(r,)) for r in runs]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert lb.posted.count(("alien", date(2026, 12, 1))) == 1
    assert state(connect, e1)["lb_sync_state"] == "synced"
    assert runs[0].status()["syncing"] == 0


def test_stale_claim_released(setup) -> None:
    connect, lb, sync, (e1, _) = setup
    with connect() as conn:
        assert library.claim_diary_entry(conn, e1, "2026-12-21T12:00:00+00:00")
    sync.run()
    assert state(connect, e1)["lb_sync_state"] == "synced"


def test_fresh_claim_not_stolen(setup) -> None:
    connect, lb, sync, (e1, _) = setup
    with connect() as conn:
        library.claim_diary_entry(conn, e1, "2026-12-21T12:55:00+00:00")
    sync.run()
    assert lb.posted == [] and state(connect, e1)["lb_sync_state"] == "syncing"


def test_edit_and_delete_states(setup) -> None:
    connect, lb, sync, (e1, e2) = setup
    sync.run()
    with connect() as conn:
        assert library.update_diary_entry(conn, e1, LogRequest(date(2026, 12, 1), rating=4.0))
        assert library.update_diary_entry(conn, e2, LogRequest(date(2026, 12, 3)))
        assert library.delete_diary_entry(conn, e2)
    assert state(connect, e1)["lb_sync_state"] == "dirty"
    assert state(connect, e2)["lb_sync_state"] == "deleted"
    assert sync.status()["dirty"] == 1 and sync.status()["deleted"] == 1
    posted = len(lb.posted)
    sync.run()
    assert len(lb.posted) == posted  # dirty/deleted are never posted


def test_edit_between_queue_and_claim_posts_edited_row(setup, monkeypatch) -> None:
    connect, lb, sync, (e1, _) = setup
    with connect() as conn:
        stale = library.sync_queue(conn)
    with connect() as conn:
        library.update_diary_entry(conn, e1, LogRequest(date(2026, 12, 1), rating=4.0))
    monkeypatch.setattr(library, "sync_queue", lambda conn: stale)
    sync.run()
    first = [req for req in lb.logged if req.watched_date == date(2026, 12, 1)]
    assert len(first) == 1 and first[0].rating == 4.0


def test_missing_from_lbd_releases_claim(setup) -> None:
    connect, lb, sync, (e1, e2) = setup
    lb.missing_slugs.add("alien")
    with pytest.raises(LbdMissing):
        sync.run()
    assert state(connect, e1)["lb_sync_state"] == "pending"
    assert state(connect, e1)["lb_claimed_at"] is None
    assert state(connect, e2)["lb_sync_state"] == "pending"
    assert lb.posted == []


def test_slug_conflict_marks_failed(setup) -> None:
    connect, lb, sync, (e1, _) = setup
    with connect() as conn:
        library.find_or_create_film(conn, title="Other Alien", year=1979, letterboxd_slug="alien")
    report = sync.run()
    assert state(connect, e1)["lb_sync_state"] == "failed"
    assert "already linked to another tvhub film" in state(connect, e1)["lb_error"]
    assert report.failed[0][0] == e1
    assert lb.posted == []


def test_edit_during_post_stays_dirty(setup) -> None:
    connect, lb, sync, (e1, _) = setup
    with connect() as conn:
        library.claim_diary_entry(conn, e1, NOW)
        library.update_diary_entry(conn, e1, LogRequest(date(2026, 12, 1), rating=3.0))
        library.mark_synced(conn, e1, NOW, "lb-9")
    row = state(connect, e1)
    assert (row["lb_sync_state"], row["lb_entry_id"]) == ("dirty", "lb-9")
