# Film Identity Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One module (`tvhub/identity.py`) resolves any external film id to a film row, creates it from TMDB, and attaches ids under one never-overwrite rule that returns conflicts to the caller.

**Architecture:** `identity` holds `Conflict`, `attach`, `find_or_create`, `resolve_tmdb`. Callers (`core.resolve_ref`, `Hub.answer_seen`, `core.film`, `lbsync._slug`, `backfill.backfill_tmdb`, `playback._resolve`, `recommend.link_resolved_film`) replace the copied logic and the four one-off `library` writers.

**Tech Stack:** Python 3.13, SQLite, pytest, `StubTmdb` / `StubJustWatch` test doubles.

**Spec:** `docs/superpowers/specs/2026-12-28-film-identity-design.md`

## Global Constraints

- Id lookup priority stays `tmdb_id`, then `letterboxd_slug`, then `justwatch_id`.
- `attach` never overwrites a non-empty column and never steals an id owned by another row.
- TMDB stays injected; tests use `tests/stub_tmdb.py`.
- `recommend._film_for` (#187) is out of scope; `link_resolved_film` only gets the minimal call-site update.
- No aliases for removed `library` functions; migrate every caller and test fixture.
- Run tests with `.venv/bin/python -m pytest` (or `uv run pytest`) from the repo root.

---

### Task 1: `tvhub/identity.py` primitives

**Files:**
- Create: `src/tvhub/identity.py`
- Create: `tests/test_identity.py`

**Interfaces:**
- Consumes: `library.get_film_by_tmdb`, `library.update_film_details`, `library.STUB_FETCHED_AT`; `Tmdb.details(tmdb_id)`; `TmdbError`, `TmdbNotFound`.
- Produces:
  - `Conflict(column: str, value: object, owner_id: int | None)`
  - `attach(conn, film_id: int, *, tmdb_id=None, letterboxd_slug=None, justwatch_id=None) -> list[Conflict]`
  - `find_or_create(conn, *, title, year, tmdb_id=None, letterboxd_slug=None, justwatch_id=None, poster_url=None) -> int`
  - `resolve_tmdb(conn, tmdb, tmdb_id: int, *, now: str, title: str | None = None, year: int | None = None, justwatch_id: str | None = None) -> int`

- [ ] **Step 1: Write the failing tests**

Create `tests/test_identity.py`:

```python
from pathlib import Path

import pytest

from tvhub import db, identity, library
from tvhub.resolver import RULES
from tvhub.tmdb import TmdbDetails, TmdbError
from stub_tmdb import StubTmdb

NOW = "2026-12-28T12:00:00+00:00"


@pytest.fixture
def conn(tmp_path: Path):
    c = db.connect(tmp_path / "t.db")
    with c:
        library.sync_services(c, RULES, ["tubi"])
    yield c
    c.close()


def test_attach_returns_conflict_when_other_row_owns_id(conn) -> None:
    with conn:
        a = identity.find_or_create(conn, title="A", year=2000, justwatch_id="tm1")
        b = identity.find_or_create(conn, title="B", year=2001, tmdb_id=5)
        conflicts = identity.attach(conn, b, justwatch_id="tm1")
    assert conflicts == [identity.Conflict("justwatch_id", "tm1", a)]
    assert library.get_film(conn, b)["justwatch_id"] is None


def test_attach_never_overwrites_different_value_on_same_row(conn) -> None:
    with conn:
        a = identity.find_or_create(conn, title="A", year=2000, justwatch_id="tm1")
        conflicts = identity.attach(conn, a, justwatch_id="tm2")
    assert conflicts == [identity.Conflict("justwatch_id", "tm2", None)]
    assert library.get_film(conn, a)["justwatch_id"] == "tm1"


def test_attach_same_value_is_not_a_conflict(conn) -> None:
    with conn:
        a = identity.find_or_create(conn, title="A", year=2000, letterboxd_slug="a")
        assert identity.attach(conn, a, letterboxd_slug="a") == []


def test_find_or_create_reuses_and_fills_missing_id(conn) -> None:
    with conn:
        a = identity.find_or_create(conn, title="X", year=2000, justwatch_id="tm1")
        b = identity.find_or_create(conn, title="X", year=2000, tmdb_id=5, justwatch_id="tm1")
        c = identity.find_or_create(conn, title="X", year=2000, tmdb_id=5)
    assert a == b == c
    assert library.get_film(conn, a)["tmdb_id"] == 5


def test_find_or_create_keeps_ref_owned_by_other_row(conn, caplog) -> None:
    with conn:
        a = identity.find_or_create(conn, title="A", year=2000, justwatch_id="tm1")
        b = identity.find_or_create(conn, title="B", year=2001, tmdb_id=5)
    with caplog.at_level("WARNING", logger="tvhub.identity"):
        with conn:
            c = identity.find_or_create(conn, title="B", year=2001, tmdb_id=5, justwatch_id="tm1")
    assert c == b
    assert library.get_film(conn, b)["justwatch_id"] is None
    assert f"keeping existing justwatch_id; 'tm1' is already on film {a}" in caplog.text


def test_resolve_tmdb_creates_and_reuses(conn) -> None:
    tmdb = StubTmdb()
    tmdb.movies[348] = TmdbDetails(348, "Alien", 1979, 117, "Ridley Scott", None)
    with conn:
        first = identity.resolve_tmdb(conn, tmdb, 348, now=NOW)
        second = identity.resolve_tmdb(conn, tmdb, 348, now=NOW)
    assert first == second
    film = library.get_film(conn, first)
    assert (film["title"], film["year"], film["fetched_at"]) == ("Alien", 1979, NOW)
    assert tmdb.calls == ["details"]


def test_resolve_tmdb_outage_uses_hints_and_requires_them(conn) -> None:
    tmdb = StubTmdb()
    tmdb.fail = True
    with conn:
        fid = identity.resolve_tmdb(conn, tmdb, 999, now=NOW, title="Hinted", year=2001)
        film = library.get_film(conn, fid)
        assert (film["title"], film["year"], film["tmdb_id"]) == ("Hinted", 2001, 999)
        with pytest.raises(TmdbError):
            identity.resolve_tmdb(conn, tmdb, 1000, now=NOW)
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest tests/test_identity.py -q`
Expected: FAIL with `ImportError: cannot import name 'identity'`.

- [ ] **Step 3: Write the module**

Create `src/tvhub/identity.py`:

```python
"""Film identity: external ids resolve to one film row and attach under one rule.

No caller writes an external id itself: `find_or_create` and `attach` are the only
writers, and `attach` never overwrites or steals an id.
"""

import logging
import sqlite3
from dataclasses import dataclass

from . import library
from .tmdb import Tmdb, TmdbError, TmdbNotFound

log = logging.getLogger(__name__)

_REF_COLUMNS = ("tmdb_id", "letterboxd_slug", "justwatch_id")


@dataclass(frozen=True)
class Conflict:
    """An id that was not written: another film owns it, or this row holds a different value."""

    column: str
    value: object
    owner_id: int | None


def attach(
    conn: sqlite3.Connection, film_id: int, *, tmdb_id: int | None = None,
    letterboxd_slug: str | None = None, justwatch_id: str | None = None,
) -> list[Conflict]:
    """Fill empty id columns on one row; return every id that was refused."""
    refs = {"tmdb_id": tmdb_id, "letterboxd_slug": letterboxd_slug, "justwatch_id": justwatch_id}
    conflicts: list[Conflict] = []
    for column in _REF_COLUMNS:
        value = refs[column]
        if value is None:
            continue
        current = conn.execute(f"SELECT {column} AS value FROM film WHERE id = ?", (film_id,)).fetchone()
        if current is not None and current["value"] == value:
            continue
        owner = conn.execute(
            f"SELECT id FROM film WHERE {column} = ? AND id != ?", (value, film_id)
        ).fetchone()
        if owner is not None:
            conflicts.append(Conflict(column, value, owner["id"]))
            continue
        cur = conn.execute(
            f"""UPDATE film SET {column} = ? WHERE id = ? AND {column} IS NULL
                AND NOT EXISTS (SELECT 1 FROM film WHERE {column} = ?)""",
            (value, film_id, value),
        )
        if cur.rowcount == 1:
            continue
        if current is not None and current["value"] is not None:
            conflicts.append(Conflict(column, value, None))
        else:
            winner = conn.execute(f"SELECT id FROM film WHERE {column} = ?", (value,)).fetchone()
            conflicts.append(Conflict(column, value, winner["id"] if winner else None))
    return conflicts


def _lookup(conn: sqlite3.Connection, refs: dict[str, object]) -> int | None:
    for column in _REF_COLUMNS:
        if refs[column] is None:
            continue
        row = conn.execute(f"SELECT id FROM film WHERE {column} = ?", (refs[column],)).fetchone()
        if row is not None:
            return row["id"]
    return None


def find_or_create(
    conn: sqlite3.Connection, *, title: str, year: int | None, tmdb_id: int | None = None,
    letterboxd_slug: str | None = None, justwatch_id: str | None = None, poster_url: str | None = None,
) -> int:
    """Reuse the row sharing the highest-priority id, or insert a stub row."""
    refs = {"tmdb_id": tmdb_id, "letterboxd_slug": letterboxd_slug, "justwatch_id": justwatch_id}
    film_id = _lookup(conn, refs)
    if film_id is None:
        try:
            film_id = conn.execute(
                """INSERT INTO film (title, year, poster_url, tmdb_id, letterboxd_slug, justwatch_id, fetched_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (title, year, poster_url, tmdb_id, letterboxd_slug, justwatch_id, library.STUB_FETCHED_AT),
            ).lastrowid
        except sqlite3.IntegrityError:
            film_id = _lookup(conn, refs)
            if film_id is None:
                raise
    for conflict in attach(conn, film_id, **refs):
        if conflict.owner_id is None:
            log.warning("film %d: keeping existing %s; %r conflicts with it", film_id, conflict.column, conflict.value)
        else:
            log.warning(
                "film %d: keeping existing %s; %r is already on film %d",
                film_id, conflict.column, conflict.value, conflict.owner_id,
            )
    return film_id


def resolve_tmdb(
    conn: sqlite3.Connection, tmdb: Tmdb, tmdb_id: int, *, now: str,
    title: str | None = None, year: int | None = None, justwatch_id: str | None = None,
) -> int:
    """Film row for a TMDB id, creating it from TMDB details. Falls back to hints only when given."""
    row = library.get_film_by_tmdb(conn, tmdb_id)
    if row is not None:
        return row["id"]
    details = None
    try:
        details = tmdb.details(tmdb_id)
    except TmdbNotFound:
        raise
    except TmdbError:
        if title is None:
            raise
        log.warning("TMDB unavailable; creating film %s from hints", tmdb_id)
    film_id = find_or_create(
        conn,
        title=details.title if details else title,
        year=details.year if details else year,
        tmdb_id=tmdb_id,
        justwatch_id=justwatch_id,
    )
    if details is not None:
        library.update_film_details(conn, film_id, details, now)
    return film_id
```

Note: `find_or_create`'s `**refs` passes keys `tmdb_id`, `letterboxd_slug`, `justwatch_id`, which matches `attach`'s keyword parameters.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run pytest tests/test_identity.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/tvhub/identity.py tests/test_identity.py
git commit -m "feat: add identity module for film ids and resolution"
```

---

### Task 2: `core.py` uses `identity` (resolve_ref, answer_seen, film)

**Files:**
- Modify: `src/tvhub/core.py` (imports; `resolve_ref`; `answer_seen`; JustWatch block in `film`)
- Test: `tests/test_identity.py`

**Interfaces:**
- Consumes: Task 1's `identity.resolve_tmdb`, `identity.attach`.
- Produces: nothing new; `resolve_ref` and `answer_seen` signatures unchanged.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_identity.py`:

```python
from fake_roku import FakeRoku
from hubs import build_hub, no_lbd
from stub_justwatch import StubJustWatch
from tvhub.letterboxd import Letterboxd
from tvhub.roku import Roku


def _hub(tmp_path: Path, jw_id: str | None = "tm1"):
    tmdb = StubTmdb()
    tmdb.movies[348] = TmdbDetails(348, "Alien", 1979, 117, "Ridley Scott", None)
    fake = FakeRoku()
    h = build_hub(
        tmp_path / "t.db", ["tubi"], letterboxd=Letterboxd(no_lbd),
        justwatch=StubJustWatch(jw_id=jw_id),
        roku=lambda: Roku("x", transport=fake.transport), sleep=lambda s: None, tmdb=tmdb,
    )
    h.startup()
    return h, tmdb


def test_film_does_not_show_a_justwatch_id_owned_by_another_film(tmp_path: Path) -> None:
    h, _ = _hub(tmp_path, jw_id="tm1")
    with h.database.connect() as conn:
        owner = identity.find_or_create(conn, title="Owner", year=2000, justwatch_id="tm1")
        fid = identity.find_or_create(conn, title="Alien", year=1979, tmdb_id=348)
    film = h.film(fid)["film"]
    assert film["justwatch_id"] is None
    with h.database.connect() as conn:
        assert library.get_film(conn, fid)["justwatch_id"] is None
        assert library.get_film(conn, owner)["justwatch_id"] == "tm1"


def test_resolve_ref_creates_and_refetches_through_identity(tmp_path: Path) -> None:
    h, tmdb = _hub(tmp_path, jw_id=None)
    fid = h.resolve_ref("tmdb:348", title="Alien", year=1979, justwatch_id="tm99")
    with h.database.connect() as conn:
        film = library.get_film(conn, fid)
    assert (film["title"], film["tmdb_id"], film["justwatch_id"]) == ("Alien", 348, "tm99")
    assert tmdb.calls == ["details"]


def test_answer_seen_still_raises_during_tmdb_outage(tmp_path: Path) -> None:
    h, tmdb = _hub(tmp_path)
    tmdb.fail = True
    with pytest.raises(TmdbError):
        h.answer_seen(999, "not_seen")
```

- [ ] **Step 2: Run the tests to verify the new ones fail**

Run: `uv run pytest tests/test_identity.py -q`
Expected: `test_film_does_not_show_a_justwatch_id_owned_by_another_film` FAILS (film shows `"tm1"` from `set_justwatch_match`'s overwrite path or the returned dict); the others pass already (they pin unchanged behaviour). If the first does not fail on this checkout, keep it: it pins the rule from Task 3 onward.

- [ ] **Step 3: Import `identity` in `core.py`**

Change line 18:

```python
from . import identity, library, seen_session, watch
```

- [ ] **Step 4: Replace `resolve_ref`'s TMDB branch**

Replace `src/tvhub/core.py` lines 345-378 body after the `tmdb:` parse with:

```python
    def resolve_ref(
        self, ref: str, title: str | None = None, year: int | None = None, justwatch_id: str | None = None
    ) -> int:
        cleaned = ref.strip()
        if cleaned.isdigit():
            return int(cleaned)
        if cleaned.startswith("tmdb:"):
            try:
                tmdb_id = int(cleaned[5:])
            except ValueError:
                raise ValueError(f"not a TMDB id ref: {ref!r}") from None
            with self._db() as conn:
                return identity.resolve_tmdb(
                    conn, self.tmdb, tmdb_id, now=self.now(),
                    title=title, year=year, justwatch_id=justwatch_id,
                )
        raise ValueError("Search by title instead.")
```

- [ ] **Step 5: Replace `answer_seen`'s row lookup and creation**

In `answer_seen`, replace:

```python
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
```

with:

```python
        with self._db() as conn:
            row = library.get_film_by_tmdb(conn, tmdb_id)
            if row is not None:
                film_id, title = row["id"], row["title"]
            else:
                film_id = identity.resolve_tmdb(conn, self.tmdb, tmdb_id, now=now)
                title = library.get_film(conn, film_id)["title"]
```

- [ ] **Step 6: Replace `film`'s JustWatch attach**

Replace:

```python
        if film["justwatch_id"] is None:
            match = self.justwatch.find_id(film["title"], film["year"], film["tmdb_id"])
            if match is not None:
                with self._db() as conn:
                    library.set_justwatch_match(conn, film_id, match.id)
                film["justwatch_id"] = match.id
```

with:

```python
        if film["justwatch_id"] is None:
            match = self.justwatch.find_id(film["title"], film["year"], film["tmdb_id"])
            if match is not None:
                with self._db() as conn:
                    conflicts = identity.attach(conn, film_id, justwatch_id=match.id)
                if conflicts:
                    log.warning(
                        "film %d: keeping existing justwatch_id; %r is already owned elsewhere",
                        film_id, match.id,
                    )
                else:
                    film["justwatch_id"] = match.id
```

- [ ] **Step 7: Run the tests**

Run: `uv run pytest tests/test_identity.py tests/test_lookup.py tests/test_core.py tests/test_seen_session.py -q`
Expected: PASS.

- [ ] **Step 8: Commit**

```bash
git add src/tvhub/core.py tests/test_identity.py
git commit -m "refactor: core resolves films and attaches JustWatch ids via identity"
```

---

### Task 3: `lbsync`, `backfill`, `playback`, `recommend` use `identity`

**Files:**
- Modify: `src/tvhub/lbsync.py` (`_slug`; import)
- Modify: `src/tvhub/backfill.py` (`backfill_tmdb`; import)
- Modify: `src/tvhub/playback.py` (`_resolve`; import)
- Modify: `src/tvhub/recommend.py` (`link_resolved_film`; import)
- Test: `tests/test_identity.py`, `tests/test_lbsync.py`, `tests/test_backfill.py`, `tests/test_recommend.py`

**Interfaces:**
- Consumes: `identity.attach`, `identity.find_or_create`, `identity.Conflict`.
- Produces: unchanged public behaviour; `NotOnLetterboxd` on slug conflict, `BackfillResult.conflicts` entries on TMDB conflict.

- [ ] **Step 1: Write the failing test for the backfill race path**

Append to `tests/test_identity.py`:

```python
from tvhub import backfill
from tvhub.tmdb import TmdbMovie


def test_backfill_apply_records_attach_conflict_instead_of_raising(conn, monkeypatch) -> None:
    tmdb = StubTmdb()
    tmdb.search_results["Alien"] = [TmdbMovie(348, "Alien", 1979)]
    with conn:
        fid = identity.find_or_create(conn, title="Alien", year=1979)
        owner = identity.find_or_create(conn, title="Other Alien", year=1979)

    def take_id(_conn, _film_id, **_):
        with conn:
            library.set_film_tmdb_id(conn, owner, 348)
        return [identity.Conflict("tmdb_id", 348, owner)]

    monkeypatch.setattr(identity, "attach", take_id)
    result = backfill.backfill_tmdb(lambda: conn, tmdb, apply=True)
    assert result.matched == []
    assert [(match.film_id, other) for match, other in result.conflicts] == [(fid, owner)]
```

(`library.set_film_tmdb_id` still exists in this task and is deleted in Task 4; the test only uses it as a fixture seed here, so in Task 4 switch that seed to a raw `conn.execute("UPDATE film SET tmdb_id = 348 WHERE id = ?", (owner,))`.)

- [ ] **Step 2: Run it to verify it fails**

Run: `uv run pytest tests/test_identity.py::test_backfill_apply_records_attach_conflict_instead_of_raising -q`
Expected: FAIL with `IntegrityError` from `set_film_tmdb_id`.

- [ ] **Step 3: Patch `lbsync.py`**

Add `identity` to the relative import:

```python
from . import identity, library
```

Replace `_slug`'s attach block:

```python
        with self.connect() as conn:
            conflicts = identity.attach(conn, row["film_id"], letterboxd_slug=slug)
        if conflicts:
            raise NotOnLetterboxd(f"Letterboxd film {slug} is already linked to another tvhub film")
        return slug
```

- [ ] **Step 4: Patch `backfill.py`**

Add `identity` to the relative import:

```python
from . import identity, library
```

Replace:

```python
            if apply:
                library.set_film_tmdb_id(conn, film["id"], hit.tmdb_id)
                conn.commit()
```

with:

```python
            if apply:
                conflicts = identity.attach(conn, film["id"], tmdb_id=hit.tmdb_id)
                if conflicts:
                    owner = conflicts[0].owner_id
                    result.conflicts.append((match, owner if owner is not None else film["id"]))
                    continue
                conn.commit()
```

- [ ] **Step 5: Patch `playback.py`**

Add `identity` to the relative import:

```python
from . import identity, library
```

Replace:

```python
                    film_id = library.find_or_create_film(
```

with:

```python
                    film_id = identity.find_or_create(
```

- [ ] **Step 6: Patch `recommend.py`**

Add `identity` to the relative import:

```python
from . import identity, library
```

In `link_resolved_film`, replace `library.find_or_create_film(` with `identity.find_or_create(` and replace `library.set_justwatch_match(conn, film_id, resolved.justwatch_id)` with:

```python
    identity.attach(conn, film_id, justwatch_id=resolved.justwatch_id)
```

- [ ] **Step 7: Update the recommend test fixture call**

In `tests/test_recommend.py`, add `identity` to `from tvhub import db, library` (`from tvhub import db, identity, library`) and replace line 1210 `library.set_justwatch_match(conn, film_id, "jw-cached")` with:

```python
        identity.attach(conn, film_id, justwatch_id="jw-cached")
```

- [ ] **Step 8: Run the tests**

Run: `uv run pytest tests/test_identity.py tests/test_lbsync.py tests/test_backfill.py tests/test_playback_start.py tests/test_recommend.py -q`
Expected: PASS.

- [ ] **Step 9: Commit**

```bash
git add src/tvhub/lbsync.py src/tvhub/backfill.py src/tvhub/playback.py src/tvhub/recommend.py tests/test_identity.py tests/test_recommend.py
git commit -m "refactor: lbsync, backfill, playback and recommend use identity"
```

---

### Task 4: Delete the old `library` writers and migrate test fixtures

**Files:**
- Modify: `src/tvhub/library.py` (delete `_fill_refs`, `find_or_create_film`, `set_film_tmdb_id`, `set_justwatch_match`, `set_film_slug`)
- Modify: all `tests/*.py` that call `library.find_or_create_film`
- Delete/update: `tests/test_library.py::test_set_justwatch_match_keeps_existing_owner` (rule now covered by `test_attach_returns_conflict_when_other_row_owns_id`)
- Modify: `tests/test_lookup.py` (drop the two direct `find_or_create` conflict tests, covered by `tests/test_identity.py`)

**Interfaces:**
- Consumes: Task 1-3's identity call sites.
- Produces: `library` has no film-identity writers; every fixture uses `identity.find_or_create`.

- [ ] **Step 1: Delete the five functions from `library.py`**

Remove the definitions and helpers at:

- `src/tvhub/library.py:46` `_fill_refs`
- `src/tvhub/library.py:66` `find_or_create_film` (also removes the now-unused `_REF_COLUMNS` tuple at line 43)
- `src/tvhub/library.py:251` `set_film_tmdb_id`
- `src/tvhub/library.py:519` `set_justwatch_match`
- `src/tvhub/library.py:920` `set_film_slug`

Leave `STUB_FETCHED_AT` (used by `identity`) and `set_film_poster` (still used by `recommend.link_resolved_film`).

- [ ] **Step 2: Check nothing in `src` references them**

Run: `grep -rn "find_or_create_film\|set_film_slug\|set_film_tmdb_id\|set_justwatch_match\|_fill_refs" src`
Expected: no output.

- [ ] **Step 3: Migrate test fixtures**

Replace the deleted writer in tests and add the `identity` import:

```bash
for f in $(grep -rl "library.find_or_create_film" tests --include=*.py); do
  perl -pi -e 's/library\.find_or_create_film\(/identity.find_or_create(/g; s/^from tvhub import (.*)\blibrary\b(.*)$/from tvhub import $1identity, library$2/' "$f"
done
```

Then fix the `test_library.py` JustWatch test: delete `test_set_justwatch_match_keeps_existing_owner` (lines 59-65) and keep its two `identity.find_or_create` seed calls if needed elsewhere (if not, delete the whole test).

In `tests/test_identity.py`, replace the Task 3 seed `library.set_film_tmdb_id(conn, owner, 348)` with:

```python
            conn.execute("UPDATE film SET tmdb_id = 348 WHERE id = ?", (owner,))
```

In `tests/test_lookup.py`, delete `test_find_or_create_keeps_ref_owned_by_other_row` and `test_find_or_create_never_duplicates` (moved to `tests/test_identity.py`).

- [ ] **Step 4: Check no old names remain**

Run: `grep -rn "find_or_create_film\|set_film_slug\|set_film_tmdb_id\|set_justwatch_match\|_fill_refs" src tests --include=*.py`
Expected: no output.

- [ ] **Step 5: Run the affected modules**

Run: `uv run pytest tests/test_identity.py tests/test_lookup.py tests/test_library.py tests/test_lbsync.py tests/test_backfill.py tests/test_core.py tests/test_seen_session.py tests/test_playback_start.py tests/test_recommend.py tests/test_api.py tests/test_cli.py -q`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add -A src/tvhub/library.py tests
git commit -m "refactor: remove copied film-id writers and migrate fixtures to identity"
```

---

### Task 5: Final verification

**Files:** none (verification only).

- [ ] **Step 1: Run the full suite once**

Run: `uv run pytest -q`
Expected: PASS.

- [ ] **Step 2: Confirm the four named real paths still behave**

Run:

```bash
uv run pytest tests/test_identity.py tests/test_lbsync.py::test_slug_conflict_marks_failed tests/test_backfill.py -q
```

Expected: PASS (JustWatch conflict in `film()`, slug conflict in `lbsync`, TMDB conflict in `backfill`, outage path in `resolve_ref`).
