import json
import threading
from contextlib import contextmanager
from datetime import date
from pathlib import Path

import pytest

from tvhub import db, library
from tvhub.lbsync import LetterboxdSync, _entry_id, parse_diary_html
from tvhub.letterboxd import LbdError, LbdMissing, LbdNotFound
from tvhub.models import LogRequest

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
        self.remote: list[str] = []
        self.wl_calls: list[tuple[str, str]] = []
        self.wl_read_error = False
        self.wl_fail: set[str] = set()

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

    def watchlist(self, username: str) -> list[str]:
        if self.wl_read_error:
            raise LbdError("web get", "HTTP 403")
        return list(self.remote)

    def watchlist_add(self, slug: str) -> None:
        if slug in self.wl_fail:
            raise LbdError("web watchlist", "boom")
        self.wl_calls.append(("add", slug))

    def watchlist_remove(self, slug: str) -> None:
        if slug in self.wl_fail:
            raise LbdError("web watchlist", "boom")
        self.wl_calls.append(("remove", slug))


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


def watch(connect, *films) -> None:
    with connect() as conn:
        wl = library.local_playlist_id(conn, library.WATCHLIST)
        for title, tmdb_id, slug in films:
            fid = library.find_or_create_film(conn, title=title, year=None, tmdb_id=tmdb_id)
            if slug:
                library.set_film_slug(conn, fid, slug)
            library.add_playlist_entry(conn, wl, fid, NOW)


def test_mirror_adds_and_removes(setup) -> None:
    connect, lb, sync, _ = setup
    watch(connect, ("Heat", 949, "heat"), ("Ran", 11645, "ran"))
    lb.remote = ["ran", "extra"]
    report = sync.run().watchlist
    assert sorted(lb.wl_calls) == [("add", "heat"), ("remove", "extra")]
    assert (report.added, report.removed, report.failed) == (["heat"], ["extra"], [])


def test_mirror_read_failure_pushes_nothing(setup) -> None:
    connect, lb, sync, _ = setup
    watch(connect, ("Heat", 949, "heat"))
    lb.wl_read_error = True
    report = sync.run().watchlist
    assert lb.wl_calls == [] and report.error


def test_mirror_one_failure_does_not_stop_others(setup) -> None:
    connect, lb, sync, _ = setup
    watch(connect, ("Heat", 949, "heat"), ("Ran", 11645, "ran"))
    lb.wl_fail = {"heat"}
    report = sync.run().watchlist
    assert lb.wl_calls == [("add", "ran")]
    assert [s for s, _ in report.failed] == ["heat"]


def test_mirror_looks_up_missing_slug_or_reports_unsynced(setup) -> None:
    connect, lb, sync, _ = setup
    lb.slugs[999] = "found-film"
    watch(connect, ("Found", 999, None), ("Nowhere", 12345, None))
    report = sync.run().watchlist
    assert lb.wl_calls == [("add", "found-film")]
    assert report.unsynced == ["Nowhere"]


def test_mirror_skips_removals_when_a_lookup_failed(setup, monkeypatch) -> None:
    connect, lb, sync, _ = setup
    watch(connect, ("Heat", 949, None))
    monkeypatch.setattr(lb, "slug_for_tmdb", lambda _id: (_ for _ in ()).throw(LbdError("web get", "timeout")))
    lb.remote = ["heat"]
    report = sync.run().watchlist
    assert lb.wl_calls == [] and report.failed


def test_mirror_removes_duplicate_live_slug_once(setup) -> None:
    connect, lb, sync, _ = setup
    watch(connect, ("Heat", 949, "heat"))
    lb.remote = ["extra", "extra", "heat"]
    report = sync.run().watchlist
    assert lb.wl_calls == [("remove", "extra")]
    assert report.removed == ["extra"]


def test_mirror_does_not_clear_on_empty_tvhub_watchlist(setup) -> None:
    connect, lb, sync, _ = setup
    lb.remote = ["extra"]
    report = sync.run().watchlist
    assert lb.wl_calls == []
    assert report.removed == []
    assert report.error == "tvhub Watchlist is empty; not removing Letterboxd watchlist entries"


def test_mirror_does_not_clear_when_all_watchlist_films_are_unsynced(setup) -> None:
    connect, lb, sync, _ = setup
    watch(connect, ("Nowhere", None, None))
    lb.remote = ["extra"]
    report = sync.run().watchlist
    assert lb.wl_calls == []
    assert report.error
    assert report.unsynced == ["Nowhere"]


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
            film = library.find_or_create_film(conn, title=title, year=None, letterboxd_slug=slug)
            entry_id = library.add_diary_entry(conn, film, LogRequest(watched, rating=rating), origin="app")
            if sync_state != "pending":
                library.mark_synced(conn, entry_id, NOW, lb_id)
            entries[key] = entry_id
    lb = FakeLetterboxd()
    lb.pages = {
        "/tester/films/diary/": (FIXTURES / "lb_diary_page_1.html").read_text(encoding="utf-8"),
        "/tester/films/diary/page/2/": (FIXTURES / "lb_diary_page_2.html").read_text(encoding="utf-8"),
    }
    sync = LetterboxdSync(connect, lb, lambda: NOW)

    report = sync.backfill_entry_ids()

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
    again = sync.backfill_entry_ids()
    assert again.updated == 0
    assert set(again.unmatched) == {entries["unmatched"]}
    assert set(again.ambiguous) == {entries["ambig"]}
    assert state(connect, entries["keep"])["lb_entry_id"] == "keep-me"


def test_backfill_entry_ids_stops_when_all_matched_and_dry_run(tmp_path: Path) -> None:
    connect = connect_factory(tmp_path / "t.db")
    with connect() as conn:
        film = library.find_or_create_film(conn, title="Alien", year=1979, letterboxd_slug="alien")
        entry_id = library.add_diary_entry(conn, film, LogRequest(date(2026, 12, 1), rating=5.0), origin="app")
        library.mark_synced(conn, entry_id, NOW, None)
    lb = FakeLetterboxd()
    lb.pages = {"/tester/films/diary/": (FIXTURES / "lb_diary_page_1.html").read_text(encoding="utf-8")}
    sync = LetterboxdSync(connect, lb, lambda: NOW)

    report = sync.backfill_entry_ids(dry_run=True)

    assert report.updated == 1
    assert lb.page_calls == ["/tester/films/diary/"]
    assert state(connect, entry_id)["lb_entry_id"] is None

    assert sync.backfill_entry_ids().updated == 1
    assert state(connect, entry_id)["lb_entry_id"] == "https://boxd.it/hU2EAH"
