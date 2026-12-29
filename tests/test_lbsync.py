import json
import threading
from contextlib import contextmanager
from datetime import date
from pathlib import Path

import pytest

from tvhub import db, identity, library, play_session, syncstate
from tvhub.lbsync import _entry_id, parse_diary_html
from tvhub.letterboxd import LbdError, LbdMissing, LbdNotFound
from tvhub.models import LogRequest
from tvhub.sync import Sync

NOW = "2026-12-21T13:00:00+00:00"
FIXTURES = Path(__file__).parent / "fixtures"


class FakeLetterboxd:
    def __init__(self) -> None:
        self.posted: list[tuple[str, date]] = []
        self.logged: list[LogRequest] = []
        self.lock = threading.Lock()
        self.fail_slugs: set[str] = set()
        self.missing_slugs: set[str] = set()
        self.slugs = {348: "alien"}
        self.pages: dict[str, str] = {}
        self.page_calls: list[str] = []
        self.edited: list[tuple[str, str, LogRequest]] = []
        self.deleted: list[tuple[str, str]] = []
        self.gone: set[str] = set()  # entry ids Letterboxd answers 404 for
        self.fail_entries: set[str] = set()
        self.on_edit = None  # called mid-PATCH, to simulate a concurrent change

    def edit_entry(self, lid: str, slug: str, req: LogRequest) -> bool:
        if lid in self.fail_entries:
            raise LbdError("entry edit", "HTTP 500")
        if self.on_edit is not None:
            self.on_edit()
        self.edited.append((lid, slug, req))
        return lid not in self.gone

    def delete_entry(self, lid: str, slug: str) -> bool:
        if lid in self.fail_entries:
            raise LbdError("entry delete", "HTTP 500")
        self.deleted.append((lid, slug))
        return lid not in self.gone

    def username(self) -> str:
        return "tester"

    def web_get(self, path: str) -> str:
        self.page_calls.append(path)
        return self.pages[path]

    def log(self, slug: str, req: LogRequest, *, dry_run: bool = False) -> str:
        if slug in self.fail_slugs:
            raise LbdError("log", "session expired")
        if slug in self.missing_slugs:
            raise LbdMissing("log", "film not found")
        with self.lock:
            self.posted.append((slug, req.watched_date))
            self.logged.append(req)
        return json.dumps({"logEntry": {"id": "lb-%d" % len(self.posted)}}, indent=2)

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
        alien = identity.find_or_create(conn, title="Alien", year=1979, tmdb_id=348)
        orphan = identity.find_or_create(conn, title="Orphan", year=None)
        e1 = library.insert_diary_entry(conn, alien, LogRequest(date(2026, 12, 1), rating=5.0), origin="app")
        e2 = library.insert_diary_entry(conn, orphan, LogRequest(date(2026, 12, 2)), origin="app")
    lb = FakeLetterboxd()
    return connect, lb, Sync(connect, lb, lambda: NOW, enabled=True, sandbox=False), (e1, e2)


def state(connect, entry_id):
    with connect() as conn:
        return conn.execute("SELECT * FROM diary_entry WHERE id = ?", (entry_id,)).fetchone()


def test_posts_pending_and_resolves_slug(setup) -> None:
    connect, lb, sync, (e1, e2) = setup
    report = sync.run()
    assert lb.posted == [("alien", date(2026, 12, 1))]
    assert (state(connect, e1)["lb_sync_state"], state(connect, e1)["lb_entry_id"]) == ("synced", "https://boxd.it/lb-1")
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
    runs = [Sync(connect, lb, lambda: NOW, enabled=True, sandbox=False) for _ in range(4)]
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
    assert runs[0].status()["counts"]["syncing"] == 0


def test_stale_claim_released(setup) -> None:
    connect, lb, sync, (e1, _) = setup
    with connect() as conn:
        assert syncstate.claim_post(conn, e1, "2026-12-21T12:00:00+00:00") is not None
    sync.run()
    assert state(connect, e1)["lb_sync_state"] == "synced"


def test_fresh_claim_not_stolen(setup) -> None:
    connect, lb, sync, (e1, _) = setup
    with connect() as conn:
        syncstate.claim_post(conn, e1, "2026-12-21T12:55:00+00:00")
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
    assert sync.status()["counts"]["dirty"] == 1 and sync.status()["counts"]["deleted"] == 1
    posted = len(lb.posted)
    report = sync.run()
    assert len(lb.posted) == posted  # dirty/deleted are never posted as new entries
    assert (report.updated, report.deleted) == (1, 1)


def test_edit_between_queue_and_claim_posts_edited_row(setup, monkeypatch) -> None:
    connect, lb, sync, (e1, _) = setup
    with connect() as conn:
        stale = syncstate.pending(conn)
    with connect() as conn:
        library.update_diary_entry(conn, e1, LogRequest(date(2026, 12, 1), rating=4.0))
    monkeypatch.setattr(syncstate, "pending", lambda conn: stale)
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
        identity.find_or_create(conn, title="Other Alien", year=1979, letterboxd_slug="alien")
    report = sync.run()
    assert state(connect, e1)["lb_sync_state"] == "failed"
    assert "already linked to another tvhub film" in state(connect, e1)["lb_error"]
    assert report.failed[0][0] == e1
    assert lb.posted == []


def test_edit_during_post_stays_dirty(setup) -> None:
    connect, lb, sync, (e1, _) = setup
    with connect() as conn:
        syncstate.claim_post(conn, e1, NOW)
        library.update_diary_entry(conn, e1, LogRequest(date(2026, 12, 1), rating=3.0))
        syncstate.posted(conn, e1, NOW, "lb-9")
    row = state(connect, e1)
    assert (row["lb_sync_state"], row["lb_entry_id"]) == ("dirty", "lb-9")


def synced_alien(connect, lb_id="https://boxd.it/abc123"):
    with connect() as conn:
        film = identity.find_or_create(conn, title="Alien", year=1979, tmdb_id=348, letterboxd_slug="alien")
        entry = library.insert_diary_entry(conn, film, LogRequest(date(2026, 12, 1), rating=5.0), origin="app")
        syncstate.posted(conn, entry, NOW, lb_id)
    return entry


@pytest.fixture
def synced(tmp_path: Path):
    connect = connect_factory(tmp_path / "t.db")
    entry = synced_alien(connect)
    lb = FakeLetterboxd()
    return connect, lb, Sync(connect, lb, lambda: NOW, enabled=True, sandbox=False), entry


def test_edit_patches_existing_entry(synced) -> None:
    connect, lb, sync, entry = synced
    with connect() as conn:
        library.update_diary_entry(conn, entry, LogRequest(date(2026, 12, 1), rating=3.5, review="Better."))
    report = sync.run()
    assert report.updated == 1 and report.synced == 0 and lb.posted == []
    assert [(lid, slug, req.rating, req.review) for lid, slug, req in lb.edited] == [("abc123", "alien", 3.5, "Better.")]
    row = state(connect, entry)
    assert (row["lb_sync_state"], row["lb_entry_id"], row["lb_claimed_at"]) == ("synced", "https://boxd.it/abc123", None)


def test_edit_during_patch_stays_dirty(synced) -> None:
    connect, lb, sync, entry = synced
    with connect() as conn:
        library.update_diary_entry(conn, entry, LogRequest(date(2026, 12, 1), rating=3.5))

    def edit_again() -> None:
        with connect() as conn:
            library.update_diary_entry(conn, entry, LogRequest(date(2026, 12, 1), rating=2.0))

    lb.on_edit = edit_again
    sync.run()
    assert state(connect, entry)["lb_sync_state"] == "dirty"
    lb.on_edit = None
    sync.run()
    assert [req.rating for _, _, req in lb.edited] == [3.5, 2.0]
    assert state(connect, entry)["lb_sync_state"] == "synced"


def test_delete_purges_row_and_unlinks_sessions(synced) -> None:
    connect, lb, sync, entry = synced
    with connect() as conn:
        session = play_session.start(conn, 1, None, "open", NOW)
        play_session.finish_for_watch(conn, 1, NOW, entry_id=entry, session_id=session)
        library.delete_diary_entry(conn, entry)
    report = sync.run()
    assert report.deleted == 1 and lb.deleted == [("abc123", "alien")]
    assert state(connect, entry) is None
    with connect() as conn:
        assert play_session.get(conn, session)["diary_entry_id"] is None


def test_delete_of_entry_already_gone_counts_as_done(synced) -> None:
    connect, lb, sync, entry = synced
    lb.gone.add("abc123")
    with connect() as conn:
        library.delete_diary_entry(conn, entry)
    assert sync.run().deleted == 1
    assert state(connect, entry) is None


def test_edit_of_entry_gone_from_letterboxd_stays_dirty(synced) -> None:
    connect, lb, sync, entry = synced
    lb.gone.add("abc123")
    with connect() as conn:
        library.update_diary_entry(conn, entry, LogRequest(date(2026, 12, 1), rating=3.5))
    report = sync.run()
    assert report.failed == [(entry, "entry no longer on Letterboxd")]
    row = state(connect, entry)
    assert (row["lb_sync_state"], row["lb_error"]) == ("dirty", "entry no longer on Letterboxd")
    assert lb.posted == []


def test_failed_edit_and_delete_keep_their_state_and_never_post(synced) -> None:
    connect, lb, sync, entry = synced
    other = synced_alien(connect, "https://boxd.it/zzz999")
    lb.fail_entries |= {"abc123", "zzz999"}
    with connect() as conn:
        library.update_diary_entry(conn, entry, LogRequest(date(2026, 12, 1), rating=3.5))
        library.delete_diary_entry(conn, other)
    report = sync.run()
    assert {e for e, _ in report.failed} == {entry, other}
    assert state(connect, entry)["lb_sync_state"] == "dirty"
    assert state(connect, other)["lb_sync_state"] == "deleted"
    assert state(connect, entry)["lb_claimed_at"] is None
    lb.fail_entries.clear()
    sync.run()
    assert lb.posted == []
    assert state(connect, entry)["lb_sync_state"] == "synced" and state(connect, other) is None


def test_deleting_a_never_synced_entry_purges_without_calling(setup) -> None:
    connect, lb, sync, (e1, _) = setup
    with connect() as conn:
        library.delete_diary_entry(conn, e1)
    report = sync.run()
    assert report.deleted == 1 and lb.deleted == [] and lb.posted == []
    assert state(connect, e1) is None


def test_delete_waits_for_an_in_flight_create(setup) -> None:
    connect, lb, sync, (e1, _) = setup
    with connect() as conn:
        syncstate.claim_post(conn, e1, NOW)  # another run is posting it right now
        library.delete_diary_entry(conn, e1)
    sync.run()
    assert state(connect, e1)["lb_sync_state"] == "deleted" and lb.deleted == []


def test_change_without_entry_id_is_backfilled_first(tmp_path: Path) -> None:
    connect = connect_factory(tmp_path / "t.db")
    entry = synced_alien(connect, None)
    lb = FakeLetterboxd()
    lb.pages = {"/tester/films/diary/": (FIXTURES / "lb_diary_page_1.html").read_text(encoding="utf-8")}
    sync = Sync(connect, lb, lambda: NOW, enabled=True, sandbox=False)
    with connect() as conn:
        library.delete_diary_entry(conn, entry)
    assert sync.run().deleted == 1
    assert lb.deleted == [("hU2EAH", "alien")] and lb.posted == []


def test_change_without_findable_entry_id_errors_and_never_posts(tmp_path: Path) -> None:
    connect = connect_factory(tmp_path / "t.db")
    entry = synced_alien(connect, None)
    lb = FakeLetterboxd()
    lb.pages = {"/tester/films/diary/": "<html></html>"}
    sync = Sync(connect, lb, lambda: NOW, enabled=True, sandbox=False)
    with connect() as conn:
        library.update_diary_entry(conn, entry, LogRequest(date(2026, 12, 1), rating=3.5))
    report = sync.run()
    assert report.failed == [(entry, "no Letterboxd entry id")]
    row = state(connect, entry)
    assert (row["lb_sync_state"], row["lb_error"]) == ("dirty", "no Letterboxd entry id")
    assert lb.posted == [] and lb.edited == []


def test_dry_run_plans_changes_without_calling(synced) -> None:
    connect, lb, sync, entry = synced
    with connect() as conn:
        library.update_diary_entry(conn, entry, LogRequest(date(2026, 12, 1), rating=3.5))
    report = sync.run(dry_run=True)
    assert report.planned == [entry] and lb.edited == []
    assert state(connect, entry)["lb_sync_state"] == "dirty"


def test_entry_id_parses_lbd_log_fixture() -> None:
    output = (FIXTURES / "lb_log_entry.json").read_text(encoding="utf-8")
    assert _entry_id(output) == "https://boxd.it/fqHMA7"


def test_parse_diary_html_reads_viewing_lids() -> None:
    entries = parse_diary_html((FIXTURES / "lb_diary_page_1.html").read_text(encoding="utf-8"))
    assert [(e.slug, e.watched_date, e.rating, e.entry_id) for e in entries] == [
        ("alien", "2026-12-01", 5.0, "https://boxd.it/hU2EAH"),
        ("orphan", "2026-12-02", None, "https://boxd.it/orphanlid"),
        ("stalker", "2026-12-04", 3.0, "https://boxd.it/stalker1"),
        ("stalker", "2026-12-04", 2.0, "https://boxd.it/stalker2"),
        ("tie", "2026-12-06", 4.5, "https://boxd.it/tie45"),
        ("tie", "2026-12-06", 3.5, "https://boxd.it/tie35"),
    ]


def connect_factory(path: Path):
    @contextmanager
    def connect():
        conn = db.connect(path)
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    return connect


def test_backfill_entry_ids_matches_by_film_date_and_paginates(tmp_path: Path) -> None:
    connect = connect_factory(tmp_path / "t.db")
    with connect() as conn:
        entries = {}
        for key, title, slug, watched, rating, sync_state, lb_id in [
            ("alien", "Alien", "alien", date(2026, 12, 1), 5.0, "synced", None),
            ("tie", "Tie", "tie", date(2026, 12, 6), 4.5, "synced", None),
            ("heat", "Heat", "heat", date(2026, 12, 5), 4.0, "synced", ""),
            ("ambig", "Stalker", "stalker", date(2026, 12, 4), None, "synced", None),
            ("unmatched", "Missing", "missing", date(2026, 12, 30), 4.0, "synced", None),
            ("pending", "Orphan", "orphan", date(2026, 12, 2), None, "pending", None),
            ("keep", "Keep", "keep", date(2026, 12, 7), 4.0, "synced", "keep-me"),
        ]:
            film = identity.find_or_create(conn, title=title, year=None, letterboxd_slug=slug)
            entry_id = library.insert_diary_entry(conn, film, LogRequest(watched, rating=rating), origin="app")
            if sync_state != "pending":
                syncstate.posted(conn, entry_id, NOW, lb_id)
            entries[key] = entry_id
    lb = FakeLetterboxd()
    lb.pages = {
        "/tester/films/diary/": (FIXTURES / "lb_diary_page_1.html").read_text(encoding="utf-8"),
        "/tester/films/diary/page/2/": (FIXTURES / "lb_diary_page_2.html").read_text(encoding="utf-8"),
    }
    sync = Sync(connect, lb, lambda: NOW, enabled=True, sandbox=False)

    report = sync.backfill_ids()

    assert report.updated == 3
    assert set(report.unmatched) == {entries["unmatched"]}
    assert set(report.ambiguous) == {entries["ambig"]}
    assert lb.page_calls == ["/tester/films/diary/", "/tester/films/diary/page/2/"]
    assert state(connect, entries["alien"])["lb_entry_id"] == "https://boxd.it/hU2EAH"
    assert state(connect, entries["tie"])["lb_entry_id"] == "https://boxd.it/tie45"
    assert state(connect, entries["heat"])["lb_entry_id"] == "https://boxd.it/paGe2id"
    assert state(connect, entries["ambig"])["lb_entry_id"] is None
    assert state(connect, entries["unmatched"])["lb_entry_id"] is None
    assert state(connect, entries["pending"])["lb_entry_id"] is None
    assert state(connect, entries["keep"])["lb_entry_id"] == "keep-me"
    again = sync.backfill_ids()
    assert again.updated == 0
    assert set(again.unmatched) == {entries["unmatched"]}
    assert set(again.ambiguous) == {entries["ambig"]}
    assert state(connect, entries["keep"])["lb_entry_id"] == "keep-me"


def test_backfill_entry_ids_stops_when_all_matched_and_dry_run(tmp_path: Path) -> None:
    connect = connect_factory(tmp_path / "t.db")
    with connect() as conn:
        film = identity.find_or_create(conn, title="Alien", year=1979, letterboxd_slug="alien")
        entry_id = library.insert_diary_entry(conn, film, LogRequest(date(2026, 12, 1), rating=5.0), origin="app")
        syncstate.posted(conn, entry_id, NOW, None)
    lb = FakeLetterboxd()
    lb.pages = {"/tester/films/diary/": (FIXTURES / "lb_diary_page_1.html").read_text(encoding="utf-8")}
    sync = Sync(connect, lb, lambda: NOW, enabled=True, sandbox=False)

    report = sync.backfill_ids(dry_run=True)

    assert report.updated == 1
    assert lb.page_calls == ["/tester/films/diary/"]
    assert state(connect, entry_id)["lb_entry_id"] is None

    assert sync.backfill_ids().updated == 1
    assert state(connect, entry_id)["lb_entry_id"] == "https://boxd.it/hU2EAH"
