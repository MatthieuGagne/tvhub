# Record Watch Module Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One module (`watch.record_watch`) owns every write a logged watch implies, and all three in-scope callers (`Hub.log`, `Hub.log_film`, seen-session answers via `Hub.answer_seen`) use it.

**Architecture:** `src/tvhub/watch.py` holds `record_watch(conn, film_id, req, origin, now)`, where `origin` is a frozen value (`FromSession`, `Manual`, `SeenAnswer`). Every origin writes the diary entry, the `seen_film` mark and the playlist rule, and finishes the film's sessions. `library` keeps plain SQL helpers; `library.add_diary_entry` stays untouched for `recommend.feedback` (#187 out of scope). `seen_session.answer` moves to `Hub.answer_seen`.

**Tech Stack:** Python, sqlite3, pytest.

**Spec:** `docs/superpowers/specs/2026-12-28-record-watch-design.md`

## Global Constraints

- Every logged watch marks the film seen (`add_seen_film(film_id, "diary", now)`) and removes it from every playlist unless `"abandoned"` is in `req.tags`.
- Every logged watch finishes every `playing` or `unfinished` session of the film (`finish_film_sessions`). A `FromSession` origin additionally closes the target session as `finished` with `diary_entry_id` set.
- `diary_entry.origin` stays `'app'` for all three origins (the column records which side wrote the entry, `PRAGMA`/`db.py:59` only allows `'app'`/`'letterboxd'`).
- `recommend.feedback` (`recommend.py:380`) keeps calling `library.add_diary_entry` unchanged.
- Tests assert full post-conditions against real temporary SQLite files, never mocked connections.

---

## File Structure

- Create `src/tvhub/watch.py` — origin values and `record_watch`.
- Modify `src/tvhub/library.py` — add `insert_diary_entry`; delete `close_unfinished_sessions`.
- Modify `src/tvhub/core.py` — `Hub.log` and `Hub.log_film` call `record_watch`; add `Hub.answer_seen`; imports `date`, `seen_session`, `watch`.
- Modify `src/tvhub/seen_session.py` — remove `answer` and `_film`; keep `STATUSES`, `WANT_PLAYLIST`, `candidates`, `_discover`.
- Modify `src/tvhub/cli/films.py` — `_answer` calls `wiring.hub(...).answer_seen(...)`.
- Create `tests/test_watch.py` — per-origin post-condition tests.
- Modify `tests/test_core.py` — log tests expect the seen mark and concurrent-session finish; add the concurrent-session test.
- Modify `tests/test_seen_session.py` — answer tests drive `Hub.answer_seen`.
- Modify `tests/test_library.py` — delete the two `close_unfinished_sessions` tests.

---

### Task 1: `watch.record_watch` and `library.insert_diary_entry`

**Files:**
- Modify: `src/tvhub/library.py` (add `insert_diary_entry` next to `add_diary_entry`, around line 769)
- Create: `src/tvhub/watch.py`
- Test: `tests/test_watch.py`

**Interfaces:**
- Consumes: `library.latest_diary_entry(conn, film_id)`, `library.update_diary_entry(conn, entry_id, req)`, `library.add_seen_film(conn, film_id, source, now)`, `library.remove_watched_from_playlists(conn, film_id)`, `library.close_session(conn, session_id, status, now, diary_entry_id=None)`, `library.finish_film_sessions(conn, film_id, now)`, `LogRequest` (`watched_date: date`, `rating: float | None`, `review: str | None`, `liked: bool`, `rewatch: bool`, `tags: tuple[str, ...]`).
- Produces: `watch.FromSession(session_id: int)`, `watch.Manual()`, `watch.SeenAnswer()`, `watch.Origin = FromSession | Manual | SeenAnswer`, `watch.record_watch(conn: sqlite3.Connection, film_id: int, req: LogRequest, origin: Origin, now: str) -> int`, `library.insert_diary_entry(conn, film_id, req, origin) -> int`.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_watch.py`:

```python
from datetime import date
from pathlib import Path

import pytest

from tvhub import db, library, watch
from tvhub.models import LogRequest

NOW = "2026-12-19T20:30:00+00:00"
LATER = "2026-12-19T21:00:00+00:00"


@pytest.fixture
def conn(tmp_path: Path):
    c = db.connect(tmp_path / "t.db")
    yield c
    c.close()


def new_film(conn, title: str = "Casino", slug: str = "casino") -> int:
    return library.find_or_create_film(conn, title=title, year=1995, letterboxd_slug=slug)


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
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest -q tests/test_watch.py`
Expected: collection fails with `ImportError: cannot import name 'watch'` (or `watch` has no attribute `record_watch`).

- [ ] **Step 3: Add `library.insert_diary_entry`**

In `src/tvhub/library.py`, directly below `add_diary_entry`, add:

```python
def insert_diary_entry(conn: sqlite3.Connection, film_id: int, req: LogRequest, origin: str) -> int:
    """Insert a new diary entry row; the caller applies the rewatch and playlist rules."""
    cur = conn.execute(
        """INSERT INTO diary_entry (film_id, watched_date, rating, liked, rewatch, review_text, tags, origin)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            film_id, req.watched_date.isoformat(), req.rating, int(req.liked), int(req.rewatch),
            req.review, ",".join(req.tags) or None, origin,
        ),
    )
    return cur.lastrowid
```

- [ ] **Step 4: Create `src/tvhub/watch.py`**

```python
"""Recording a watch: every write a logged watch implies lives here (#206)."""

import sqlite3
from dataclasses import dataclass

from . import library
from .models import LogRequest


@dataclass(frozen=True)
class FromSession:
    session_id: int


@dataclass(frozen=True)
class Manual:
    pass


@dataclass(frozen=True)
class SeenAnswer:
    pass


Origin = FromSession | Manual | SeenAnswer


def record_watch(
    conn: sqlite3.Connection, film_id: int, req: LogRequest, origin: Origin, now: str
) -> int:
    """Log a watch and every related write; returns the diary entry id. The caller owns the transaction."""
    entry_id = _write_diary_entry(conn, film_id, req)
    library.add_seen_film(conn, film_id, "diary", now)
    if "abandoned" not in req.tags:
        library.remove_watched_from_playlists(conn, film_id)
    if isinstance(origin, FromSession):
        library.close_session(conn, origin.session_id, "finished", now, entry_id)
    library.finish_film_sessions(conn, film_id, now)
    return entry_id


def _write_diary_entry(conn: sqlite3.Connection, film_id: int, req: LogRequest) -> int:
    previous = library.latest_diary_entry(conn, film_id) if req.rewatch else None
    if previous is not None:
        library.update_diary_entry(conn, previous["id"], req)
        return previous["id"]
    return library.insert_diary_entry(conn, film_id, req, "app")
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `uv run pytest -q tests/test_watch.py`
Expected: 6 passed (the parametrized test counts twice).

- [ ] **Step 6: Commit**

```bash
git add src/tvhub/library.py src/tvhub/watch.py tests/test_watch.py
git commit -m "feat: add watch.record_watch with full per-origin post-conditions (#206)"
```

---

### Task 2: `Hub.log` and `Hub.log_film` use `record_watch`; delete `close_unfinished_sessions`

**Files:**
- Modify: `src/tvhub/core.py` (imports near line 16; `log`/`log_film` at lines 608-626)
- Modify: `src/tvhub/library.py` (delete `close_unfinished_sessions`, lines 735-745)
- Modify: `tests/test_core.py` (lines 660-690)
- Modify: `tests/test_library.py` (delete the two tests at lines 230-249)

**Interfaces:**
- Consumes: `watch.FromSession(session_id)`, `watch.Manual()`, `watch.record_watch(conn, film_id, req, origin, now)` from Task 1.
- Produces: `Hub.log(session_id: int, req: LogRequest) -> dict` and `Hub.log_film(film_id: int, req: LogRequest) -> dict` keep their signatures and return `library.log_result(conn, entry_id)`.

- [ ] **Step 1: Update the log tests in `tests/test_core.py`**

Replace the two existing tests (lines 660-690) with:

```python
def test_log_saves_to_diary_and_finishes_session(env) -> None:
    hub, _, runner, _ = env
    fid = film_id(hub)
    session_id, _ = hub.play(fid, "tubi", "open")
    calls_before = len(runner.calls)
    result = hub.log(session_id, LogRequest(date(2026, 12, 16), rating=4.0, liked=True))
    assert result["lb_sync_state"] == "pending"
    assert set(result) == {"diary_entry_id", "lb_sync_state"}
    assert runner.calls[calls_before:] == []
    assert hub.letterboxd_status()["counts"]["pending"] == 1
    s = hub.session(session_id)
    assert (s["status"], s["diary_entry_id"]) == ("finished", result["diary_entry_id"])
    with hub.database.connect() as conn:
        seen = conn.execute("SELECT source FROM seen_film WHERE film_id = ?", (fid,)).fetchone()
    assert seen["source"] == "diary"
    with pytest.raises(Conflict):
        hub.log(session_id, LogRequest(date(2026, 12, 16)))


def test_log_closes_earlier_unfinished_sessions(env) -> None:
    hub, *_ = env
    fid = film_id(hub)
    # A film left unfinished, then played again and finished.
    earlier, _ = hub.play(fid, "tubi", "open")
    hub.close(earlier, "unfinished")
    later, _ = hub.play(fid, "tubi", "open")
    result = hub.log(later, LogRequest(date(2026, 12, 16)))
    assert hub.session(earlier)["status"] == "finished"
    assert hub.session(earlier)["diary_entry_id"] is None  # one entry, only on the logged session
    assert hub.session(later)["diary_entry_id"] == result["diary_entry_id"]
    assert hub.current_sessions()["continue_watching"] == []
    assert len(hub.diary()["items"]) == 1


def test_log_finishes_other_playing_session_of_the_same_film(env) -> None:
    hub, *_ = env
    fid = film_id(hub)
    target, _ = hub.play(fid, "tubi", "open")
    other, _ = hub.play(fid, "tubi", "open")
    hub.log(target, LogRequest(date(2026, 12, 16)))
    assert hub.session(other)["status"] == "finished"
    assert hub.session(other)["diary_entry_id"] is None
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest -q tests/test_core.py -k "test_log_"`
Expected: `test_log_saves_to_diary_and_finishes_session` fails on the `seen["source"]` lookup (`NoneType` has no attribute `__getitem__`), `test_log_finishes_other_playing_session_of_the_same_film` fails asserting `"finished" == "playing"`.

- [ ] **Step 3: Route `Hub.log` and `Hub.log_film` through `record_watch`**

In `src/tvhub/core.py`, change the import line `from . import library` to:

```python
from . import library, watch
```

Replace `Hub.log` and `Hub.log_film` (lines 608-626) with:

```python
    def log(self, session_id: int, req: LogRequest) -> dict:
        with self._db() as conn:
            session = self._open_session(conn, session_id)
            entry_id = watch.record_watch(
                conn, session["film_id"], req, watch.FromSession(session_id), self.now()
            )
            return library.log_result(conn, entry_id)

    def log_film(self, film_id: int, req: LogRequest) -> dict:
        with self._db() as conn:
            if library.get_film(conn, film_id) is None:
                raise NotFound(f"film {film_id}")
            entry_id = watch.record_watch(conn, film_id, req, watch.Manual(), self.now())
            return library.log_result(conn, entry_id)
```

- [ ] **Step 4: Delete the dead `close_unfinished_sessions`**

In `src/tvhub/library.py`, delete the `close_unfinished_sessions` function (lines 735-745).
In `tests/test_library.py`, delete `test_close_unfinished_sessions` and `test_close_unfinished_sessions_without_exception_closes_all` (lines 230-249).

- [ ] **Step 5: Run the tests to verify they pass**

Run: `uv run pytest -q tests/test_core.py tests/test_library.py tests/test_api.py`
Expected: all pass. (`test_log_film_*` in `tests/test_api.py` already expects the seen mark and finished sessions.)

Also verify there are no remaining callers:

Run: `rg "close_unfinished_sessions" src tests`
Expected: no matches.

- [ ] **Step 6: Commit**

```bash
git add src/tvhub/core.py src/tvhub/library.py tests/test_core.py tests/test_library.py
git commit -m "refactor: Hub.log and Hub.log_film use watch.record_watch; drop close_unfinished_sessions (#206)"
```

---

### Task 3: `Hub.answer_seen`, remove `seen_session.answer`, CLI uses the hub

**Files:**
- Modify: `src/tvhub/core.py` (import line; add `answer_seen` after `log_film`)
- Modify: `src/tvhub/seen_session.py` (remove `answer` and `_film`)
- Modify: `src/tvhub/cli/films.py` (lines 1-15 imports; `_answer` at lines 88-102)
- Test: `tests/test_seen_session.py`

**Interfaces:**
- Consumes: `watch.SeenAnswer()`, `watch.record_watch(...)` from Task 1; `seen_session.STATUSES`, `seen_session.WANT_PLAYLIST`; `library.WATCHLIST`, `library.get_film_by_tmdb`, `library.find_or_create_film`, `library.update_film_details`, `library.add_seen_film`, `library.local_playlist_id`, `library.add_playlist_entry`, `library.record_session_answer`.
- Produces: `Hub.answer_seen(tmdb_id: int, status: str, *, rating: float | None = None, review: str | None = None, liked: bool = False) -> dict` returning `{"film_id": int, "title": str, "status": str, "diary_entry_id": int | None}`.

- [ ] **Step 1: Rewrite the answer tests in `tests/test_seen_session.py`**

Replace everything from the imports at the top of the file through the end of `test_unknown_status_is_rejected` (imports, fixtures, `make_tmdb`, `answer_row`, `diary_rows`, `seen_rows`, and every answer test) with:

```python
import json
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from hubs import build_hub
from stub_tmdb import StubTmdb
from tvhub import db, library, seen_session, wiring
from tvhub.cli import main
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


def make_hub(tmp_path: Path, tmdb: StubTmdb | None = None):
    return build_hub(tmp_path / "t.db", tmdb=tmdb if tmdb is not None else make_tmdb(), now=lambda: NOW_ISO)


@pytest.fixture
def conn(tmp_path: Path):
    c = db.connect(tmp_path / "t.db")
    yield c
    c.close()


def answer_row(conn, film_id: int):
    return conn.execute("SELECT * FROM seen_session_answer WHERE film_id = ?", (film_id,)).fetchone()


def diary_rows(conn):
    return conn.execute("SELECT * FROM diary_entry ORDER BY id").fetchall()


def seen_rows(conn) -> list[tuple]:
    return [tuple(r) for r in conn.execute("SELECT film_id, source, added_at FROM seen_film ORDER BY film_id")]


def test_film_row_gets_details_from_tmdb(tmp_path: Path) -> None:
    hub = make_hub(tmp_path)
    out = hub.answer_seen(101, "not_seen")
    with hub.database.connect() as conn:
        film = library.get_film(conn, out["film_id"])
        assert (film["title"], film["year"], film["poster_url"]) == (
            "Casino", 1995, "https://img/casino.jpg"
        )
        assert film["tmdb_id"] == 101
        assert out == {"film_id": film["id"], "title": "Casino", "status": "not_seen", "diary_entry_id": None}


def test_seen_with_rating_review_and_liked_adds_diary_entry(tmp_path: Path) -> None:
    hub = make_hub(tmp_path)
    out = hub.answer_seen(101, "seen", rating=4.5, review="Great", liked=True)
    with hub.database.connect() as conn:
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
        assert seen_rows(conn) == [(out["film_id"], "diary", NOW_ISO)]
        answer = answer_row(conn, out["film_id"])
        assert (answer["status"], answer["answered_at"]) == ("seen", NOW_ISO)


def test_seen_answer_finishes_the_films_sessions(tmp_path: Path) -> None:
    hub = make_hub(tmp_path)
    with hub.database.connect() as conn:
        film_id = library.find_or_create_film(conn, title="Casino", year=1995, tmdb_id=101)
        playing = library.create_session(conn, film_id, "tubi", "open", NOW_ISO)
        unfinished = library.create_session(conn, film_id, "tubi", "open", NOW_ISO)
        library.close_session(conn, unfinished, "unfinished", NOW_ISO)
    hub.answer_seen(101, "seen", rating=4.0)
    with hub.database.connect() as conn:
        assert library.get_session(conn, playing)["status"] == "finished"
        assert library.get_session(conn, unfinished)["status"] == "finished"


def test_abandoned_without_rating_adds_dated_diary_entry_with_tag(tmp_path: Path) -> None:
    hub = make_hub(tmp_path)
    out = hub.answer_seen(101, "abandoned")
    with hub.database.connect() as conn:
        entries = diary_rows(conn)
        assert len(entries) == 1
        entry = entries[0]
        assert out["diary_entry_id"] == entry["id"]
        assert entry["watched_date"] == "2026-12-19"
        assert entry["rating"] is None
        assert entry["tags"] == "abandoned"
        assert entry["origin"] == "app"
        assert entry["lb_sync_state"] == "pending"
        assert seen_rows(conn) == [(out["film_id"], "diary", NOW_ISO)]
        assert answer_row(conn, out["film_id"])["status"] == "abandoned"


def test_seen_without_rating_is_rejected_and_writes_nothing(tmp_path: Path) -> None:
    hub = make_hub(tmp_path)
    with pytest.raises(ValueError):
        hub.answer_seen(101, "seen")
    with hub.database.connect() as conn:
        assert diary_rows(conn) == []
        assert conn.execute("SELECT COUNT(*) FROM film").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM seen_session_answer").fetchone()[0] == 0


def test_vague_marks_seen_film_source_session_without_diary_entry(tmp_path: Path) -> None:
    hub = make_hub(tmp_path)
    out = hub.answer_seen(101, "vague")
    with hub.database.connect() as conn:
        assert out["diary_entry_id"] is None
        assert diary_rows(conn) == []
        assert seen_rows(conn) == [(out["film_id"], "session", NOW_ISO)]
        assert answer_row(conn, out["film_id"])["status"] == "vague"


def test_not_seen_writes_only_the_answer_row(tmp_path: Path) -> None:
    hub = make_hub(tmp_path)
    out = hub.answer_seen(101, "not_seen")
    with hub.database.connect() as conn:
        assert out["diary_entry_id"] is None
        assert diary_rows(conn) == []
        assert seen_rows(conn) == []
        wl = library.local_playlist_id(conn, library.WATCHLIST)
        assert library.playlist_entries(conn, wl) == []
        assert [tuple(r) for r in conn.execute("SELECT film_id, status, answered_at FROM seen_session_answer")] == [
            (out["film_id"], "not_seen", NOW_ISO)
        ]


def test_want_adds_to_local_playlist_and_reuses_it(tmp_path: Path) -> None:
    hub = make_hub(tmp_path)
    first = hub.answer_seen(101, "want")
    second = hub.answer_seen(102, "want")
    assert first["film_id"] != second["film_id"]
    with hub.database.connect() as conn:
        playlists = library.list_playlists(conn)
        assert [(p["name"], p["source"]) for p in playlists] == [(library.WATCHLIST, "local")]
        entries = library.playlist_entries(conn, playlists[0]["id"])
        assert [e["tmdb_id"] for e in entries] == [101, 102]
        assert answer_row(conn, first["film_id"])["status"] == "want"
        assert answer_row(conn, second["film_id"])["status"] == "want"


def test_seen_answer_removes_from_watchlist(tmp_path: Path) -> None:
    hub = make_hub(tmp_path)
    hub.answer_seen(101, "want")
    hub.answer_seen(101, "seen", rating=4.0)
    with hub.database.connect() as conn:
        wl = library.local_playlist_id(conn, library.WATCHLIST)
        assert library.playlist_entries(conn, wl) == []


def test_unknown_status_is_rejected(tmp_path: Path) -> None:
    hub = make_hub(tmp_path)
    with pytest.raises(ValueError):
        hub.answer_seen(101, "bogus")
    with hub.database.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM film").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM seen_session_answer").fetchone()[0] == 0
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest -q tests/test_seen_session.py -k "not candidates and not cli"`
Expected: `AttributeError: 'Hub' object has no attribute 'answer_seen'` for every test.

- [ ] **Step 3: Add `Hub.answer_seen`**

In `src/tvhub/core.py`, change the import line `from . import library` to:

```python
from . import library, seen_session, watch
```

and change the datetime import to:

```python
from datetime import date, datetime, timedelta, timezone
```

Directly after `log_film`, add:

```python
    def answer_seen(
        self, tmdb_id: int, status: str, *, rating: float | None = None,
        review: str | None = None, liked: bool = False,
    ) -> dict:
        if status not in seen_session.STATUSES:
            raise ValueError(f"unknown answer: {status!r}")
        if status == "seen" and rating is None:
            raise ValueError("a seen answer requires a rating")
        now = self.now()
        with self._db() as conn:
            row = library.get_film_by_tmdb(conn, tmdb_id)
            if row is not None:
                film_id, title = row["id"], row["title"]
            else:
                details = self.tmdb.details(tmdb_id)
                film_id = library.find_or_create_film(
                    conn, title=details.title, year=details.year, tmdb_id=tmdb_id
                )
                library.update_film_details(conn, film_id, details, now)
                title = details.title
            diary_entry_id = None
            if status in ("seen", "abandoned"):
                tags = ("abandoned",) if status == "abandoned" else ()
                req = LogRequest(
                    watched_date=date.fromisoformat(now[:10]),
                    rating=rating,
                    review=review,
                    liked=liked,
                    tags=tags,
                )
                diary_entry_id = watch.record_watch(conn, film_id, req, watch.SeenAnswer(), now)
            elif status == "vague":
                library.add_seen_film(conn, film_id, "session", now)
            elif status == "want":
                playlist_id = library.local_playlist_id(conn, library.WATCHLIST)
                library.add_playlist_entry(conn, playlist_id, film_id, now)
            library.record_session_answer(conn, film_id, status, now)
            return {
                "film_id": film_id,
                "title": title,
                "status": status,
                "diary_entry_id": diary_entry_id,
            }
```

- [ ] **Step 4: Remove `answer` and `_film` from `seen_session.py`**

In `src/tvhub/seen_session.py`, delete `_film` (lines 20-28) and `answer` (lines 31-69). Delete the `from .models import LogRequest` import. Keep `STATUSES`, `WANT_PLAYLIST`, `CANDIDATE_MIN_VOTES`, `DISCOVER_PAGES`, `candidates`, `_discover`, and the `sqlite3`, `datetime`, `typing`, `library`, `pools`, `text`, `tmdb` imports they use.

- [ ] **Step 5: Point the CLI at the hub**

In `src/tvhub/cli/films.py`, replace `_answer` with:

```python
def _answer(config: Config, args: argparse.Namespace) -> None:
    rating = check_rating(args.rating)
    hub = wiring.hub(config, sandbox=args.sandbox)
    result = hub.answer_seen(
        args.tmdb_id, args.status, rating=rating, review=args.review, liked=args.liked,
    )
    if result["status"] == "want":
        result["playlist"] = seen_session.WANT_PLAYLIST
    _print_json(result)
```

Delete the `from datetime import datetime` import in `cli/films.py` if nothing else in the file uses it.

- [ ] **Step 6: Update the candidates tests that seed via `seen_session.answer`**

In `tests/test_seen_session.py`, replace `movie` and the four candidate tests that seed through answers (`test_excluded_film_ids_skips_both_want_and_not_seen`, `test_candidates_excludes_known_films_and_respects_limit`, `test_candidates_without_theme_uses_the_pool_from_five_star_seeds`, `test_candidates_without_theme_raises_when_tmdb_is_down`) with the block below. Leave the other candidate tests (`test_candidates_discover_*`, `test_candidates_person_*`, `test_candidates_unknown_genre_*`) and all CLI tests in place:

```python
def movie(tmdb: StubTmdb, tmdb_id: int, title: str, year: int, director: str, genres: tuple[str, ...]) -> None:
    tmdb.movies[tmdb_id] = TmdbDetails(tmdb_id, title, year, 100, director, None, genres=genres)


def test_excluded_film_ids_skips_both_want_and_not_seen(tmp_path: Path) -> None:
    hub = make_hub(tmp_path)
    not_seen = hub.answer_seen(101, "not_seen")
    want = hub.answer_seen(102, "want")
    with hub.database.connect() as conn:
        tmdb_ids, titles = library.excluded_film_ids(conn, include_recommendation_exclusions_after=NOW_ISO)
    assert want["film_id"] != not_seen["film_id"]
    assert 102 not in tmdb_ids and "goodfellas" not in titles
    assert 101 not in tmdb_ids and "casino" not in titles


def test_candidates_excludes_known_films_and_respects_limit(tmp_path: Path) -> None:
    tmdb = make_tmdb()
    for fid in (201, 202, 203, 204, 501, 502, 503, 504):
        movie(tmdb, fid, f"Film {fid}", 1980, "Dir", ("Horror",))
    hub = make_hub(tmp_path, tmdb)
    # diary
    in_diary = hub.answer_seen(201, "seen", rating=4.0)
    # seen_film
    in_seen = hub.answer_seen(202, "vague")
    # any session answer
    answered = hub.answer_seen(203, "not_seen")
    # Watchlist entry (even without an answer row, e.g. a legacy entry)
    want = hub.answer_seen(204, "want")
    with hub.database.connect() as conn:
        conn.execute("DELETE FROM seen_session_answer WHERE film_id = ?", (want["film_id"],))
    tmdb.discover_results = [
        TmdbMovie(fid, f"Film {fid}", 1980, 7.0, 5000) for fid in (201, 202, 203, 204, 501, 502, 503, 504)
    ]
    assert in_diary["film_id"] and in_seen["film_id"] and answered["film_id"]
    with hub.database.connect() as conn:
        out = seen_session.candidates(conn, tmdb, genre="horror", decade=1980, limit=2)
    assert [c["tmdb_id"] for c in out] == [501, 502]


def test_candidates_without_theme_uses_the_pool_from_five_star_seeds(tmp_path: Path) -> None:
    tmdb = make_tmdb()
    movie(tmdb, 101, "Casino", 1995, "Martin Scorsese", ("Drama", "Crime"))
    movie(tmdb, 500, "Pool Film", 2001, "Some Director", ("Drama",))
    hub = make_hub(tmp_path, tmdb)
    seed = hub.answer_seen(101, "seen", rating=5.0)
    assert seed["film_id"]
    tmdb.recs[101] = [TmdbMovie(500, "Pool Film", 2001, 8.0, 6000)]
    tmdb.top = []
    with hub.database.connect() as conn:
        out = seen_session.candidates(conn, tmdb)
    assert out == [{
        "tmdb_id": 500, "title": "Pool Film", "year": 2001,
        "director": "Some Director", "genres": ["Drama"],
    }]
    assert "recommendations" in tmdb.calls


def test_candidates_without_theme_raises_when_tmdb_is_down(tmp_path: Path) -> None:
    tmdb = make_tmdb()
    movie(tmdb, 101, "Casino", 1995, "Martin Scorsese", ("Drama", "Crime"))
    hub = make_hub(tmp_path, tmdb)
    hub.answer_seen(101, "seen", rating=5.0)
    tmdb.fail = True
    with pytest.raises(TmdbError):
        with hub.database.connect() as conn:
            seen_session.candidates(conn, tmdb)
```

Keep the existing `conn`-fixture tests (`test_record_session_answer_upserts`, `test_local_playlist_id_finds_or_creates`, `test_candidates_discover_passes_genre_decade_and_fills_details`, `test_candidates_person_resolves_id_then_discovers`, `test_candidates_unknown_genre_lists_valid_names`) and the CLI tests unchanged.

- [ ] **Step 7: Run the tests to verify they pass**

Run: `uv run pytest -q tests/test_seen_session.py`
Expected: all pass, including the CLI answer tests (`run_cli` patches `wiring.tmdb`, which `wiring.hub` still calls).

Also check there are no stale callers:

Run: `rg "seen_session\.answer|seen_session" src`
Expected: only `core.py` (import) and `cli/films.py` (`_seen_candidates` and `WANT_PLAYLIST`).

- [ ] **Step 8: Commit**

```bash
git add src/tvhub/core.py src/tvhub/seen_session.py src/tvhub/cli/films.py tests/test_seen_session.py
git commit -m "feat: Hub.answer_seen records watched answers through watch.record_watch (#206)"
```

---

### Task 4: Final verification

**Files:** none (verification only).

- [ ] **Step 1: Run every test file touched by the change**

Run: `uv run pytest -q tests/test_watch.py tests/test_seen_session.py tests/test_core.py tests/test_library.py tests/test_api.py tests/test_cli_manage.py tests/test_recommend.py tests/test_recommend_api.py`
Expected: all pass; `recommend.feedback` tests stay green (it still calls `library.add_diary_entry`).

- [ ] **Step 2: Confirm the issue's four-row table**

Run: `rg "add_seen_film|finish_film_sessions|close_session|add_diary_entry" src/tvhub`
Expected: `core.py` has no watch writes outside `answer_seen`'s `vague` branch; `record_watch` is the only place `finish_film_sessions` is called; `recommend.py` still calls `add_diary_entry`; `seen_session.py` has none.
