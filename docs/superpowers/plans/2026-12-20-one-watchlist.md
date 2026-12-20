# One Watchlist (#110) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Merge `À voir` and `From seen sessions` into `Watchlist`, drop films once watched, and mirror `Watchlist` to the Letterboxd watchlist with tvhub as the golden source.

**Architecture:** A schema v2 migration in `db.py` merges the playlists once. `library.add_diary_entry` removes watched films from `remove_when_watched` playlists, so every logging path gets it. `LetterboxdSync.run` gains a watchlist mirror after the diary drain: read the live watchlist (HTML pages), diff by slug, push `lbd web watchlist add|remove`.

**Tech Stack:** Python 3, sqlite3 / libsql, pytest, `lbd` CLI (subprocess).

**Spec:** `docs/superpowers/specs/2026-12-20-one-watchlist-design.md`

## Global Constraints

- The playlist name is exactly `Watchlist`; constant `library.WATCHLIST = "Watchlist"`.
- tvhub DB is the golden source: the mirror removes from Letterboxd any film not in tvhub's `Watchlist`.
- Only `lbsync.py` writes to Letterboxd; `letterboxd.py` stays subprocess-only.
- The mirror runs only where `letterboxd_sync` is enabled (inside `LetterboxdSync`).
- `abandoned`, `vague`, `not_seen`, `want` are not "watched"; diary entries tagged `abandoned` do not remove films.
- Backend tests: `uv run pytest <file>`; never run the whole suite mid-task.

## File map

| File | Change |
|---|---|
| `src/tvhub/db.py` | `SCHEMA_VERSION = 2`, version loop in `init_schema`, `migrate_v2` |
| `src/tvhub/library.py` | `WATCHLIST`, `remove_watched_from_playlists`, call from `add_diary_entry`, `watchlist_films` |
| `src/tvhub/seen_session.py` | `WANT_PLAYLIST` → `library.WATCHLIST` |
| `src/tvhub/letterboxd.py` | `parse_watchlist_html`, `watchlist`, `watchlist_add`, `watchlist_remove` |
| `src/tvhub/lbsync.py` | `WatchlistReport`, `mirror_watchlist`, called from `run` |
| `src/tvhub/core.py`, `src/tvhub/api.py`, `src/tvhub/cli/letterboxd.py` | report the watchlist result; quiet sync after playlist add/remove |
| `tests/test_migration.py`, `tests/test_library.py`, `tests/test_seen_session.py`, `tests/test_letterboxd.py`, `tests/test_lbsync.py`, `tests/test_core.py` | tests |

---

### Task 1: Schema v2 migration

**Files:**
- Modify: `src/tvhub/db.py` (`SCHEMA_VERSION`, `_migration_applied`, `init_schema`; add `migrate_v2`)
- Modify: `src/tvhub/library.py` (add `WATCHLIST` constant near the top)
- Test: `tests/test_migration.py`

**Interfaces:**
- Produces: `library.WATCHLIST: str = "Watchlist"`; `db.SCHEMA_VERSION == 2`; `db.migrate_v2(conn) -> None`. After `db.connect`, exactly one playlist `Watchlist` exists with `source='local'`, `remove_when_watched=1`.

- [ ] **Step 1: Write the failing tests** (append to `tests/test_migration.py`; update `test_fresh_database_gets_current_schema` to expect version `2`)

```python
def v1_db(path: Path) -> sqlite3.Connection:
    """A v1 database: current schema, version row 1, the three to-watch playlists."""
    conn = db.connect(path)
    conn.execute("UPDATE schema_version SET version = 1")
    conn.execute("DELETE FROM playlist")
    films = {}
    for name in ("a", "b", "c", "d", "e", "f"):
        films[name] = conn.execute(
            "INSERT INTO film (title, fetched_at) VALUES (?, ?)", (name, STUB)
        ).lastrowid
    conn.execute("INSERT INTO playlist (id, name, source, source_url) VALUES (1, 'Watchlist', 'letterboxd', 'https://letterboxd.com/u/watchlist/')")
    conn.execute("INSERT INTO playlist (id, name, source, source_url) VALUES (2, 'À voir', 'letterboxd', 'https://boxd.it/x')")
    conn.execute("INSERT INTO playlist (id, name, source) VALUES (6, 'From seen sessions', 'local')")
    conn.execute("INSERT INTO playlist (id, name, source) VALUES (7, 'Other', 'local')")
    rows = [
        (1, films["a"], 0),
        (2, films["b"], 0), (2, films["a"], 1), (2, films["c"], 2), (2, films["d"], 3),
        (6, films["e"], 0), (6, films["b"], 1),
        (7, films["f"], 0),
    ]
    conn.executemany(
        "INSERT INTO playlist_entry (playlist_id, film_id, position, added_at) VALUES (?, ?, ?, ?)",
        [(p, f, pos, STUB) for p, f, pos in rows],
    )
    conn.execute("INSERT INTO diary_entry (film_id, watched_date, origin) VALUES (?, '2026-01-01', 'app')", (films["c"],))
    conn.execute("INSERT INTO seen_session_answer (film_id, status, answered_at) VALUES (?, 'seen', ?)", (films["d"],))
    conn.commit()
    conn.close()
    db._schema_ready.clear()
    return films


def titles(conn, name: str) -> list[str]:
    return [r[0] for r in conn.execute(
        """SELECT f.title FROM playlist_entry e JOIN film f ON f.id = e.film_id
           JOIN playlist p ON p.id = e.playlist_id WHERE p.name = ? ORDER BY e.position""", (name,))]


def test_v2_merges_to_watch_lists(tmp_path: Path) -> None:
    v1_db(tmp_path / "t.db")
    conn = db.connect(tmp_path / "t.db")
    assert titles(conn, "Watchlist") == ["a", "b", "e"]
    assert [r[0] for r in conn.execute("SELECT name FROM playlist ORDER BY id")] == ["Watchlist", "Other"]
    assert titles(conn, "Other") == ["f"]
    wl = conn.execute("SELECT * FROM playlist WHERE name = 'Watchlist'").fetchone()
    assert (wl["source"], wl["source_url"], wl["remove_when_watched"]) == ("local", None, 1)
    positions = [r[0] for r in conn.execute(
        "SELECT position FROM playlist_entry WHERE playlist_id = ? ORDER BY position", (wl["id"],))]
    assert positions == [0, 1, 2]
    assert conn.execute("SELECT version FROM schema_version").fetchone()[0] == 2
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_v2_is_idempotent(tmp_path: Path) -> None:
    v1_db(tmp_path / "t.db")
    db.connect(tmp_path / "t.db").close()
    db._schema_ready.clear()
    conn = db.connect(tmp_path / "t.db")
    assert titles(conn, "Watchlist") == ["a", "b", "e"]


def test_v2_creates_watchlist_when_missing(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "new.db")
    rows = conn.execute("SELECT name, source, remove_when_watched FROM playlist").fetchall()
    assert [tuple(r) for r in rows] == [("Watchlist", "local", 1)]
```

Also extend `test_migrates_legacy_database` with `assert conn.execute("SELECT version FROM schema_version").fetchone()[0] == 2` if it asserts the version.

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_migration.py -v`
Expected: new tests FAIL (version is 1, `À voir` still present).

- [ ] **Step 3: Implement**

In `src/tvhub/library.py`, near the other module constants:

```python
WATCHLIST = "Watchlist"
```

In `src/tvhub/db.py`:

```python
SCHEMA_VERSION = 2
_MERGED_INTO_WATCHLIST = ("À voir", "From seen sessions")
```

`_migration_applied` checks the v1 shape only; replace `row[0] != SCHEMA_VERSION` with `row[0] < 1`.

Add:

```python
def migrate_v2(conn: Any) -> None:
    """Merge the to-watch playlists into Watchlist; Watchlist becomes local and drops watched films."""
    from .library import WATCHLIST  # library imports db; keep the import local

    row = conn.execute("SELECT id FROM playlist WHERE name = ? ORDER BY id LIMIT 1", (WATCHLIST,)).fetchone()
    target = row[0] if row else conn.execute(
        "INSERT INTO playlist (name, source) VALUES (?, 'local')", (WATCHLIST,)
    ).lastrowid
    watched = """SELECT film_id FROM diary_entry WHERE lb_sync_state != 'deleted'
                 UNION SELECT film_id FROM seen_film
                 UNION SELECT film_id FROM seen_session_answer WHERE status = 'seen'"""
    sources = [target] + [
        r[0] for name in _MERGED_INTO_WATCHLIST
        for r in conn.execute("SELECT id FROM playlist WHERE name = ? AND id != ? ORDER BY id", (name, target))
    ]
    order: list[tuple[int, str]] = []
    seen: set[int] = set()
    for pid in sources:
        for film_id, added_at in conn.execute(
            f"""SELECT film_id, added_at FROM playlist_entry WHERE playlist_id = ?
                AND film_id NOT IN ({watched}) ORDER BY position, rowid""", (pid,)
        ).fetchall():
            if film_id not in seen:
                seen.add(film_id)
                order.append((film_id, added_at))
    old = sources[1:]
    conn.execute("DELETE FROM playlist_entry WHERE playlist_id = ?", (target,))
    for pid in old:
        conn.execute("DELETE FROM playlist_entry WHERE playlist_id = ?", (pid,))
        conn.execute("DELETE FROM playlist WHERE id = ?", (pid,))
    conn.executemany(
        "INSERT INTO playlist_entry (playlist_id, film_id, position, added_at) VALUES (?, ?, ?, ?)",
        [(target, film_id, i, added_at) for i, (film_id, added_at) in enumerate(order)],
    )
    conn.execute(
        "UPDATE playlist SET source = 'local', source_url = NULL, remove_when_watched = 1 WHERE id = ?", (target,)
    )
    conn.execute("UPDATE schema_version SET version = 2")
```

Replace `init_schema`:

```python
def init_schema(conn: Any) -> None:
    if _table_exists(conn, "film") and not _table_exists(conn, "schema_version"):
        migrate_v1(conn)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    conn.execute("INSERT INTO schema_version (version) SELECT 1 WHERE NOT EXISTS (SELECT 1 FROM schema_version)")
    if conn.execute("SELECT version FROM schema_version").fetchone()[0] < 2:
        migrate_v2(conn)
    conn.commit()
```

Check `playlist_entry.added_at` is `NOT NULL` in `SCHEMA`; the copied value is reused, so no change needed.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/test_migration.py tests/test_db.py -v`
Expected: PASS (test_db runs sqlite and local libsql).

- [ ] **Step 5: Commit** — `feat(db): schema v2 merges to-watch playlists into Watchlist (#110)`

---

### Task 2: Seen sessions use Watchlist; watched films leave it

**Files:**
- Modify: `src/tvhub/library.py` (`add_diary_entry`, new `remove_watched_from_playlists`)
- Modify: `src/tvhub/seen_session.py:14` and `_excluded`
- Test: `tests/test_library.py`, `tests/test_seen_session.py` (update the `"From seen sessions"` assertions at lines ~120, 143-147, 176, 262, 268 to `"Watchlist"`)

**Interfaces:**
- Consumes: `library.WATCHLIST`, the v2 `Watchlist` row from Task 1.
- Produces: `library.remove_watched_from_playlists(conn, film_id) -> int` (rows removed). `seen_session.WANT_PLAYLIST == library.WATCHLIST`.

- [ ] **Step 1: Write the failing tests**

`tests/test_library.py`:

```python
def test_diary_entry_removes_film_from_watchlist(tmp_path) -> None:
    conn = db.connect(tmp_path / "t.db")
    film = library.find_or_create_film(conn, title="Alien", year=1979, tmdb_id=348)
    wl = library.local_playlist_id(conn, library.WATCHLIST)
    other = library.local_playlist_id(conn, "Other")
    library.add_playlist_entry(conn, wl, film, NOW)
    library.add_playlist_entry(conn, other, film, NOW)
    library.add_diary_entry(conn, film, LogRequest(date(2026, 12, 1)), "app")
    assert [r["id"] for r in library.playlist_entries(conn, wl)] == []
    assert [r["id"] for r in library.playlist_entries(conn, other)] == [film]


def test_abandoned_entry_keeps_film_in_watchlist(tmp_path) -> None:
    conn = db.connect(tmp_path / "t.db")
    film = library.find_or_create_film(conn, title="Alien", year=1979, tmdb_id=348)
    wl = library.local_playlist_id(conn, library.WATCHLIST)
    library.add_playlist_entry(conn, wl, film, NOW)
    library.add_diary_entry(conn, film, LogRequest(date(2026, 12, 1), tags=("abandoned",)), "app")
    assert [r["id"] for r in library.playlist_entries(conn, wl)] == [film]
```

(Use the file's existing `NOW`/imports; add `from datetime import date` and `LogRequest` if missing.)

`tests/test_seen_session.py`: change the want-playlist assertions to `library.WATCHLIST`, and add:

```python
def test_seen_answer_removes_from_watchlist(...):  # reuse the module's tmdb stub fixture
    seen_session.answer(conn, tmdb, 348, "want", now=NOW_DT)
    seen_session.answer(conn, tmdb, 348, "seen", rating=4.0, now=NOW_DT)
    wl = library.local_playlist_id(conn, library.WATCHLIST)
    assert library.playlist_entries(conn, wl) == []
```

Match the fixture names already used in `tests/test_seen_session.py` (read its top before writing).

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_library.py tests/test_seen_session.py -v`
Expected: FAIL.

- [ ] **Step 3: Implement**

`src/tvhub/library.py`:

```python
def remove_watched_from_playlists(conn: sqlite3.Connection, film_id: int) -> int:
    """Take a watched film out of every playlist that drops watched films."""
    ids = [r["id"] for r in conn.execute(
        """SELECT p.id FROM playlist p JOIN playlist_entry e ON e.playlist_id = p.id
           WHERE p.remove_when_watched = 1 AND e.film_id = ?""", (film_id,))]
    return sum(remove_playlist_entry(conn, pid, film_id) for pid in ids)
```

In `add_diary_entry`, after the insert and before `return`:

```python
    if "abandoned" not in req.tags:
        remove_watched_from_playlists(conn, film_id)
```

`src/tvhub/seen_session.py`: `WANT_PLAYLIST = library.WATCHLIST`. `_excluded` is unchanged in shape (it already reads the local playlist named `WANT_PLAYLIST`).

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/test_library.py tests/test_seen_session.py tests/test_core.py tests/test_recommend.py -v`
Expected: PASS (core and recommend also call `add_diary_entry`).

- [ ] **Step 5: Commit** — `feat: seen sessions use Watchlist; watched films leave it (#110)`

---

### Task 3: Letterboxd watchlist wrapper

**Files:**
- Modify: `src/tvhub/letterboxd.py`
- Create: `tests/fixtures/lb_watchlist_page.html` (trimmed real page)
- Test: `tests/test_letterboxd.py`

**Interfaces:**
- Produces:
  - `parse_watchlist_html(page: str) -> list[str]` — slugs in page order.
  - `Letterboxd.watchlist(username: str) -> list[str]` — all slugs, paging `/<username>/watchlist/page/<n>/` until a page has no slugs.
  - `Letterboxd.watchlist_add(slug: str) -> None`, `Letterboxd.watchlist_remove(slug: str) -> None` — run `["web", "watchlist", "add"|"remove", film_url(slug)]`; raise `LbdError` on failure (the runner already does).

Poster grids carry `data-item-slug="<slug>"` (checked on `/MatthieuG/films/` 2026-12-20).

- [ ] **Step 1: Record the fixture**

Run: `lbd web get /MatthieuG/films/ --format raw > tests/fixtures/lb_watchlist_page.html`, then trim it to the poster grid block (keep 3 `data-item-slug` items). The watchlist page uses the same grid; Task 5's runtime check confirms it against the real watchlist once it has films.

- [ ] **Step 2: Write the failing tests**

```python
def test_parse_watchlist_html_reads_slugs() -> None:
    page = (FIXTURES / "lb_watchlist_page.html").read_text(encoding="utf-8")
    slugs = parse_watchlist_html(page)
    assert len(slugs) == 3 and all(slugs)


class PagedRunner(FakeRunner):
    def __init__(self, pages: dict[str, str]) -> None:
        super().__init__()
        self.pages = pages

    def __call__(self, args: list[str]) -> str:
        self.calls.append(args)
        return self.pages.get(args[2], "")


def test_watchlist_pages_until_empty() -> None:
    item = '<div data-item-slug="{}"></div>'
    runner = PagedRunner({
        "/me/watchlist/page/1/": item.format("alien") + item.format("heat"),
        "/me/watchlist/page/2/": item.format("ran"),
        "/me/watchlist/page/3/": "<html>no films</html>",
    })
    assert Letterboxd(runner).watchlist("me") == ["alien", "heat", "ran"]
    assert len(runner.calls) == 3


def test_watchlist_add_and_remove_commands() -> None:
    runner = FakeRunner()
    lb = Letterboxd(runner)
    lb.watchlist_add("alien")
    lb.watchlist_remove("heat")
    assert runner.calls == [
        ["web", "watchlist", "add", film_url("alien")],
        ["web", "watchlist", "remove", film_url("heat")],
    ]
```

- [ ] **Step 3: Run to verify failure**

Run: `uv run pytest tests/test_letterboxd.py -v` — Expected: FAIL (ImportError).

- [ ] **Step 4: Implement** in `src/tvhub/letterboxd.py`

```python
_ITEM_SLUG_RE = re.compile(r'data-item-slug="([a-z0-9-]+)"')


def parse_watchlist_html(page: str) -> list[str]:
    return list(dict.fromkeys(_ITEM_SLUG_RE.findall(page)))
```

In `Letterboxd`:

```python
    def watchlist(self, username: str) -> list[str]:
        slugs: list[str] = []
        page = 1
        while True:
            found = parse_watchlist_html(self.web_get(f"/{username}/watchlist/page/{page}/"))
            if not found:
                return slugs
            slugs.extend(found)
            page += 1

    def watchlist_add(self, slug: str) -> None:
        self._run(["web", "watchlist", "add", film_url(slug)])

    def watchlist_remove(self, slug: str) -> None:
        self._run(["web", "watchlist", "remove", film_url(slug)])
```

- [ ] **Step 5: Run to verify pass**, then **commit** — `feat(letterboxd): read and edit the watchlist (#110)`

---

### Task 4: Watchlist mirror in the sync

**Files:**
- Modify: `src/tvhub/library.py` (add `watchlist_films`)
- Modify: `src/tvhub/lbsync.py` (`WatchlistReport`, `mirror_watchlist`, `SyncReport.watchlist`, call in `run`)
- Test: `tests/test_lbsync.py`

**Interfaces:**
- Consumes: `Letterboxd.watchlist/watchlist_add/watchlist_remove/username/slug_for_tmdb` (Task 3), `library.WATCHLIST`, `LetterboxdSync._slug(row)` (existing; needs `row["letterboxd_slug"]`, `row["tmdb_id"]`, `row["film_id"]`).
- Produces:

```python
@dataclass
class WatchlistReport:
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)   # (slug or film title, error)
    unsynced: list[str] = field(default_factory=list)              # titles with no Letterboxd film
    error: str | None = None                                       # live read failed; nothing pushed
```

`SyncReport.watchlist: WatchlistReport | None = None`; `library.watchlist_films(conn) -> list[sqlite3.Row]` with columns `film_id, title, tmdb_id, letterboxd_slug`.

- [ ] **Step 1: Write the failing tests** (extend `FakeLetterboxd` in `tests/test_lbsync.py`)

```python
# in FakeLetterboxd.__init__:
        self.remote: list[str] = []
        self.wl_calls: list[tuple[str, str]] = []
        self.wl_read_error = False
        self.wl_fail: set[str] = set()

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
```

```python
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
```

Note: the `setup` fixture logs Alien (tmdb 348) — it is not in `Watchlist`, so it does not affect the mirror. `Orphan` has no tmdb id, also not in the list.

- [ ] **Step 2: Run to verify failure** — `uv run pytest tests/test_lbsync.py -v`

- [ ] **Step 3: Implement**

`src/tvhub/library.py`:

```python
def watchlist_films(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        """SELECT f.id AS film_id, f.title, f.tmdb_id, f.letterboxd_slug
           FROM playlist_entry e JOIN playlist p ON p.id = e.playlist_id JOIN film f ON f.id = e.film_id
           WHERE p.source = 'local' AND p.name = ? ORDER BY e.position""",
        (WATCHLIST,),
    ).fetchall()
```

`src/tvhub/lbsync.py` (add `WatchlistReport` above, `watchlist` field on `SyncReport`):

```python
    def mirror_watchlist(self) -> WatchlistReport:
        report = WatchlistReport()
        with self.connect() as conn:
            films = library.watchlist_films(conn)
        desired: list[str] = []
        for row in films:
            try:
                desired.append(self._slug(row))
            except NotOnLetterboxd:
                report.unsynced.append(row["title"])
            except LbdMissing:
                raise
            except LbdError as e:
                report.failed.append((row["title"], str(e)))
        try:
            live = self.letterboxd.watchlist(self.letterboxd.username())
        except LbdMissing:
            raise
        except LbdError as e:
            report.error = str(e)
            return report
        live_set, desired_set = set(live), set(desired)
        # A transient lookup failure leaves a film out of `desired`; never remove on a partial picture.
        removals = [] if report.failed else [s for s in live if s not in desired_set]
        for slug, push, done in (
            *((s, self.letterboxd.watchlist_add, report.added) for s in desired if s not in live_set),
            *((s, self.letterboxd.watchlist_remove, report.removed) for s in removals),
        ):
            try:
                push(slug)
            except LbdMissing:
                raise
            except LbdError as e:
                report.failed.append((slug, str(e)))
                continue
            done.append(slug)
        return report
```

The `removals` guard above covers a transient slug-lookup failure (not `NotOnLetterboxd`): that film's slug is missing from `desired`, so the run pushes adds only. Test it:

```python
def test_mirror_skips_removals_when_a_lookup_failed(setup, monkeypatch) -> None:
    connect, lb, sync, _ = setup
    watch(connect, ("Heat", 949, None))
    monkeypatch.setattr(lb, "slug_for_tmdb", lambda _id: (_ for _ in ()).throw(LbdError("web get", "timeout")))
    lb.remote = ["heat"]
    report = sync.run().watchlist
    assert lb.wl_calls == [] and report.failed
```

At the end of `run`, when not `dry_run`: `report.watchlist = self.mirror_watchlist()`. In `dry_run`, skip the mirror (`lbd` has `--dry-run` for single calls only; the diary dry run stays as is).

- [ ] **Step 4: Run to verify pass** — `uv run pytest tests/test_lbsync.py tests/test_backfill.py -v`

- [ ] **Step 5: Commit** — `feat(lbsync): mirror Watchlist to the Letterboxd watchlist (#110)`

---

### Task 5: Report the result, sync after playlist edits, runtime check

**Files:**
- Modify: `src/tvhub/core.py` (`sync_letterboxd`, `sync_letterboxd_quietly`)
- Modify: `src/tvhub/api.py` (playlist add/remove routes schedule `hub.sync_letterboxd_quietly`)
- Modify: `src/tvhub/cli/letterboxd.py` (`_sync` prints the watchlist line)
- Test: `tests/test_core.py`, `tests/test_cli.py` (only if they assert the old sync output)

**Interfaces:**
- Consumes: `SyncReport.watchlist` (Task 4).
- Produces: `POST /api/letterboxd/sync` returns `{"synced", "failed", "watchlist": {"added": int, "removed": int, "failed": [{"film", "error"}], "unsynced": [str], "error": str|None} | None}`.

- [ ] **Step 1: Write the failing test** in `tests/test_core.py`, using the existing hub + fake Letterboxd setup there (read it first): after adding a film with a slug to `Watchlist`, `hub.sync_letterboxd()["watchlist"]["added"] == 1`.

- [ ] **Step 2: Implement**

```python
def _watchlist_dict(report) -> dict | None:
    w = report.watchlist
    if w is None:
        return None
    return {
        "added": len(w.added), "removed": len(w.removed),
        "failed": [{"film": f, "error": e} for f, e in w.failed],
        "unsynced": w.unsynced, "error": w.error,
    }
```

`sync_letterboxd` returns `{..., "watchlist": _watchlist_dict(report)}`. `sync_letterboxd_quietly` also logs `watchlist: +%d -%d, %d failed` when any count is non-zero, and `log.warning` on `w.error`.

`api.py` add/remove routes gain `background: BackgroundTasks` and `background.add_task(hub.sync_letterboxd_quietly)`, matching the diary routes at `api.py:170`.

CLI `_sync`, after the diary line:

```python
    w = report.watchlist
    if w is not None:
        if w.error:
            print(f"watchlist: not synced ({w.error})")
        else:
            print(f"watchlist: added {len(w.added)}, removed {len(w.removed)}, failed {len(w.failed)}")
        for film, error in w.failed:
            print(f"watchlist {film}: {error}")
        for title in w.unsynced:
            print(f"watchlist {title}: not on Letterboxd")
```

Exit code 1 also when `w.failed` or `w.error`.

- [ ] **Step 3: Run** — `uv run pytest tests/test_core.py tests/test_cli.py tests/test_api.py tests/test_lbsync.py -v` → PASS.

- [ ] **Step 4: Runtime check on a copy of the real database** (no Letterboxd writes)

```bash
cp data/tvhub.db /tmp/tvhub-v2.db
uv run python -c "
from pathlib import Path; from tvhub import db
c = db.connect(Path('/tmp/tvhub-v2.db'))
print([tuple(r) for r in c.execute('SELECT id, name, source, remove_when_watched FROM playlist')])
print(c.execute(\"SELECT COUNT(*) FROM playlist_entry e JOIN playlist p ON p.id=e.playlist_id WHERE p.name='Watchlist'\").fetchone()[0])
"
```

Expected: one `Watchlist` row, `local`, `1`; about 119 entries (À voir 119 − 2 watched + seen-session picks not already present). Then `rm /tmp/tvhub-v2.db`.

- [ ] **Step 5: First real sync — STOP and ask the user first.** It migrates `data/tvhub.db` and pushes ~119 films to Letterboxd. After approval: `uv run tvhub letterboxd sync`, then confirm `lbd live watchlist --pages 10` lists the same count, and that `parse_watchlist_html` read the real watchlist page (a second `tvhub letterboxd sync` reports `added 0, removed 0`).

- [ ] **Step 6: Commit** — `feat: report Watchlist sync and sync after playlist edits (#110)`

---

## Self-review

- Spec §1 migration → Task 1 (order, dedupe, watched skipped, deletes, flags, idempotent, fresh DB). Spec §2 → Task 2. Spec §3 → Task 2 (diary and `seen`, which logs a diary entry; `abandoned` tag excluded; `vague` only writes `seen_film`, not a removal). Spec §4 → Tasks 3–5. Spec "status reports counts": the per-run counts come back from `letterboxd sync` (CLI and API); `letterboxd status` keeps showing diary counts, since mirror results are not stored — no new table, per the spec's "no queue table".
- Added beyond spec, as safety: removals are skipped when any slug lookup failed transiently, so a network hiccup cannot delete a Letterboxd entry.
- Names used across tasks: `library.WATCHLIST`, `remove_watched_from_playlists`, `watchlist_films`, `parse_watchlist_html`, `Letterboxd.watchlist/watchlist_add/watchlist_remove`, `WatchlistReport`, `SyncReport.watchlist`, `mirror_watchlist`.
