# Mood Prompt Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a "Set a mood" prompt that parses a natural-language mood with DeepSeek, gathers/filters/ranks candidates for it, stores a separate mood pool, and shows a chip that clears instantly.

**Architecture:** One `recommendation_mood` row holds the active mood (prompt, `once`, parsed query, loosened labels, status). The mood pool is rows of `recommendation_pool` with `pool='mood'`; batches built from it carry `recommendation_batch.mood`. Parsing/filtering/scoring live in a new pure module `src/tvhub/reco/mood.py`; retrieval lives in `pools.gather_mood`; `RecommendationEngine` orchestrates set/clear/refill/surface/feedback.

**Tech Stack:** Python 3.12, SQLite (schema v21), FastAPI, pytest, Svelte 5 + TypeScript.

**Spec:** `docs/superpowers/specs/2026-12-28-mood-prompt-design.md`

## Global Constraints

- CLI commands call `wiring` directly; never wrap them in per-command helpers.
- Windows dev machine: run Python through `uv run`; pytest command is `uv run pytest <path> -q`.
- Frontend check: `cd frontend && npm run check`.
- Commit each task with the repo's conventional subject style (`feat: ...`).
- DeepSeek and TMDB are always stubbed in unit tests; no network in tests.

---

## File Structure

- `src/tvhub/db.py` — schema v21 (`recommendation_mood`, `recommendation_pool.pool`, `recommendation_batch.mood`, `tmdb_meta.runtime/countries`), migration.
- `src/tvhub/library.py` — mood CRUD, pool-by-kind helpers, batch mood column, `FilmMeta` runtime/countries.
- `src/tvhub/tmdb.py` — `TmdbDetails.countries`, `search_keyword`, `discover_mood`.
- `src/tvhub/reco/mood.py` — **new**: `MoodQuery`, `parse_query`, filters/loosening, mood-fit and blend.
- `src/tvhub/pools.py` — `gather_mood`.
- `src/tvhub/recommend.py` — engine: set/clear mood, mood refill, pool-aware surface/latest, one-set clearing.
- `src/tvhub/core.py`, `src/tvhub/api.py` — endpoints.
- `frontend/src/lib/api.ts`, `frontend/src/lib/Recommended.svelte` — types, API calls, mood row/chip.
- Tests: `tests/test_db.py`, `tests/test_reco_mood.py` (new), `tests/test_pools.py`, `tests/test_recommend.py`, `tests/test_recommend_api.py`, `tests/test_tmdb.py` (existing or add to `tests/test_pools.py`).

---

### Task 1: Schema v21 and library helpers

**Files:**
- Modify: `src/tvhub/db.py`
- Modify: `src/tvhub/library.py`
- Test: `tests/test_migration.py`

**Interfaces:**
- Produces: `library.get_mood(conn) -> sqlite3.Row | None`, `library.put_mood(conn, prompt, once, now) -> None`, `library.update_mood(conn, *, parsed: str | None, loosened: str | None, status: str | None, error: str | None) -> None`, `library.delete_mood(conn) -> None`, `library.clear_mood_pool(conn) -> None`, `library.pool_films(conn, before, pool="normal")`, `library.pool_count(conn, pool="normal")`, `library.PoolRow.pool: str = "normal"`, `library.create_recommendation_batch(conn, now, model, mood=None)`, `library.set_batch_mood(conn, batch_id, mood)`, `library.mood_batch_item_remaining(conn, item_id) -> tuple[bool, bool]` (batch has mood, unanswered items remain).

- [ ] **Step 1: Write the failing migration test**

Add to `tests/test_migration.py`:

```python
def test_v21_adds_mood_state_and_pool_kind(tmp_path):
    from tvhub import db

    path = tmp_path / "v20.db"
    conn = db.connect(path)
    with conn:
        conn.executescript(db.SCHEMA)
        conn.execute("UPDATE schema_version SET version = 20")
        conn.execute(
            "INSERT INTO film (title, year, letterboxd_slug, fetched_at) VALUES ('A', 2000, 'a', '2026-01-01')"
        )
        conn.execute(
            "INSERT INTO recommendation_pool (film_id, tmdb_id, title, year, slot, source, "
            "code_score, available, gathered_at) VALUES (1, 10, 'A', 2000, 'gem', 'tmdb', 50, 'Tubi', '2026-01-01')"
        )
    conn.close()

    conn = db.connect(path)  # migrates
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert "recommendation_mood" in tables
        pool = conn.execute("SELECT pool FROM recommendation_pool WHERE tmdb_id = 10").fetchone()
        assert pool["pool"] == "normal"
        batch_cols = {r[1] for r in conn.execute("PRAGMA table_info(recommendation_batch)")}
        assert "mood" in batch_cols
        meta_cols = {r[1] for r in conn.execute("PRAGMA table_info(tmdb_meta)")}
        assert {"runtime", "countries"} <= meta_cols
        assert conn.execute("SELECT version FROM schema_version").fetchone()[0] == 21
    finally:
        conn.close()
```

- [ ] **Step 2: Run it and see it fail**

Run: `uv run pytest tests/test_migration.py::test_v21_adds_mood_state_and_pool_kind -q`
Expected: FAIL (`recommendation_mood` missing / version 20).

- [ ] **Step 3: Update SCHEMA and migration**

In `src/tvhub/db.py`:
- `SCHEMA`: add to `recommendation_batch` after `stats TEXT`: `\n    mood TEXT,`; add to `recommendation_pool` after `gathered_at TEXT NOT NULL`: `,\n    pool TEXT NOT NULL DEFAULT 'normal' CHECK (pool IN ('normal','mood'))`; add `runtime INTEGER, countries TEXT,` to `tmdb_meta`; add:

```sql
CREATE TABLE IF NOT EXISTS recommendation_mood (
    id           INTEGER PRIMARY KEY CHECK (id = 1),
    prompt       TEXT NOT NULL,
    once         INTEGER NOT NULL DEFAULT 0,
    parsed_json  TEXT,
    loosened_json TEXT NOT NULL DEFAULT '[]',
    status       TEXT NOT NULL CHECK (status IN ('parsing', 'filling', 'ok', 'error')),
    error        TEXT,
    created_at   TEXT NOT NULL
);
```

- Bump `SCHEMA_VERSION = 21`.
- Add:

```python
def _migrate_v21(conn: Any) -> None:
    """Mood prompt state, mood pool rows, batch mood tag, and runtime/country metadata (#194)."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS recommendation_mood (
            id           INTEGER PRIMARY KEY CHECK (id = 1),
            prompt       TEXT NOT NULL,
            once         INTEGER NOT NULL DEFAULT 0,
            parsed_json  TEXT,
            loosened_json TEXT NOT NULL DEFAULT '[]',
            status       TEXT NOT NULL CHECK (status IN ('parsing', 'filling', 'ok', 'error')),
            error        TEXT,
            created_at   TEXT NOT NULL
        );
        """
    )
    _add_columns(conn, "recommendation_pool", (("pool", "TEXT NOT NULL DEFAULT 'normal'"),))
    _add_columns(conn, "recommendation_batch", (("mood", "TEXT"),))
    _add_columns(conn, "tmdb_meta", (("runtime", "INTEGER"), ("countries", "TEXT")))
    conn.execute("UPDATE schema_version SET version = 21")
```

Register `21: _migrate_v21` in `MIGRATIONS`.

- [ ] **Step 4: Add library helpers**

In `src/tvhub/library.py`:
- `FilmMeta`: add trailing fields `runtime: int | None = None` and `countries: tuple[str, ...] = ()`; `from_details` passes `d.runtime, d.countries`.
- `put_tmdb_meta`/`get_tmdb_meta`: include `runtime` and `countries` (JSON list; `None` → `()` in `get_tmdb_meta`).
- `PoolRow`: add trailing field `pool: str = "normal"`. Update `_UPSERT_POOL` to 14 columns including `pool`; `bank_pool_films` placeholder count 14.
- `pool_films(conn, before, pool="normal")`: `WHERE gathered_at > ? AND pool = ?`; `pool_count(conn, pool="normal")`: same filter with `pool`.
- `create_recommendation_batch(conn, now, model, mood: str | None = None)`: insert `mood` too.
- Mood CRUD:

```python
def get_mood(conn: sqlite3.Connection) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM recommendation_mood WHERE id = 1").fetchone()


def put_mood(conn: sqlite3.Connection, prompt: str, once: bool, now: str) -> None:
    conn.execute("DELETE FROM recommendation_mood")
    conn.execute(
        "INSERT INTO recommendation_mood (id, prompt, once, status, created_at) "
        "VALUES (1, ?, ?, 'parsing', ?)",
        (prompt, 1 if once else 0, now),
    )


def update_mood(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    parsed: str | None = None,
    loosened: str | None = None,
    error: str | None = None,
) -> None:
    sets: list[str] = []
    params: list[Any] = []
    for column, value in (("status", status), ("parsed_json", parsed), ("loosened_json", loosened), ("error", error)):
        if value is not None:
            sets.append(f"{column} = ?")
            params.append(value)
    if sets:
        conn.execute(f"UPDATE recommendation_mood SET {', '.join(sets)} WHERE id = 1", params)


def delete_mood(conn: sqlite3.Connection) -> None:
    conn.execute("DELETE FROM recommendation_mood")


def clear_mood_pool(conn: sqlite3.Connection) -> None:
    conn.execute("DELETE FROM recommendation_pool WHERE pool = 'mood'")
```

- Update `PoolRow` construction sites in tests only if they break (`tests/test_library.py`); because `pool` has a default, existing positional/keyword constructions keep working.
- `set_batch_mood(conn, batch_id, mood)`:

```python
def set_batch_mood(conn: sqlite3.Connection, batch_id: int, mood: str) -> None:
    conn.execute("UPDATE recommendation_batch SET mood = ? WHERE id = ?", (mood, batch_id))
```

- `mood_batch_item_remaining(conn, item_id) -> tuple[bool, bool]`:

```python
def mood_batch_item_remaining(conn: sqlite3.Connection, item_id: int) -> tuple[bool, bool]:
    """(batch has a mood, an unanswered item remains in that batch)."""
    row = conn.execute(
        "SELECT b.mood FROM recommendation_item i JOIN recommendation_batch b ON b.id = i.batch_id "
        "WHERE i.id = ?",
        (item_id,),
    ).fetchone()
    if row is None or row["mood"] is None:
        return False, False
    left = conn.execute(
        "SELECT COUNT(*) FROM recommendation_item WHERE batch_id = "
        "(SELECT batch_id FROM recommendation_item WHERE id = ?) AND feedback IS NULL",
        (item_id,),
    ).fetchone()[0]
    return True, left > 0
```

- [ ] **Step 5: Run tests**

Run: `uv run pytest tests/test_migration.py tests/test_db.py tests/test_library.py -q`
Expected: PASS. Fix any `PoolRow` arity or `create_recommendation_batch` callers that assumed 13 columns.

- [ ] **Step 6: Commit**

```bash
git add src/tvhub/db.py src/tvhub/library.py tests/test_migration.py
git commit -m "feat: schema v21 for mood prompt state (#194)"
```

---

### Task 2: TMDB metadata and mood discover

**Files:**
- Modify: `src/tvhub/tmdb.py`
- Modify: `tests/stub_tmdb.py`
- Test: `tests/test_pools.py`

**Interfaces:**
- Produces: `TmdbDetails.countries: tuple[str, ...]`, `Tmdb.search_keyword(name) -> int | None`, `Tmdb.discover_mood(*, genre_ids=(), keyword_ids=(), year_from=None, year_to=None, countries=(), runtime_max=None, min_votes=1000, sort_by="popularity.desc", page=1) -> list[TmdbMovie]`.

- [ ] **Step 1: Failing tests**

Add to `tests/test_pools.py` (and a `StubTmdb` extension in `tests/stub_tmdb.py` implementing `search_keyword` returning `self.people.get(f"kw:{name}")` and `discover_mood` recording params in `self.discover_calls` and returning `self.discover_results`):

```python
def test_discover_mood_sends_all_constraints():
    tmdb = StubTmdb()
    tmdb.discover_mood(
        genre_ids=(27,), keyword_ids=(10,), year_from=1950, year_to=1959,
        countries=("US",), runtime_max=120, sort_by="vote_count.desc", page=2,
    )
    assert tmdb.discover_calls[-1] == {
        "genre_ids": [27], "keyword_ids": [10], "year_from": 1950, "year_to": 1959,
        "countries": ["US"], "runtime_max": 120, "sort_by": "vote_count.desc", "page": 2,
    }
```

Add to `tests/test_tmdb.py` (create the file if absent; use monkeypatched `Tmdb._get`):

```python
def test_search_keyword_returns_first_id():
    tmdb = Tmdb(api_key="k")
    seen = {}
    def fake_get(path, **params):
        seen["path"] = path
        return {"results": [{"id": 27, "name": "horror"}]}
    tmdb._get = fake_get
    assert tmdb.search_keyword("horror") == 27
    assert seen["path"] == "/search/keyword"
```

- [ ] **Step 2: Run and see them fail**

Run: `uv run pytest tests/test_pools.py::test_discover_mood_sends_all_constraints tests/test_tmdb.py::test_search_keyword_returns_first_id -q`
Expected: FAIL (attribute missing).

- [ ] **Step 3: Implement in `src/tvhub/tmdb.py`**

- Add `countries: tuple[str, ...] = ()` as the last field of `TmdbDetails`; in `details()`:

```python
countries=tuple(
    str(c.get("iso_3166_1"))
    for c in raw.get("production_countries") or ()
    if c.get("iso_3166_1")
),
```

- Add methods:

```python
def search_keyword(self, name: str) -> int | None:
    results = self._get("/search/keyword", query=name).get("results") or []
    return int(results[0]["id"]) if results and results[0].get("id") is not None else None

def discover_mood(
    self,
    *,
    genre_ids: tuple[int, ...] = (),
    keyword_ids: tuple[int, ...] = (),
    year_from: int | None = None,
    year_to: int | None = None,
    countries: tuple[str, ...] = (),
    runtime_max: int | None = None,
    min_votes: int = 1000,
    sort_by: str = "popularity.desc",
    page: int = 1,
) -> list[TmdbMovie]:
    params: dict[str, Any] = {
        "sort_by": sort_by,
        "vote_count.gte": min_votes,
        "page": page,
    }
    if genre_ids:
        params["with_genres"] = ",".join(str(g) for g in genre_ids)
    if keyword_ids:
        params["with_keywords"] = ",".join(str(k) for k in keyword_ids)
    if year_from is not None:
        params["primary_release_date.gte"] = f"{year_from}-01-01"
    if year_to is not None:
        params["primary_release_date.lte"] = f"{year_to}-12-31"
    if countries:
        params["with_origin_country"] = "|".join(countries)
    if runtime_max is not None:
        params["with_runtime.lte"] = runtime_max
    return self._movies("/discover/movie", **params)
```

- Add matching `search_keyword`/`discover_mood` methods to `StubTmdb`.
- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_pools.py tests/test_tmdb.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/tvhub/tmdb.py tests/stub_tmdb.py tests/test_pools.py tests/test_tmdb.py
git commit -m "feat: TMDB mood discover and keyword lookup (#194)"
```

---

### Task 3: Mood parsing module

**Files:**
- Create: `src/tvhub/reco/mood.py`
- Test: `tests/test_reco_mood.py`

**Interfaces:**
- Produces: `GENRE_IDS: dict[str, int]`, `MoodQuery` (fields `anchors: tuple[str, ...]`, `anchor_ids: tuple[int, ...]`, `genres: tuple[str, ...]`, `keywords: tuple[tuple[int, str], ...]`, `era: tuple[int | None, int | None] | None`, `runtime_max: int | None`, `countries: tuple[str, ...]`, `popularity: str | None`, `vibe: str | None`; methods `to_json()`, `from_json(text)`), `MoodParseError(ValueError)`, `parse_query(llm, prompt, tmdb) -> MoodQuery`.

- [ ] **Step 1: Write failing tests**

`tests/test_reco_mood.py`:

```python
import pytest

from stub_tmdb import StubTmdb
from tvhub.reco.mood import MoodParseError, MoodQuery, parse_query
from tvhub.tmdb import TmdbMovie


class FakeLLM:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def complete_json(self, system, user):
        self.calls.append((system, user))
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


def tmdb_with():
    tmdb = StubTmdb()
    tmdb.search_results["Land of the Dead"] = [TmdbMovie(123, "Land of the Dead", 2005)]
    tmdb.people["kw:zombie"] = 99
    return tmdb


def test_parse_query_horror_example():
    llm = FakeLLM({
        "anchors": ["Land of the Dead"],
        "genres": ["Horror"],
        "keywords": ["zombie"],
        "era": None,
        "vibe": "gory zombie survival",
    })
    q = parse_query(llm, "horror like Land of the Dead", tmdb_with())
    assert q.anchors == ("Land of the Dead",)
    assert q.anchor_ids == (123,)
    assert q.genres == ("horror",)
    assert q.keywords == ((99, "zombie"),)
    assert q.vibe == "gory zombie survival"
    assert q.era is None


def test_parse_query_classic_example():
    llm = FakeLLM({"anchors": [], "genres": [], "keywords": [], "era": {"from": 1950, "to": 1959}, "popularity": "classic"})
    q = parse_query(llm, "classic 50s movies", StubTmdb())
    assert q.era == (1950, 1959)
    assert q.popularity == "classic"
    assert q.anchor_ids == ()


def test_parse_query_rejects_empty_parse():
    llm = FakeLLM({"anchors": [], "genres": [], "keywords": [], "era": None, "vibe": ""})
    with pytest.raises(MoodParseError):
        parse_query(llm, "something", StubTmdb())


def test_mood_query_round_trips_json():
    q = MoodQuery(anchors=("X",), anchor_ids=(1,), genres=("horror",), keywords=((2, "zombie"),),
                  era=(1950, 1959), runtime_max=120, countries=("US",), popularity="classic", vibe="tense")
    assert MoodQuery.from_json(q.to_json()) == q
```

- [ ] **Step 2: Run and see failure**

Run: `uv run pytest tests/test_reco_mood.py -q`
Expected: FAIL (module missing).

- [ ] **Step 3: Implement `src/tvhub/reco/mood.py` (parse half)**

```python
"""Mood prompt: parse, filter, loosen and score candidates for a stated mood (#194)."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass

from ..deepseek import DeepSeekError
from ..library import FilmMeta
from ..tmdb import Tmdb, TmdbError

# TMDB /genre/movie/list ids, used for discover; hard filtering compares names.
GENRE_IDS: dict[str, int] = {
    "action": 28, "adventure": 12, "animation": 16, "comedy": 35, "crime": 80,
    "documentary": 99, "drama": 18, "family": 10751, "fantasy": 14, "history": 36,
    "horror": 27, "music": 10402, "mystery": 9648, "romance": 10749, "science fiction": 878,
    "tv movie": 10770, "thriller": 53, "war": 10752, "western": 37,
}


class MoodParseError(ValueError):
    """The prompt could not be turned into a usable mood."""


@dataclass(frozen=True)
class MoodQuery:
    anchors: tuple[str, ...] = ()
    anchor_ids: tuple[int, ...] = ()
    genres: tuple[str, ...] = ()
    keywords: tuple[tuple[int, str], ...] = ()
    era: tuple[int | None, int | None] | None = None
    runtime_max: int | None = None
    countries: tuple[str, ...] = ()
    popularity: str | None = None
    vibe: str | None = None

    def to_json(self) -> str:
        return json.dumps(asdict(self))

    @classmethod
    def from_json(cls, text: str) -> "MoodQuery":
        data = json.loads(text)
        era = data.get("era")
        return cls(
            anchors=tuple(data.get("anchors", ())),
            anchor_ids=tuple(data.get("anchor_ids", ())),
            genres=tuple(data.get("genres", ())),
            keywords=tuple((int(i), str(n)) for i, n in data.get("keywords", ())),
            era=(era[0], era[1]) if era else None,
            runtime_max=data.get("runtime_max"),
            countries=tuple(data.get("countries", ())),
            popularity=data.get("popularity"),
            vibe=data.get("vibe"),
        )


_SYSTEM = (
    "You turn a film mood request into search constraints. Reply with one JSON object only: "
    '{"anchors":[str],"genres":[str],"keywords":[str],"era":{"from":int|null,"to":int|null}|null,'
    '"runtime":int|null,"country":str|null,"popularity":"classic"|"popular"|null,"vibe":str|null}. '
    "anchors are specific film titles named or clearly implied; genres are TMDB genre names; "
    "keywords are 1-5 short thematic tags; era is a release-year range; popularity is 'classic' "
    "for old acclaimed films; vibe is a short phrase describing tone. Leave fields empty when the "
    "prompt does not ask for them."
)


def _as_year(value) -> int | None:
    try:
        year = int(value)
    except (TypeError, ValueError):
        return None
    return year if 1900 <= year <= 2100 else None


def _as_int(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def parse_query(llm: object, prompt: str, tmdb: Tmdb) -> MoodQuery:
    try:
        data = llm.complete_json(_SYSTEM, f"Mood: {prompt}")  # type: ignore[attr-defined]
    except DeepSeekError as e:
        raise MoodParseError(f"DeepSeek unavailable: {e.detail}") from e
    if not isinstance(data, dict):
        raise MoodParseError("mood parse was not an object")

    anchors: list[str] = []
    anchor_ids: list[int] = []
    for title in data.get("anchors") or []:
        name = str(title).strip()
        if not name or name in anchors:
            continue
        try:
            hits = tmdb.search(name, None)
        except TmdbError:
            hits = []
        if hits:
            anchors.append(name)
            anchor_ids.append(hits[0].tmdb_id)

    genres = tuple(dict.fromkeys(str(g).strip().lower() for g in data.get("genres") or [] if str(g).strip()))
    genres = tuple(g for g in genres if g in GENRE_IDS)

    keywords: list[tuple[int, str]] = []
    seen_kw: set[int] = set()
    for name in data.get("keywords") or []:
        text = str(name).strip()
        if not text:
            continue
        try:
            kid = tmdb.search_keyword(text)
        except TmdbError:
            kid = None
        if kid is not None and kid not in seen_kw:
            seen_kw.add(kid)
            keywords.append((kid, text))

    era_raw = data.get("era")
    era: tuple[int | None, int | None] | None = None
    if isinstance(era_raw, dict):
        lo, hi = _as_year(era_raw.get("from")), _as_year(era_raw.get("to"))
        if lo is not None or hi is not None:
            if lo is not None and hi is not None and lo > hi:
                lo, hi = hi, lo
            era = (lo, hi)

    countries_raw = data.get("country")
    countries = (
        (str(countries_raw).strip().upper(),)
        if isinstance(countries_raw, str) and len(str(countries_raw).strip()) == 2
        else ()
    )
    popularity = data.get("popularity")
    popularity = popularity if popularity in ("classic", "popular") else None
    vibe = str(data.get("vibe")).strip() if data.get("vibe") else None
    if not (anchors or genres or keywords or era or vibe):
        raise MoodParseError("couldn't understand that mood")
    return MoodQuery(
        anchors=tuple(anchors),
        anchor_ids=tuple(anchor_ids),
        genres=genres,
        keywords=tuple(keywords),
        era=era,
        runtime_max=_as_int(data.get("runtime")),
        countries=countries,
        popularity=popularity,
        vibe=vibe,
    )
```

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_reco_mood.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/tvhub/reco/mood.py tests/test_reco_mood.py
git commit -m "feat: parse mood prompts into MoodQuery (#194)"
```

---

### Task 4: Filters, loosening, mood-fit scoring

**Files:**
- Modify: `src/tvhub/reco/mood.py`
- Test: `tests/test_reco_mood.py`

**Interfaces:**
- Produces: `LOOSEN_ORDER = ("vibe", "keywords", "era")`, `filters_ok(meta, query, loosened) -> bool`, `loosened_era(query) -> tuple[int | None, int | None] | None`, `loosen_label(query, step) -> str`, `blend(fit, mood_fit) -> float`, `mood_fit_scores(metas, query, anchor_texts, embedder) -> dict[int, float]`.

- [ ] **Step 1: Write failing tests**

Add to `tests/test_reco_mood.py`:

```python
from tvhub.library import FilmMeta
from tvhub.reco.mood import blend, filters_ok, loosen_label, loosened_era, mood_fit_scores
from fake_embedder import FakeEmbedder  # existing test helper: fake embedder


def meta(tmdb_id, genres, year, keywords=((99, "zombie"),), runtime=None, countries=()):
    return FilmMeta(
        tmdb_id, (), (), tuple(keywords), tuple(genres), f"{year}-01-01", 7.0, 500,
        None, runtime, tuple(countries),
    )


def test_filters_genre_era_keyword_runtime_country():
    q = MoodQuery(genres=("horror",), era=(1950, 1959), keywords=((99, "zombie"),),
                  runtime_max=120, countries=("US",))
    assert filters_ok(meta(1, ["Horror"], 1955, runtime=100, countries=("US",)), q, frozenset())
    assert not filters_ok(meta(2, ["Comedy"], 1955), q, frozenset())
    assert not filters_ok(meta(3, ["Horror"], 1960), q, frozenset())
    assert not filters_ok(meta(4, ["Horror"], 1955, keywords=((1, "other"),)), q, frozenset())
    assert not filters_ok(meta(5, ["Horror"], 1955, runtime=150), q, frozenset())
    assert not filters_ok(meta(6, ["Horror"], 1955, countries=("FR",)), q, frozenset())


def test_loosening_order_and_labels():
    q = MoodQuery(era=(1950, 1959), keywords=((99, "zombie"),), vibe="tense")
    assert loosen_label(q, "vibe") == "vibe dropped"
    assert loosen_label(q, "keywords") == "keywords relaxed"
    assert loosen_label(q, "era") == "era widened to 1945–64"
    assert loosened_era(q) == (1945, 1964)
    loose = frozenset({"vibe", "keywords"})
    assert filters_ok(meta(1, [], 1955, keywords=()), q, loose)
    assert not filters_ok(meta(1, [], 1944, keywords=()), q, frozenset({"vibe", "keywords", "era"}))


def test_blend_and_mood_fit():
    assert blend(80.0, 40.0) == 68.0
    q = MoodQuery(anchors=("Anchor",), anchor_ids=(1,), vibe="tense")
    metas = {10: meta(10, ["Horror"], 2000)}
    scores = mood_fit_scores(metas, q, ["Anchor"], FakeEmbedder())
    assert 0.0 <= scores[10] <= 100.0
```

(If `tests/fake_embedder.py` has a different constructor, read it first and use its `embed` interface; it returns an `np.ndarray` of rows.)

- [ ] **Step 2: Run and see failure**

Run: `uv run pytest tests/test_reco_mood.py -q`
Expected: FAIL (names missing).

- [ ] **Step 3: Implement in `src/tvhub/reco/mood.py`**

```python
LOOSEN_ORDER: tuple[str, ...] = ("vibe", "keywords", "era")


def loosened_era(query: MoodQuery) -> tuple[int | None, int | None] | None:
    if query.era is None:
        return None
    lo, hi = query.era
    return (lo - 5 if lo is not None else None, hi + 5 if hi is not None else None)


def loosen_label(query: MoodQuery, step: str) -> str:
    if step == "vibe":
        return "vibe dropped"
    if step == "keywords":
        return "keywords relaxed"
    lo, hi = loosened_era(query) or (None, None)
    return f"era widened to {lo}" if hi is None else (
        f"era widened to {hi}" if lo is None else f"era widened to {lo}–{hi}"
    )


def _year(meta: FilmMeta) -> int | None:
    if meta.release_date and meta.release_date[:4].isdigit():
        return int(meta.release_date[:4])
    return None


def filters_ok(meta: FilmMeta, query: MoodQuery, loosened: frozenset[str]) -> bool:
    if query.genres:
        have = {g.lower() for g in meta.genres}
        if not all(g in have for g in query.genres):
            return False
    era = loosened_era(query) if "era" in loosened else query.era
    if era is not None:
        year = _year(meta)
        lo, hi = era
        if year is None:
            return False
        if lo is not None and year < lo:
            return False
        if hi is not None and year > hi:
            return False
    if query.keywords and "keywords" not in loosened:
        have_kw = {kid for kid, _ in meta.keywords}
        if not any(kid in have_kw for kid, _ in query.keywords):
            return False
    if query.runtime_max is not None:
        if meta.runtime is None or meta.runtime > query.runtime_max:
            return False
    if query.countries:
        if not all(c in meta.countries for c in query.countries):
            return False
    return True


def blend(fit: float, mood_fit: float) -> float:
    return round(0.7 * fit + 0.3 * mood_fit, 1)


def mood_fit_scores(
    metas: dict[int, FilmMeta],
    query: MoodQuery,
    anchor_texts: list[str],
    embedder,
) -> dict[int, float]:
    """100 * mean(cosine to best anchor, cosine to vibe), clamped to 0..100."""
    mood_texts = list(anchor_texts) + ([query.vibe] if query.vibe else [])
    if not mood_texts or not metas:
        return {tmdb_id: 0.0 for tmdb_id in metas}
    from .embed import film_text

    texts = [film_text(m) for m in metas.values()]
    vectors = embedder.embed(texts + mood_texts)
    film_vecs = vectors[: len(texts)]
    mood_vecs = vectors[len(texts):]
    n_anchor = len(anchor_texts)
    out: dict[int, float] = {}
    for row, tmdb_id in enumerate(metas):
        terms: list[float] = []
        if n_anchor:
            terms.append(float(max(0.0, float(film_vecs[row] @ mood_vecs[j]) for j in range(n_anchor))))
        if query.vibe:
            terms.append(float(max(0.0, float(film_vecs[row] @ mood_vecs[-1]))))
        out[tmdb_id] = round(100.0 * sum(terms) / len(terms), 1) if terms else 0.0
    return out
```

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_reco_mood.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/tvhub/reco/mood.py tests/test_reco_mood.py
git commit -m "feat: mood filters, loosening and mood-fit score (#194)"
```

---

### Task 5: Mood retrieval

**Files:**
- Modify: `src/tvhub/pools.py`
- Test: `tests/test_pools.py`

**Interfaces:**
- Produces: `gather_mood(tmdb, query, excluded_tmdb, page=1) -> dict[int, TmdbMovie] | None` (None when every TMDB call failed).

- [ ] **Step 1: Write failing test**

Add to `tests/test_pools.py`:

```python
from tvhub.reco.mood import MoodQuery
from tvhub.pools import gather_mood


def test_gather_mood_uses_anchors_and_constraints():
    tmdb = StubTmdb()
    tmdb.recs[10] = [TmdbMovie(101, "Neighbour", 2006)]
    tmdb.discover_results = [TmdbMovie(102, "Classic Horror", 1955)]
    q = MoodQuery(anchors=("Anchor Film",), anchor_ids=(10,), genres=("horror",),
                  keywords=((99, "zombie"),), era=(1950, 1959))
    out = gather_mood(tmdb, q, excluded_tmdb=set())
    assert set(out or {}) == {101, 102}
    call = tmdb.discover_calls[-1]
    assert call["genre_ids"] == [27]
    assert call["year_from"] == 1950 and call["year_to"] == 1959
    assert call["keyword_ids"] == [99]


def test_gather_mood_filters_exclusions_and_returns_none_on_failure():
    tmdb = StubTmdb()
    tmdb.fail = True
    q = MoodQuery(genres=("horror",))
    assert gather_mood(tmdb, q, excluded_tmdb=set()) is None
```

- [ ] **Step 2: Run and see failure**

Run: `uv run pytest tests/test_pools.py -k gather_mood -q`
Expected: FAIL (import error).

- [ ] **Step 3: Implement `gather_mood` in `src/tvhub/pools.py`**

```python
def gather_mood(
    tmdb: Tmdb,
    query,
    excluded_tmdb: set[int],
    page: int = 1,
) -> dict[int, TmdbMovie] | None:
    """Gather candidates for a mood: anchor recommendations plus constrained discover."""
    meta: dict[int, TmdbMovie] = {}
    any_ok = False

    def keep(movies: list[TmdbMovie]) -> None:
        for m in movies:
            if m.tmdb_id not in excluded_tmdb:
                meta.setdefault(m.tmdb_id, m)

    for anchor_id in query.anchor_ids[:5]:
        try:
            found = tmdb.recommendations(anchor_id, page)
        except TmdbError as e:
            log.warning("TMDB anchor %s skipped: %s", anchor_id, e)
            continue
        any_ok = True
        keep(found)

    genre_ids = tuple(GENRE_IDS[g] for g in query.genres if g in GENRE_IDS)
    keyword_ids = tuple(kid for kid, _ in query.keywords)
    year_from = query.era[0] if query.era else None
    year_to = query.era[1] if query.era else None
    sort_by = "vote_count.desc" if query.popularity == "classic" else "popularity.desc"
    min_votes = 200 if query.popularity == "classic" else 50

    variant_calls: list[dict] = []
    if genre_ids or keyword_ids or query.era:
        variant_calls.append(dict(
            genre_ids=genre_ids, keyword_ids=keyword_ids, year_from=year_from, year_to=year_to,
            countries=query.countries, runtime_max=query.runtime_max, sort_by=sort_by, min_votes=min_votes,
        ))
        if genre_ids and keyword_ids:
            variant_calls.append(dict(
                genre_ids=genre_ids, year_from=year_from, year_to=year_to,
                sort_by=sort_by, min_votes=min_votes,
            ))
    elif query.countries or query.runtime_max:
        variant_calls.append(dict(
            countries=query.countries, runtime_max=query.runtime_max, sort_by=sort_by, min_votes=min_votes,
        ))
    for call in variant_calls:
        for p in range(1, DISCOVER_PAGES + 1):
            try:
                found = tmdb.discover_mood(**call, page=p)
            except TmdbError as e:
                log.warning("TMDB mood discover skipped: %s", e)
                break
            any_ok = True
            keep(found)
    if not any_ok:
        return None
    return meta
```

Import `GENRE_IDS` from `tvhub.reco.mood` at module top (check for circular import: `reco/mood.py` imports `library`, `tmdb`, `deepseek`; `pools` importing `reco.mood` is fine, but `reco/__init__.py` may import things—if circular, import inside the function).

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_pools.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/tvhub/pools.py tests/test_pools.py
git commit -m "feat: mood candidate retrieval from anchors and discover (#194)"
```

---

### Task 6: Engine mood lifecycle

**Files:**
- Modify: `src/tvhub/recommend.py`
- Test: `tests/test_recommend.py`

**Interfaces:**
- Produces engine methods: `set_mood(prompt, once) -> dict`, `run_mood() -> None`, `clear_mood() -> dict`, `latest()` adds `"mood"` key, `_refill` accepts `query: MoodQuery | None` for the mood branch, `_surface(batch_id=None, *, pool="normal", mood=None)`, `feedback` clears one-set moods.

- [ ] **Step 1: Write failing engine tests**

Add to `tests/test_recommend.py` (mirror the helpers already in that file):

```python
MOOD_PARSE = {
    "anchors": [], "genres": ["horror"], "keywords": [], "era": None,
    "vibe": "scary",
}
MOOD_RANK = {"ranking": {"gem": [{"id": 101, "reason": "fits your mood"}]}}


NORMAL_RESPONSES = [
    {"proposals": [{"title": "Alpha", "year": 2000, "reason": "x"}]},
    {"ranking": {"gem": [{"id": 101, "reason": "normal reason"}]}},
]


def mood_engine(tmp_path, responses=None):
    tmdb = StubTmdb()
    tmdb.movies[1] = make_details(1, "Seed", 1990, votes=1000)
    alpha = add_movie(tmdb, 101, "Alpha", 2000, votes=600, avg=8.5)
    tmdb.movies[101] = replace(tmdb.movies[101], genres=("Horror",))
    tmdb.recs[1] = [alpha]
    tmdb.discover_results = [alpha]
    llm = FakeLLM(responses or [MOOD_PARSE, MOOD_RANK])
    engine, tmdb, jw = make_engine(tmp_path, llm, tmdb=tmdb)
    seed_film(tmp_path, 1, "Seed", 1990)
    return engine, tmdb, jw, llm


def test_set_mood_builds_mood_batch_and_pool(tmp_path):
    engine, tmdb, jw, llm = mood_engine(tmp_path)
    engine.set_mood("scary horror", once=False)
    engine.run_mood()
    result = engine.latest()
    assert result["mood"]["status"] == "ok"
    assert result["mood"]["prompt"] == "scary horror"
    assert result["batch"]["mood"] == "scary horror"
    assert [i["title"] for i in result["items"]] == ["Alpha"]


def test_clear_mood_returns_to_normal_pool(tmp_path):
    engine, tmdb, jw, llm = mood_engine(tmp_path, NORMAL_RESPONSES + [MOOD_PARSE, MOOD_RANK])
    engine.refresh()  # normal batch and pool
    normal_title = engine.latest()["items"][0]["title"]
    engine.set_mood("scary horror", once=False)
    engine.run_mood()
    assert engine.latest()["batch"]["mood"] == "scary horror"
    after = engine.clear_mood()
    assert after["mood"] is None
    assert after["batch"]["mood"] is None
    assert after["items"][0]["title"] == normal_title


def test_mood_parse_error_leaves_feed_untouched(tmp_path):
    tmdb = StubTmdb()
    alpha = add_movie(tmdb, 101, "Alpha", 2000, votes=600, avg=8.5)
    tmdb.recs[1] = [alpha]
    llm = FakeLLM([NORMAL_RESPONSES[0], NORMAL_RESPONSES[1], DeepSeekError("down")])
    engine, tmdb, jw = make_engine(tmp_path, llm, tmdb=tmdb)
    seed_film(tmp_path, 1, "Seed", 1990)
    engine.refresh()
    before = engine.latest()
    engine.set_mood("horror like X", once=False)
    engine.run_mood()
    now = engine.latest()
    assert now["mood"]["status"] == "error"
    assert "DeepSeek" in now["mood"]["error"] or "unavailable" in now["mood"]["error"]
    assert now["batch"]["id"] == before["batch"]["id"]


def test_once_mood_clears_after_all_items_answered(tmp_path):
    engine, tmdb, jw, llm = mood_engine(tmp_path)
    engine.set_mood("scary horror", once=True)
    engine.run_mood()
    item_id = engine.latest()["items"][0]["id"]
    engine.feedback(item_id, "dismissed")
    result = engine.latest()
    assert result["mood"] is None
```

`StubTmdb.discover_mood` (Task 2) returns `self.discover_results` for every call and records its params in `self.discover_calls`. `make_engine` already uses `chunk_size=1, pool_floor=1`. Add `from dataclasses import replace` to `tests/test_recommend.py` if not already imported.

- [ ] **Step 2: Run and see failure**

Run: `uv run pytest tests/test_recommend.py -k mood -q`
Expected: FAIL (`set_mood` missing).

- [ ] **Step 3: Implement in `src/tvhub/recommend.py`**

Imports: `from .reco.mood import LOOSEN_ORDER, MoodParseError, MoodQuery, blend, filters_ok, loosen_label, mood_fit_scores, parse_query`.

1. `set_mood`:

```python
def set_mood(self, prompt: str, once: bool = False) -> dict:
    self.llm.require_key()
    prompt = prompt.strip()
    if not prompt:
        raise ValueError("mood prompt required")
    self._return_undrained_to_pool()
    with self._db() as conn:
        self._fail_interrupted(conn)
        library.clear_mood_pool(conn)
        library.put_mood(conn, prompt, once, self.now())
    return {"mood": self._mood_payload()}
```

2. `run_mood` (called as background task):

```python
def run_mood(self) -> None:
    with self._db() as conn:
        row = library.get_mood(conn)
    if row is None:
        return
    prompt, started = row["prompt"], row["created_at"]
    try:
        query = parse_query(self.llm, prompt, self.tmdb)
        with self._db() as conn:
            current = library.get_mood(conn)
            if current is None or current["created_at"] != started:
                return
            library.update_mood(conn, status="filling", parsed=query.to_json())
        loosened = self._refill_mood(query, prompt, started)
        with self._db() as conn:
            current = library.get_mood(conn)
            if current is None or current["created_at"] != started:
                return
            library.update_mood(conn, status="ok", loosened=json.dumps(loosened), error="")
    except (MoodParseError, ValueError) as e:
        self._fail_mood(started, str(e))
    except Exception as e:
        log.warning("mood refill failed: %s", e)
        self._fail_mood(started, str(e))


def _fail_mood(self, started: str, error: str) -> None:
    with self._db() as conn:
        current = library.get_mood(conn)
        if current is not None and current["created_at"] == started:
            library.update_mood(conn, status="error", error=error)
            library.clear_mood_pool(conn)


def clear_mood(self) -> dict:
    with self._db() as conn:
        library.delete_mood(conn)
        library.clear_mood_pool(conn)
    return self.latest()
```

3. `_mood_payload()`:

```python
def _mood_payload(self) -> dict | None:
    with self._db() as conn:
        row = library.get_mood(conn)
    if row is None:
        return None
    parsed = json.loads(row["parsed_json"]) if row["parsed_json"] else None
    return {
        "prompt": row["prompt"],
        "once": bool(row["once"]),
        "parsed": parsed,
        "loosened": json.loads(row["loosened_json"] or "[]"),
        "status": row["status"],
        "error": row["error"] or None,
    }
```

4. `_refill_mood(query, prompt, started)`: gather, filter/loosen, score, then bank using a shared helper.

- Candidate construction: call `gather_mood(self.tmdb, query, excluded_tmdb)`. None → raise ValueError("TMDB unavailable: cannot refill the mood pool"). Add anchor neighbour candidates when `self.neighbors` and `query.anchor_ids`: `neighbour_candidates((self.neighbors.for_film(t) for t in query.anchor_ids[:12]), PER_SEED)`.
- Fill meta `self._fill_meta(list(movies) + list(neighbour_ids))`.
- Build `metas` dict tmdb_id→FilmMeta; find smallest `k` where loosening steps `LOOSEN_ORDER[:k]` yield `len([m for m in metas if filters_ok(m, query, loose)]) >= self.config.chunk_size`; `loosened = [loosen_label(query, s) for s in LOOSEN_ORDER[:k]]`; if no k works, raise ValueError("nothing available for that mood").
- Metas filtered; classify slot via `classify(meta, today, self.config)`; skip `slot is None`.
- Taste fits: `self._ranker(diary_films)` or `normalized_fits(list(metas.values()), weights)` (reuse `_diary_films` + `build_weights`).
- Mood-fit: anchor texts = `[f"{title}" for title in query.anchors]`; embedder: reuse `self.neighbors.embedder` if available else `FastEmbedder()`; compute `mood_fit_scores(filtered_metas, query, anchor_texts, embedder)`. If `"vibe"` loosened, pass a query with `vibe=None` (`replace(query, vibe=None)`; import `dataclasses.replace` already imported).
- Candidate with `taste=blend(fit, mood_fit)` so `code_score` is the blend. Set `source="tmdb"`.
- Bank availability loop: extract the existing availability/bank section of `_refill` (from `existing_pool_tmdb = set()` through the `banked` loop, currently `recommend.py:1009-1088`) into `_bank_candidates(self, candidates, *, pool, degraded, drops, existing_pool)` that does everything through banking into `banked` list with `pool` stamped on each `PoolRow`; both `_refill` and `_refill_mood` call it. Then `_rank_pool(banked, degraded=degraded, mood_context=f"Mood: {prompt}")` and `library.bank_pool_films`.
- `_rank_pool` gains optional `mood_context: str | None = None`; when set, append `f"\nMood: {mood_context}"` to the user prompt in `_rank` (add `extra` param to `_rank`).

5. `latest()`:
- Fetch mood payload and row. If mood row exists with status `parsing`/`filling` → `status = "running"` and `running_since = mood.created_at` (do not drain while filling).
- If mood active with status `ok` and current chunk drained: call `_claim_drain_batch()` (create batch with `library.create_recommendation_batch(conn, self.now(), self.config.model)`), surface pool `"mood"` and stamp `recommendation_batch.mood = mood["prompt"]` via `library.set_batch_mood(conn, batch_id, mood["prompt"])` (new helper in library: `UPDATE recommendation_batch SET mood = ? WHERE id = ?`).
- When no mood row → pool `"normal"`.
- Include `"mood": mood_payload` in all return dicts.

6. `_surface(..., pool="normal")`: `library.pool_films(conn, fresh_after, pool=pool)`; `_queue_size(pool)`.

7. `feedback`: after `set_recommendation_feedback`, if item's batch has mood and no unanswered item remains, delete mood (only when `once`): read `mood_row`; `has_mood, remaining = library.mood_batch_item_remaining(conn, item_id)`; if `has_mood and not remaining and mood_row is not None and mood_row["once"]`: `library.delete_mood(conn); library.clear_mood_pool(conn)`.

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_recommend.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/tvhub/recommend.py tests/test_recommend.py
git commit -m "feat: engine mood refill, pool and one-set clearing (#194)"
```

---

### Task 7: API and core endpoints

**Files:**
- Modify: `src/tvhub/core.py`, `src/tvhub/api.py`
- Test: `tests/test_recommend_api.py`

**Interfaces:**
- Produces: `Hub.set_recommendation_mood(prompt, once) -> dict`, `Hub.clear_recommendation_mood() -> dict`, `Hub.run_recommendation_mood() -> None`; HTTP `POST /api/recommendations/mood` (202), `DELETE /api/recommendations/mood`; `GET /api/recommendations` includes `mood`.

- [ ] **Step 1: Write failing API test**

Add to `tests/test_recommend_api.py`:

```python
MOOD_PARSE = {
    "anchors": [], "genres": ["horror"], "keywords": [], "era": {"from": 1950, "to": 1959},
    "vibe": "classic",
}
MOOD_RANK = {"ranking": {"gem": [{"id": 101, "reason": "fits your mood"}]}}


def test_mood_endpoints_set_list_and_clear(tmp_path: Path) -> None:
    client = make_client(tmp_path, FakeLLM([MOOD_PARSE, MOOD_RANK]), [])
    resp = client.post("/api/recommendations/mood", json={"prompt": "classic 50s movies", "once": False})
    assert resp.status_code == 202
    assert resp.json()["mood"]["status"] in ("parsing", "filling", "ok")
    got = client.get("/api/recommendations").json()
    assert got["mood"]["prompt"] == "classic 50s movies"
    assert got["mood"]["status"] == "ok"  # TestClient runs the background task before returning
    cleared = client.delete("/api/recommendations/mood")
    assert cleared.status_code == 200
    assert cleared.json()["mood"] is None
```

`make_tmdb` in this file does not set `discover_results`; add `tmdb.discover_results = [TmdbMovie(101, "Alpha", 2000, 8.5, 600, "2000-01-01")]` before its `return`.

- [ ] **Step 2: Run and see failure**

Run: `uv run pytest tests/test_recommend_api.py::test_mood_endpoints_set_list_and_clear -q`
Expected: FAIL (404).

- [ ] **Step 3: Implement**

`src/tvhub/core.py` near the other recommendation methods:

```python
def set_recommendation_mood(self, prompt: str, once: bool) -> dict:
    return self.recommender.set_mood(prompt, once)

def run_recommendation_mood(self) -> None:
    try:
        self.recommender.run_mood()
    except Exception:
        log.exception("recommendation mood failed")

def clear_recommendation_mood(self) -> dict:
    return self.recommender.clear_mood()
```

`src/tvhub/api.py`:

```python
class MoodBody(BaseModel):
    prompt: str
    once: bool = False

@app.post("/api/recommendations/mood", status_code=202)
def set_recommendation_mood(body: MoodBody, background: BackgroundTasks) -> dict:
    result = hub.set_recommendation_mood(body.prompt, body.once)
    background.add_task(hub.run_recommendation_mood)
    return result

@app.delete("/api/recommendations/mood")
def clear_recommendation_mood() -> dict:
    return hub.clear_recommendation_mood()
```

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_recommend_api.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/tvhub/core.py src/tvhub/api.py tests/test_recommend_api.py
git commit -m "feat: mood endpoints on recommendations API (#194)"
```

---

### Task 8: Frontend mood row and chip

**Files:**
- Modify: `frontend/src/lib/api.ts`
- Modify: `frontend/src/lib/Recommended.svelte`

**Interfaces:**
- Consumes: `GET/POST/DELETE /api/recommendations/mood`.
- Produces: `MoodState` type, `Recommendations.mood`, `api.setMood`, `api.clearMood`.

- [ ] **Step 1: Add types and calls in `api.ts`**

```ts
export type MoodState = {
  prompt: string;
  once: boolean;
  parsed: {
    anchors: string[];
    genres: string[];
    keywords: [number, string][];
    era: [number | null, number | null] | null;
    runtime_max: number | null;
    countries: string[];
    popularity: string | null;
    vibe: string | null;
  } | null;
  loosened: string[];
  status: 'parsing' | 'filling' | 'ok' | 'error';
  error: string | null;
};
```

Add `mood: MoodState | null;` to `Recommendations`. In the `api` object:

```ts
setMood: (prompt: string, once: boolean) =>
  call<{ mood: MoodState }>('POST', '/api/recommendations/mood', { prompt, once }),
clearMood: () => call<Recommendations>('DELETE', '/api/recommendations/mood'),
```

- [ ] **Step 2: Add UI to `Recommended.svelte`**

Script additions:

```ts
let moodOpen = $state(false);
let moodPrompt = $state('');
let moodOnce = $state(false);
const mood = $derived(data?.mood ?? null);
const moodBusy = $derived(mood?.status === 'parsing' || mood?.status === 'filling');

async function submitMood() {
  const prompt = moodPrompt.trim();
  if (!prompt || building) return;
  error = null;
  try {
    await api.setMood(prompt, moodOnce);
    moodOpen = false;
    moodPrompt = '';
    recommendedCache.data = null;
    await waitUntilDone();
  } catch (e) {
    error = describe(e);
  }
}

async function clearMood() {
  error = null;
  try {
    recommendedCache.data = null;
    await load();
    await api.clearMood().then((r) => { data = r; recommendedCache.data = r; });
  } catch (e) {
    error = describe(e);
  }
}
```

Markup above the cards (after `<ContinueWatching />` and before the first card / `{#if why}`):

```svelte
<div class="card mood">
  {#if mood}
    <div class="chip">
      <span>
        Mood: <strong>{mood.prompt}</strong>
        {#if moodBusy}· finding films…{/if}
        {#if mood.status === 'error'}· {mood.error ?? 'failed'}{/if}
        {#if mood.loosened.length}· {mood.loosened.join(', ')}{/if}
      </span>
      <button class="ghost" aria-label="Clear mood" onclick={clearMood}>✕</button>
    </div>
    {#if mood.parsed}
      <p class="muted">
        {#if mood.parsed.anchors.length}like {mood.parsed.anchors.join(', ')}{/if}
        {#if mood.parsed.genres.length} · {mood.parsed.genres.join(', ')}{/if}
        {#if mood.parsed.era} · {mood.parsed.era[0] ?? ''}–{mood.parsed.era[1] ?? ''}{/if}
        {#if mood.parsed.vibe} · {mood.parsed.vibe}{/if}
      </p>
    {/if}
  {:else if moodOpen}
    <input placeholder="Mood (e.g. horror like Land of the Dead)" bind:value={moodPrompt} />
    <label><input type="checkbox" bind:checked={moodOnce} /> Just one set</label>
    <button class="primary" disabled={!moodPrompt.trim() || building} onclick={() => void submitMood()}>Go</button>
    <button class="ghost" onclick={() => (moodOpen = false)}>Cancel</button>
  {:else}
    <button class="ghost" onclick={() => (moodOpen = true)}>Set a mood</button>
  {/if}
</div>
```

Add minimal styles matching the file's existing `.card` classes (chip flex row, muted text). Keep the existing layout untouched otherwise.

- [ ] **Step 3: Run the frontend check**

Run: `cd frontend && npm run check`
Expected: no errors.

- [ ] **Step 4: Commit**

```bash
git add frontend/src/lib/api.ts frontend/src/lib/Recommended.svelte
git commit -m "feat: mood prompt field and chip on Recommended (#194)"
```

---

### Task 9: Full verification and live acceptance

- [ ] **Step 1: Run the touched Python test modules**

Run: `uv run pytest tests/test_migration.py tests/test_db.py tests/test_library.py tests/test_tmdb.py tests/test_pools.py tests/test_reco_mood.py tests/test_recommend.py tests/test_recommend_api.py -q`
Expected: PASS.

- [ ] **Step 2: Deploy and run the emulator**

Run `pwsh frontend/scripts/emulator.ps1` (per project rules), then on the Recommended screen:

1. `Set a mood` → "horror like *Land of the Dead*" with Keep. Verify the chip appears, the set contains horror films near that anchor, fit scores look sensible, and reasons mention the mood.
2. Set a mood "classic 50s movies". Verify the era/genre chip shows 1950–1959 and films match; if loosened, the chip names the loosening.
3. Tap ✕. Verify the normal feed returns immediately (no spinner, same set as before setting the mood).
4. Set "classic 50s movies" with **Just one set**, answer every card, and verify the mood clears itself and the normal feed returns.

- [ ] **Step 3: Report**

Report the pass/fail for each live check; if the 0.7/0.3 blend under- or over-weights the mood on either prompt, tune the constant in `reco/mood.py:blend` and re-run the two example prompts only.
