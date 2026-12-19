# Work without Letterboxd Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** tvhub runs end to end without Letterboxd. Its database owns films, the diary and reviews, and a weekly job copies new diary entries to Letterboxd.

**Architecture:**
- `film.id` becomes the only film identity. TMDB, JustWatch and Letterboxd ids are optional, unique references.
- TMDB supplies film details and the recommendation candidate pools; JustWatch keeps search, posters and offers.
- One new module, `lbsync.py`, is the only code that writes to Letterboxd. It runs from a weekly GitHub Action and, on demand, from the PC.

**Tech Stack:** Python 3.13, FastAPI, httpx, sqlite3 / libsql (Turso), pytest, uv; Svelte 5 + TypeScript; GitHub Actions; `lbd` (letterboxd-cli, `git+https://github.com/jamespheffernan/letterboxd-cli.git@bde41a5e39c1c5bc0feffcc45ad8e629d67408d9`) for the sync only.

**Spec:** `docs/superpowers/specs/2026-12-18-letterboxd-independence-design.md` (issue #54)

## How this plan iterates

There are six milestones. Each one is a separate PR that leaves tvhub fully working, and each ends with a **checkpoint**: something the user runs on real data. Start the next milestone only after the checkpoint passes.

| # | Milestone | Checkpoint |
|---|---|---|
| M1 | TMDB client + `tmdb_id` backfill | Dry run on the real database lists every match; the user reviews it, then applies |
| M2 | Schema v1: own identity, sync states, importer removed | Migration runs on a **Turso copy**; the app works against it unchanged; then production migrates |
| M3 | Film lookup through TMDB | With `lbd` disabled: search, open, play and log all work, and new films get details |
| M4 | Letterboxd sync | `letterboxd status/sync` on the PC; a real entry reaches Letterboxd; the GitHub workflow run passes |
| M5 | Recommendations without `lbd` | A refresh with `lbd` disabled produces a full batch from TMDB, DeepSeek and JustWatch |
| M6 | Remove Letterboxd from everything but the sync | Full test suite with no `lbd`; a whole session in the app with `lbd` off PATH |

## Global Constraints

- The tvhub database (Turso, shared by every device) is the source of truth. Search, lookup, play, logging, the diary and recommendations make **no** Letterboxd calls once M5 is done.
- `film.id` is the only film identity. `tmdb_id`, `justwatch_id` and `letterboxd_slug` are optional and `UNIQUE` (multiple NULLs allowed).
- `library.find_or_create_film` is the only code that inserts film rows from M3 on.
- Diary sync states: exactly `pending`, `syncing`, `synced`, `failed`, `dirty`, `deleted`.
- A sync posts an entry only after claiming it with `UPDATE … WHERE lb_sync_state IN ('pending','failed')` and getting `rowcount == 1`. Claims older than 10 minutes go back to `pending`.
- The weekly cron is `0 13 * * 1` (Monday 13:00 UTC), `concurrency: lb-sync`.
- Recommendation sources: `llm | tmdb | both`. Stored batches keep their `letterboxd` labels.
- TMDB key: `TMDB_API_KEY`, read from the environment first, then `.env`. A key longer than 40 characters is a v4 read token (`Authorization: Bearer`); otherwise it is a v3 key (`api_key=` query parameter).
- Secrets never go in git or chat.
- Tooling:
  - backend tests: `uv run pytest`;
  - frontend checks: `npm run check` in `frontend/`;
  - PowerShell, when needed: `pwsh`, never `powershell`.
- Before any migration of production: a Turso copy named `tvhub-backup-YYYYMMDD`, created from `tvhub`.

## Spec deviations (decided here; flag them at plan review)

1. **The backfill is a CLI command run before the migration** (M1), not a migration step. The migration stays pure SQL with no network calls, and the user reviews the matches before anything is written. The spec's output requirement (every match listed, unmatched films counted) is kept.
2. **`seen_film` also moves to `film_id`.** The spec's §3.1 rule ("every reference to a film uses `film_id`") requires it.
3. **Slug resolution for the sync keeps using `lbd web get /tmdb/{id}/`** (the existing `Letterboxd.slug_for_tmdb`), not an anonymous `httpx` GET. The sync only runs where `lbd` is installed anyway, and `lbd` is proven to get past Letterboxd's bot protection. `slug_for_tmdb` stays in `letterboxd.py` and only `lbsync.py` calls it.
4. **Diary edit and delete are added as API and library functions only** (`PATCH`/`DELETE /api/diary/{id}`). No UI exists today, and the spec doesn't ask for one.
5. **Schema extras in the same migration:**
   - `recommendation_batch.note`, for the "TMDB unavailable" note;
   - `recommendation_item.lbd_score` renamed `pool_score`, and its `letterboxd_slug` column dropped;
   - `diary_entry.letterboxd_url`, `post_state` and `synced_at` dropped (replaced by the `lb_*` columns);
   - the `import_run` table dropped;
   - a new `schema_version` table.
6. **The importer is removed in M2,** not with the other removals. It writes columns the migration drops.
7. **`?ref=tmdb:<id>` accepts optional `title` and `year` hints,** so a new film can still be created when TMDB is down (spec §4, "new films keep JustWatch's title, year and poster").
8. **The migration refuses to run if duplicate external ids exist,** instead of merging rows. Checked against production on 2026-12-18:
   - 0 duplicate `tmdb_id` and 0 duplicate `justwatch_id`;
   - every exclusion and `seen_film` slug has a film row;
   - 809 films, 478 without `tmdb_id`.

## File Structure

| File | Responsibility | Milestone |
|---|---|---|
| `src/tvhub/tmdb.py` | TMDB HTTP client | M1 (new) |
| `src/tvhub/backfill.py` | Match films without `tmdb_id` | M1 (new) |
| `src/tvhub/cli/films.py` | `tvhub films backfill-tmdb` | M1 (new) |
| `src/tvhub/config.py` | `tmdb_api_key`, `letterboxd_sync`; drop `lbd_pages` | M1, M4, M5 |
| `src/tvhub/db.py` | New `SCHEMA`, `schema_version`, `migrate_v1` | M2 |
| `src/tvhub/library.py` | Queries by `film_id`; `find_or_create_film`; sync queries | M2–M4 |
| `src/tvhub/core.py` | `Hub`: lookup by id/TMDB, logging without posting, sync wiring | M2–M4 |
| `src/tvhub/recommend.py` | Engine without `lbd` | M2, M5 |
| `src/tvhub/pools.py` | TMDB *For you* + *Acclaimed* candidate pools | M5 (new) |
| `src/tvhub/lbsync.py` | Letterboxd sync | M4 (new) |
| `src/tvhub/cli/letterboxd.py` | `tvhub letterboxd sync/status` (replaces `cli/lb.py`) | M4 |
| `src/tvhub/api.py` | Routes | M2–M4 |
| `src/tvhub/importer.py`, `tests/test_importer.py` | — | M2 (deleted) |
| `.github/workflows/letterboxd-sync.yml` | Weekly sync | M4 (new) |
| `frontend/src/lib/api.ts`, `App.svelte`, `Playlists.svelte`, `Recommended.svelte`, `LogForm.svelte`, `Diary.svelte` | UI | M2–M5 |
| `tests/stub_tmdb.py` | In-memory TMDB for tests | M1 (new) |
| `tests/fixtures/schema_v0.sql` | Pre-migration schema | M2 (new) |

---

# M1 — TMDB client and `tmdb_id` backfill

### Task 1: TMDB client and config key

**Files:**
- Create: `src/tvhub/tmdb.py`, `tests/test_tmdb.py`, `tests/stub_tmdb.py`
- Modify: `src/tvhub/config.py`, `src/tvhub/cli/common.py`, `tests/test_config.py`

**Interfaces:**
- Produces:
  - `tmdb.TmdbError(Exception)`, `tmdb.TmdbUnavailable(TmdbError)`
  - `tmdb.TmdbMovie(tmdb_id: int, title: str, year: int | None, vote_average: float = 0.0, vote_count: int = 0)`
  - `tmdb.TmdbDetails(tmdb_id, title, year, runtime: int | None, director: str | None, collection_id: int | None, directors: tuple[tuple[int, str], ...], cast: tuple[tuple[int, str], ...])`
  - `tmdb.Tmdb(api_key: str | None, *, transport: httpx.BaseTransport | None = None)` with methods:
    - `.search(title, year) -> list[TmdbMovie]`
    - `.details(tmdb_id) -> TmdbDetails`
    - `.recommendations(tmdb_id) -> list[TmdbMovie]`
    - `.top_rated(page) -> list[TmdbMovie]`
    - `.discover_with_person(person_id, min_votes) -> list[TmdbMovie]`
  - `Config.tmdb_api_key: str | None` (`repr=False`)
  - `cli.common.make_tmdb(config) -> Tmdb`
  - `tests/stub_tmdb.StubTmdb` with the same methods, backed by dicts

- [ ] **Step 1: Write the failing tests** — `tests/test_tmdb.py`:

```python
import httpx
import pytest

from tvhub.tmdb import Tmdb, TmdbError, TmdbUnavailable


def client(routes: dict[str, dict], seen: list[httpx.Request] | None = None, key: str = "v3key") -> Tmdb:
    def handle(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        body = routes.get(request.url.path)
        return httpx.Response(404, json={}) if body is None else httpx.Response(200, json=body)
    return Tmdb(key, transport=httpx.MockTransport(handle))


def test_search_parses_movies_and_years() -> None:
    tmdb = client({"/3/search/movie": {"results": [
        {"id": 603, "title": "The Matrix", "release_date": "1999-03-30", "vote_average": 8.2, "vote_count": 26000},
        {"id": 1, "title": "No Date", "release_date": ""},
    ]}})
    movies = tmdb.search("The Matrix", 1999)
    assert [(m.tmdb_id, m.title, m.year) for m in movies] == [(603, "The Matrix", 1999), (1, "No Date", None)]
    assert movies[0].vote_count == 26000


def test_v3_key_goes_in_query_v4_token_in_header() -> None:
    seen: list[httpx.Request] = []
    client({"/3/movie/top_rated": {"results": []}}, seen, key="short").top_rated(1)
    assert seen[0].url.params["api_key"] == "short"
    token = "x" * 41
    client({"/3/movie/top_rated": {"results": []}}, seen, key=token).top_rated(1)
    assert seen[1].headers["authorization"] == f"Bearer {token}"
    assert "api_key" not in seen[1].url.params


def test_details_with_credits() -> None:
    tmdb = client({"/3/movie/78": {
        "id": 78, "title": "Blade Runner", "release_date": "1982-06-25", "runtime": 117,
        "belongs_to_collection": {"id": 422837},
        "credits": {
            "crew": [{"id": 578, "name": "Ridley Scott", "job": "Director"}, {"id": 9, "name": "X", "job": "Writer"}],
            "cast": [{"id": 3, "name": "Harrison Ford"}, {"id": 4, "name": "Rutger Hauer"}],
        },
    }})
    d = tmdb.details(78)
    assert (d.title, d.year, d.runtime, d.director, d.collection_id) == ("Blade Runner", 1982, 117, "Ridley Scott", 422837)
    assert d.directors == ((578, "Ridley Scott"),)
    assert d.cast[:1] == ((3, "Harrison Ford"),)


def test_no_key_is_unavailable() -> None:
    with pytest.raises(TmdbUnavailable):
        Tmdb(None).search("x", None)


def test_http_errors_become_tmdb_error() -> None:
    with pytest.raises(TmdbError):
        client({}).details(1)
```

- [ ] **Step 2: Run, expect FAIL** — `uv run pytest tests/test_tmdb.py -v` → `ModuleNotFoundError: tvhub.tmdb`.

- [ ] **Step 3: Implement** `src/tvhub/tmdb.py`:

```python
"""TMDB (themoviedb.org) client: film details and recommendation candidates."""

from dataclasses import dataclass
from typing import Any

import httpx

BASE_URL = "https://api.themoviedb.org/3"
TIMEOUT_S = 15.0
CAST_LIMIT = 5


class TmdbError(Exception):
    pass


class TmdbUnavailable(TmdbError):
    """No TMDB API key is configured."""


@dataclass(frozen=True)
class TmdbMovie:
    tmdb_id: int
    title: str
    year: int | None
    vote_average: float = 0.0
    vote_count: int = 0


@dataclass(frozen=True)
class TmdbDetails:
    tmdb_id: int
    title: str
    year: int | None
    runtime: int | None
    director: str | None
    collection_id: int | None
    directors: tuple[tuple[int, str], ...] = ()
    cast: tuple[tuple[int, str], ...] = ()


def _year(release_date: str | None) -> int | None:
    return int(release_date[:4]) if release_date and release_date[:4].isdigit() else None


def _movie(raw: dict[str, Any]) -> TmdbMovie:
    return TmdbMovie(
        tmdb_id=int(raw["id"]),
        title=str(raw.get("title") or raw.get("original_title") or ""),
        year=_year(raw.get("release_date")),
        vote_average=float(raw.get("vote_average") or 0.0),
        vote_count=int(raw.get("vote_count") or 0),
    )


class Tmdb:
    def __init__(self, api_key: str | None, *, transport: httpx.BaseTransport | None = None) -> None:
        self.api_key = api_key
        headers = {"Authorization": f"Bearer {api_key}"} if api_key and len(api_key) > 40 else {}
        self._params = {"api_key": api_key} if api_key and not headers else {}
        self._http = httpx.Client(base_url=BASE_URL, headers=headers, timeout=TIMEOUT_S, transport=transport)

    def _get(self, path: str, **params: Any) -> dict[str, Any]:
        if not self.api_key:
            raise TmdbUnavailable("TMDB_API_KEY is not set")
        try:
            response = self._http.get(path, params={**self._params, **params})
        except httpx.HTTPError as e:
            raise TmdbError(f"GET {path}: {e}") from e
        if response.status_code == 401:
            raise TmdbError("TMDB rejected the API key")
        if response.status_code >= 400:
            raise TmdbError(f"GET {path} -> HTTP {response.status_code}")
        return response.json()

    def _movies(self, path: str, **params: Any) -> list[TmdbMovie]:
        return [_movie(r) for r in self._get(path, **params).get("results", []) if r.get("id")]

    def search(self, title: str, year: int | None) -> list[TmdbMovie]:
        params: dict[str, Any] = {"query": title}
        if year is not None:
            params["year"] = year
        return self._movies("/search/movie", **params)

    def details(self, tmdb_id: int) -> TmdbDetails:
        raw = self._get(f"/movie/{tmdb_id}", append_to_response="credits")
        credits = raw.get("credits") or {}
        directors = tuple((int(p["id"]), str(p["name"])) for p in credits.get("crew", []) if p.get("job") == "Director")
        cast = tuple((int(p["id"]), str(p["name"])) for p in credits.get("cast", [])[:CAST_LIMIT])
        collection = raw.get("belongs_to_collection") or {}
        return TmdbDetails(
            tmdb_id=int(raw["id"]),
            title=str(raw.get("title") or ""),
            year=_year(raw.get("release_date")),
            runtime=raw.get("runtime") or None,
            director=", ".join(name for _, name in directors) or None,
            collection_id=collection.get("id"),
            directors=directors,
            cast=cast,
        )

    def recommendations(self, tmdb_id: int) -> list[TmdbMovie]:
        return self._movies(f"/movie/{tmdb_id}/recommendations")

    def top_rated(self, page: int) -> list[TmdbMovie]:
        return self._movies("/movie/top_rated", page=page)

    def discover_with_person(self, person_id: int, min_votes: int) -> list[TmdbMovie]:
        return self._movies(
            "/discover/movie", with_people=person_id, sort_by="vote_average.desc", **{"vote_count.gte": min_votes}
        )
```

`tests/stub_tmdb.py`:

```python
from tvhub.tmdb import TmdbDetails, TmdbError, TmdbMovie


class StubTmdb:
    """In-memory TMDB. Set `fail = True` to make every call raise TmdbError."""

    def __init__(self) -> None:
        self.movies: dict[int, TmdbDetails] = {}
        self.search_results: dict[str, list[TmdbMovie]] = {}
        self.recs: dict[int, list[TmdbMovie]] = {}
        self.top: list[TmdbMovie] = []
        self.by_person: dict[int, list[TmdbMovie]] = {}
        self.fail = False
        self.calls: list[str] = []

    def _check(self, name: str) -> None:
        self.calls.append(name)
        if self.fail:
            raise TmdbError("stub failure")

    def search(self, title: str, year: int | None) -> list[TmdbMovie]:
        self._check("search")
        return self.search_results.get(title, [])

    def details(self, tmdb_id: int) -> TmdbDetails:
        self._check("details")
        if tmdb_id not in self.movies:
            raise TmdbError(f"no movie {tmdb_id}")
        return self.movies[tmdb_id]

    def recommendations(self, tmdb_id: int) -> list[TmdbMovie]:
        self._check("recommendations")
        return self.recs.get(tmdb_id, [])

    def top_rated(self, page: int) -> list[TmdbMovie]:
        self._check("top_rated")
        return self.top if page == 1 else []

    def discover_with_person(self, person_id: int, min_votes: int) -> list[TmdbMovie]:
        self._check("discover_with_person")
        return [m for m in self.by_person.get(person_id, []) if m.vote_count >= min_votes]
```

`config.py`:
- Add `tmdb_api_key: str | None = field(default=None, repr=False)` to `Config`.
- In `load_config`, read it with a helper `_secret(name, env_file) -> str | None` returning `os.environ.get(name) or read_dotenv(env_file).get(name) or None`, and set `tmdb_api_key=_secret("TMDB_API_KEY", env_file)`.
- The early `return Config()` for a missing file becomes `return Config(tmdb_api_key=_secret("TMDB_API_KEY", env_file))`.

Add a test to `tests/test_config.py`:

```python
def test_tmdb_key_from_env_not_in_repr(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("TMDB_API_KEY", "k123")
    path = tmp_path / "config.toml"
    path.write_text("", encoding="utf-8")
    config = load_config(path, env_file=tmp_path / ".env")
    assert config.tmdb_api_key == "k123"
    assert "k123" not in repr(config)
```

`cli/common.py`: `def make_tmdb(config: Config) -> Tmdb: return Tmdb(config.tmdb_api_key)`.

- [ ] **Step 4: Run, expect PASS** — `uv run pytest tests/test_tmdb.py tests/test_config.py -v`.
- [ ] **Step 5: Commit** — `feat(tmdb): TMDB client and TMDB_API_KEY config`.

### Task 2: Backfill command

**Files:**
- Create: `src/tvhub/backfill.py`, `src/tvhub/cli/films.py`, `tests/test_backfill.py`
- Modify: `src/tvhub/library.py`, `src/tvhub/cli/__init__.py` (register the `films` group the same way `recommend` is registered)

**Interfaces:**
- Consumes: `Tmdb.search`, `recommend.titles_match`.
- Produces:
  - `library.films_missing_tmdb(conn) -> list[Row]` (`id, title, year`)
  - `library.film_id_for_tmdb(conn, tmdb_id) -> int | None`
  - `library.set_film_tmdb_id(conn, film_id, tmdb_id) -> None`
  - `backfill.match_film(tmdb, title, year) -> TmdbMovie | None`
  - `backfill.backfill_tmdb(connect, tmdb, *, apply: bool) -> BackfillResult`
  - `BackfillResult(matched: list[Match], unmatched: list[tuple[int, str, int | None]], conflicts: list[tuple[Match, int]])`
  - `Match(film_id: int, title: str, year: int | None, tmdb_id: int, tmdb_title: str, tmdb_year: int | None)`
  - CLI: `tvhub films backfill-tmdb [--apply]`

- [ ] **Step 1: Write the failing tests** — `tests/test_backfill.py`:

```python
from contextlib import contextmanager
from pathlib import Path

from stub_tmdb import StubTmdb
from tvhub import db, library
from tvhub.backfill import backfill_tmdb, match_film
from tvhub.tmdb import TmdbMovie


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


def test_match_needs_year_within_one_or_matching_title() -> None:
    tmdb = StubTmdb()
    tmdb.search_results["Stalker"] = [TmdbMovie(1398, "Stalker", 1979)]
    tmdb.search_results["Nope"] = [TmdbMovie(5, "Something Else", 1950)]
    assert match_film(tmdb, "Stalker", 1980).tmdb_id == 1398
    assert match_film(tmdb, "Nope", 2022) is None
    assert match_film(tmdb, "Nope", None) is None


def test_backfill_dry_run_then_apply_and_conflicts(tmp_path: Path) -> None:
    connect = connect_factory(tmp_path / "t.db")
    with connect() as conn:
        a = library.ensure_film(conn, "stalker", "Stalker", 1979)
        b = library.ensure_film(conn, "stalker-dup", "Stalker", 1979)
        c = library.ensure_film(conn, "ghost", "Ghost Film", 2001)
    tmdb = StubTmdb()
    tmdb.search_results["Stalker"] = [TmdbMovie(1398, "Stalker", 1979)]

    dry = backfill_tmdb(connect, tmdb, apply=False)
    assert [m.film_id for m in dry.matched] == [a]
    assert [(m.film_id, other) for m, other in dry.conflicts] == [(b, a)]
    assert [u[0] for u in dry.unmatched] == [c]
    with connect() as conn:
        assert library.film_id_for_tmdb(conn, 1398) is None  # dry run wrote nothing

    backfill_tmdb(connect, tmdb, apply=True)
    with connect() as conn:
        assert library.film_id_for_tmdb(conn, 1398) == a
```

- [ ] **Step 2: Run, expect FAIL** — `uv run pytest tests/test_backfill.py -v`.

- [ ] **Step 3: Implement.** `library.py`:

```python
def films_missing_tmdb(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT id, title, year FROM film WHERE tmdb_id IS NULL ORDER BY id").fetchall()


def film_id_for_tmdb(conn: sqlite3.Connection, tmdb_id: int) -> int | None:
    row = conn.execute("SELECT id FROM film WHERE tmdb_id = ?", (tmdb_id,)).fetchone()
    return row["id"] if row else None


def set_film_tmdb_id(conn: sqlite3.Connection, film_id: int, tmdb_id: int) -> None:
    conn.execute("UPDATE film SET tmdb_id = ? WHERE id = ?", (tmdb_id, film_id))
```

`backfill.py`:

```python
"""One-off: give every film a TMDB id so TMDB can be the details source."""

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass, field

from . import library
from .recommend import titles_match
from .tmdb import Tmdb, TmdbMovie

SEARCH_DEPTH = 5


@dataclass(frozen=True)
class Match:
    film_id: int
    title: str
    year: int | None
    tmdb_id: int
    tmdb_title: str
    tmdb_year: int | None


@dataclass
class BackfillResult:
    matched: list[Match] = field(default_factory=list)
    unmatched: list[tuple[int, str, int | None]] = field(default_factory=list)
    conflicts: list[tuple[Match, int]] = field(default_factory=list)


def match_film(tmdb: Tmdb, title: str, year: int | None) -> TmdbMovie | None:
    hits = tmdb.search(title, year)[:SEARCH_DEPTH]
    for hit in hits:
        if titles_match(hit.title, title) and (year is None or hit.year is None or abs(hit.year - year) <= 1):
            return hit
    # Diary titles can be English while TMDB's is the original; trust a year-filtered top hit.
    if year is not None and hits and hits[0].year is not None and abs(hits[0].year - year) <= 1:
        return hits[0]
    return None


def backfill_tmdb(connect: Callable[[], AbstractContextManager], tmdb: Tmdb, *, apply: bool) -> BackfillResult:
    result = BackfillResult()
    with connect() as conn:
        films = library.films_missing_tmdb(conn)
    claimed: dict[int, int] = {}
    for film in films:
        hit = match_film(tmdb, film["title"], film["year"])
        if hit is None:
            result.unmatched.append((film["id"], film["title"], film["year"]))
            continue
        match = Match(film["id"], film["title"], film["year"], hit.tmdb_id, hit.title, hit.year)
        with connect() as conn:
            other = library.film_id_for_tmdb(conn, hit.tmdb_id) or claimed.get(hit.tmdb_id)
            if other is not None:
                result.conflicts.append((match, other))
                continue
            if apply:
                library.set_film_tmdb_id(conn, film["id"], hit.tmdb_id)
        claimed[hit.tmdb_id] = film["id"]
        result.matched.append(match)
    return result
```

`cli/films.py`:
- Register `films backfill-tmdb [--apply]`.
- Use `make_tmdb(config)` and a `connect` built from `db.connect(config.db_path, config.turso)`, with the same context-manager pattern as `Hub._db`.
- Print each match as `id  Title (1999) -> TMDB Title (1999) [603]`, then `UNMATCHED` and `CONFLICT` sections, then totals.
- Without `--apply`, end with `dry run: nothing written; re-run with --apply`.

- [ ] **Step 4: Run, expect PASS** — `uv run pytest tests/test_backfill.py -v`.
- [ ] **Step 5: Commit** — `feat: tvhub films backfill-tmdb`.

### ✅ Checkpoint M1 (production database, read-only first)

1. `uv run tvhub films backfill-tmdb > backfill.txt`, then show the user the totals and every line where the title differs from the TMDB title. Expected: about 478 candidates and a small unmatched list.
2. The user scans `backfill.txt` and names any wrong matches. Fix those by hand after applying, with a one-line `UPDATE film SET tmdb_id = <right id> WHERE id = <film id>` run through `tvhub`'s own connection (Python one-liner in the eval kernel).
3. `uv run tvhub films backfill-tmdb --apply`, then run it again; the second run lists only unmatched films.
4. Delete `backfill.txt` (it is not committed).

---

# M2 — Schema v1: own identity, sync states, importer removed

### Task 3: Turso table-rebuild probe (throwaway)

**Files:** none committed.

**Purpose:** confirm that the SQLite 12-step table rebuild works through the libsql embedded replica *before* writing the migration:
- `PRAGMA foreign_keys=OFF` outside a transaction;
- `BEGIN`, `CREATE TABLE x_new`, `INSERT … SELECT`, `DROP TABLE x`, `ALTER TABLE x_new RENAME TO x`, `COMMIT`;
- `PRAGMA foreign_key_check`.

- [ ] **Step 1: Create a scratch Turso database** with the Platform API. The token is `TURSO_PLATFORM_TOKEN` in `.env`; the org slug and group come from `GET /v1/organizations` and `GET /v1/organizations/{org}/databases/tvhub`.

```bash
export TURSO_PLATFORM_TOKEN=$(grep ^TURSO_PLATFORM_TOKEN= .env | cut -d= -f2-)
ORG=<org slug>; GROUP=<group of tvhub>
curl -s -X POST -H "Authorization: Bearer $TURSO_PLATFORM_TOKEN" -H "Content-Type: application/json" \
  -d "{\"name\":\"tvhub-probe\",\"group\":\"$GROUP\"}" https://api.turso.tech/v1/organizations/$ORG/databases | jq .database.Hostname
curl -s -X POST -H "Authorization: Bearer $TURSO_PLATFORM_TOKEN" \
  https://api.turso.tech/v1/organizations/$ORG/databases/tvhub-probe/auth/tokens | jq -r .jwt > "$TEMP/probe.jwt"
```

- [ ] **Step 2: In the eval kernel,** open the scratch database with `db.connect(Path(tmp)/"probe.db", TursoConfig(url, token))`. Create a parent and a child table with a foreign key, insert rows, run the rebuild sequence on the parent, then check:
  - the rows survive;
  - `foreign_key_check` returns nothing;
  - a fresh connection sees the new shape.

  Record the outcome. If the rebuild fails on Turso, stop and report it: the fallback is libsql's `ALTER TABLE … ALTER COLUMN`, which needs a separate code path, so the user decides.
- [ ] **Step 3: Delete the scratch database** — `curl -X DELETE … /databases/tvhub-probe`.

### Task 4: Migration v1

**Files:**
- Create: `tests/fixtures/schema_v0.sql` (the `SCHEMA` string from `git show HEAD:src/tvhub/db.py`, copied verbatim), `tests/test_migration.py`
- Modify: `src/tvhub/db.py`

**Interfaces:**
- Produces:
  - `db.SCHEMA_VERSION = 1`
  - `db.MigrationError(Exception)`
  - `db.migrate_v1(conn) -> None`
  - `db.init_schema(conn)`, which migrates legacy databases and then creates missing tables
  - The new table shapes below, which every later task relies on

New `SCHEMA`: replace the old `film`, `diary_entry`, `recommendation_batch`, `recommendation_item`, `recommendation_exclusion` and `seen_film` definitions with these, delete `import_run`, and add `schema_version`. Other tables are unchanged.

```sql
CREATE TABLE IF NOT EXISTS film (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    year INTEGER,
    poster_url TEXT,
    runtime INTEGER,
    director TEXT,
    tmdb_id INTEGER UNIQUE,
    justwatch_id TEXT UNIQUE,
    letterboxd_slug TEXT UNIQUE,
    fetched_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS diary_entry (
    id INTEGER PRIMARY KEY,
    film_id INTEGER NOT NULL REFERENCES film(id),
    watched_date TEXT NOT NULL,
    rating REAL,
    liked INTEGER NOT NULL DEFAULT 0,
    rewatch INTEGER NOT NULL DEFAULT 0,
    review_text TEXT,
    tags TEXT,
    origin TEXT NOT NULL CHECK (origin IN ('app', 'letterboxd')),
    lb_sync_state TEXT NOT NULL DEFAULT 'pending'
        CHECK (lb_sync_state IN ('pending', 'syncing', 'synced', 'failed', 'dirty', 'deleted')),
    lb_entry_id TEXT,
    lb_claimed_at TEXT,
    lb_synced_at TEXT,
    lb_error TEXT
);
CREATE TABLE IF NOT EXISTS recommendation_batch (
    id INTEGER PRIMARY KEY,
    created_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('running', 'ok', 'failed')),
    model TEXT,
    error TEXT,
    note TEXT
);
CREATE TABLE IF NOT EXISTS recommendation_item (
    id INTEGER PRIMARY KEY,
    batch_id INTEGER NOT NULL REFERENCES recommendation_batch(id),
    position INTEGER NOT NULL,
    film_id INTEGER NOT NULL REFERENCES film(id),
    title TEXT NOT NULL,
    year INTEGER,
    poster_url TEXT,
    available TEXT,
    source TEXT NOT NULL CHECK (source IN ('llm', 'letterboxd', 'tmdb', 'both')),
    score REAL NOT NULL,
    pool_score REAL,
    llm_confidence REAL,
    reason TEXT NOT NULL DEFAULT '',
    feedback TEXT CHECK (feedback IN ('seen', 'not_seen', 'dismissed')),
    feedback_at TEXT
);
CREATE TABLE IF NOT EXISTS recommendation_exclusion (
    film_id INTEGER PRIMARY KEY REFERENCES film(id),
    kind TEXT NOT NULL CHECK (kind IN ('seen', 'not_seen', 'dismissed', 'shown')),
    created_at TEXT NOT NULL,
    expires_at TEXT
);
CREATE TABLE IF NOT EXISTS seen_film (
    film_id INTEGER PRIMARY KEY REFERENCES film(id),
    source TEXT NOT NULL,
    added_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL);
```

- [ ] **Step 1: Write the failing tests** — `tests/test_migration.py`:

```python
import sqlite3
from pathlib import Path

import pytest

from tvhub import db

V0 = (Path(__file__).parent / "fixtures" / "schema_v0.sql").read_text(encoding="utf-8")
STUB = "1970-01-01T00:00:00+00:00"


def legacy(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(V0)
    conn.executescript(f"""
        INSERT INTO film (id, letterboxd_slug, title, year, tmdb_id, fetched_at) VALUES
          (1, 'alien', 'Alien', 1979, 348, '{STUB}'), (2, 'heat', 'Heat', 1995, NULL, '{STUB}');
        INSERT INTO service (id, name) VALUES ('tubi', 'Tubi');
        INSERT INTO diary_entry (id, film_id, watched_date, origin, post_state, synced_at, letterboxd_url)
          VALUES (10, 1, '2026-01-01', 'letterboxd', 'posted', '2026-01-02', 'https://x/1'),
                 (11, 2, '2026-02-01', 'app', 'pending', NULL, NULL);
        INSERT INTO play_session (id, film_id, service_id, plan, status, started_at, launch_check, diary_entry_id)
          VALUES (5, 2, 'tubi', 'open', 'finished', '{STUB}', 'ok', 11);
        INSERT INTO recommendation_batch (id, created_at, status) VALUES (1, '{STUB}', 'ok');
        INSERT INTO recommendation_item (batch_id, position, film_id, letterboxd_slug, title, source, score, lbd_score)
          VALUES (1, 0, 1, 'alien', 'Alien', 'letterboxd', 80, 12.5);
        INSERT INTO recommendation_exclusion (slug, title, year, kind, created_at)
          VALUES ('heat', 'Heat', 1995, 'shown', '{STUB}'), ('orphan', 'Orphan', 2009, 'seen', '{STUB}');
        INSERT INTO seen_film (slug, title, year, source, added_at) VALUES ('alien', 'Alien', 1979, 'letterboxd', '{STUB}');
        INSERT INTO import_run (id, imported_at) VALUES (1, '{STUB}');
    """)
    conn.commit()
    return conn


def test_migrates_legacy_database(tmp_path: Path) -> None:
    legacy(tmp_path / "t.db").close()
    conn = db.connect(tmp_path / "t.db")
    assert conn.execute("SELECT version FROM schema_version").fetchone()[0] == 1
    conn.execute("INSERT INTO film (title, fetched_at) VALUES ('No slug', ?)", (STUB,))  # slug now optional
    diary = {r["id"]: r for r in conn.execute("SELECT * FROM diary_entry")}
    assert (diary[10]["lb_sync_state"], diary[10]["lb_synced_at"]) == ("synced", "2026-01-02")
    assert diary[11]["lb_sync_state"] == "pending"
    assert conn.execute("SELECT diary_entry_id FROM play_session WHERE id = 5").fetchone()[0] == 11
    item = conn.execute("SELECT * FROM recommendation_item").fetchone()
    assert (item["film_id"], item["pool_score"], item["source"]) == (1, 12.5, "letterboxd")
    exclusions = {r["film_id"]: r["kind"] for r in conn.execute("SELECT * FROM recommendation_exclusion")}
    orphan = conn.execute("SELECT id FROM film WHERE letterboxd_slug = 'orphan'").fetchone()[0]
    assert exclusions == {2: "shown", orphan: "seen"}
    assert [r["film_id"] for r in conn.execute("SELECT * FROM seen_film")] == [1]
    assert conn.execute("SELECT name FROM sqlite_master WHERE name = 'import_run'").fetchone() is None
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_fresh_database_gets_current_schema(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "new.db")
    assert conn.execute("SELECT version FROM schema_version").fetchone()[0] == 1
    conn.execute("INSERT INTO film (title, fetched_at) VALUES ('x', ?)", (STUB,))


def test_migration_is_idempotent(tmp_path: Path) -> None:
    legacy(tmp_path / "t.db").close()
    db.connect(tmp_path / "t.db").close()
    db._schema_ready.clear()
    conn = db.connect(tmp_path / "t.db")
    assert conn.execute("SELECT COUNT(*) FROM schema_version").fetchone()[0] == 1


def test_refuses_duplicate_tmdb_ids(tmp_path: Path) -> None:
    conn = legacy(tmp_path / "t.db")
    conn.execute("UPDATE film SET tmdb_id = 348 WHERE id = 2")
    conn.commit()
    conn.close()
    with pytest.raises(db.MigrationError, match="tmdb_id 348"):
        db.connect(tmp_path / "t.db")
```

- [ ] **Step 2: Run, expect FAIL** — `uv run pytest tests/test_migration.py -v`.

- [ ] **Step 3: Implement** in `db.py`:

```python
SCHEMA_VERSION = 1


class MigrationError(Exception):
    pass


_MIGRATE_V1 = """
BEGIN;
INSERT INTO film (letterboxd_slug, title, year, fetched_at)
  SELECT e.slug, e.title, e.year, '1970-01-01T00:00:00+00:00' FROM recommendation_exclusion e
  WHERE NOT EXISTS (SELECT 1 FROM film f WHERE f.letterboxd_slug = e.slug);
INSERT INTO film (letterboxd_slug, title, year, fetched_at)
  SELECT s.slug, s.title, s.year, '1970-01-01T00:00:00+00:00' FROM seen_film s
  WHERE NOT EXISTS (SELECT 1 FROM film f WHERE f.letterboxd_slug = s.slug);

CREATE TABLE film_new (<film definition from SCHEMA, without IF NOT EXISTS>);
INSERT INTO film_new (id, title, year, poster_url, runtime, director, tmdb_id, justwatch_id, letterboxd_slug, fetched_at)
  SELECT id, title, year, poster_url, runtime, director, tmdb_id, justwatch_id, letterboxd_slug, fetched_at FROM film;
DROP TABLE film;
ALTER TABLE film_new RENAME TO film;

CREATE TABLE diary_entry_new (<diary_entry definition>);
INSERT INTO diary_entry_new (id, film_id, watched_date, rating, liked, rewatch, review_text, tags, origin,
                             lb_sync_state, lb_synced_at)
  SELECT id, film_id, watched_date, rating, liked, rewatch, review_text, tags, origin,
         CASE post_state WHEN 'posted' THEN 'synced' WHEN 'failed' THEN 'failed' ELSE 'pending' END, synced_at
  FROM diary_entry;
DROP TABLE diary_entry;
ALTER TABLE diary_entry_new RENAME TO diary_entry;

CREATE TABLE recommendation_item_new (<recommendation_item definition>);
INSERT INTO recommendation_item_new (id, batch_id, position, film_id, title, year, poster_url, available, source,
                                     score, pool_score, llm_confidence, reason, feedback, feedback_at)
  SELECT i.id, i.batch_id, i.position, COALESCE(i.film_id, f.id), i.title, i.year, i.poster_url, i.available,
         i.source, i.score, i.lbd_score, i.llm_confidence, i.reason, i.feedback, i.feedback_at
  FROM recommendation_item i LEFT JOIN film f ON f.letterboxd_slug = i.letterboxd_slug;
DROP TABLE recommendation_item;
ALTER TABLE recommendation_item_new RENAME TO recommendation_item;

CREATE TABLE recommendation_exclusion_new (<recommendation_exclusion definition>);
INSERT INTO recommendation_exclusion_new (film_id, kind, created_at, expires_at)
  SELECT f.id, e.kind, e.created_at, e.expires_at FROM recommendation_exclusion e
  JOIN film f ON f.letterboxd_slug = e.slug;
DROP TABLE recommendation_exclusion;
ALTER TABLE recommendation_exclusion_new RENAME TO recommendation_exclusion;

CREATE TABLE seen_film_new (<seen_film definition>);
INSERT INTO seen_film_new (film_id, source, added_at)
  SELECT f.id, s.source, s.added_at FROM seen_film s JOIN film f ON f.letterboxd_slug = s.slug;
DROP TABLE seen_film;
ALTER TABLE seen_film_new RENAME TO seen_film;

ALTER TABLE recommendation_batch ADD COLUMN note TEXT;
DROP TABLE IF EXISTS import_run;
CREATE TABLE schema_version (version INTEGER NOT NULL);
INSERT INTO schema_version (version) VALUES (1);
COMMIT;
"""
```

Write each `<… definition>` out in full, copied from the new `SCHEMA` with the table name suffixed `_new`. Keep the two definitions identical: a test compares them (Step 4).

```python
def _table_exists(conn: Any, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone() is not None


def _check_unique(conn: Any, column: str) -> None:
    dupes = conn.execute(
        f"SELECT {column}, COUNT(*) FROM film WHERE {column} IS NOT NULL GROUP BY {column} HAVING COUNT(*) > 1"
    ).fetchall()
    if dupes:
        listing = ", ".join(f"{column} {row[0]} ({row[1]} films)" for row in dupes)
        raise MigrationError(f"cannot make {column} unique: {listing}. Merge those films first.")


def migrate_v1(conn: Any) -> None:
    for column in ("tmdb_id", "justwatch_id"):
        _check_unique(conn, column)
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        conn.executescript(_MIGRATE_V1)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.execute("PRAGMA foreign_keys = ON")
    problems = conn.execute("PRAGMA foreign_key_check").fetchall()
    if problems:
        raise MigrationError(f"foreign key check failed after migration: {[tuple(p) for p in problems][:10]}")


def init_schema(conn: Any) -> None:
    if _table_exists(conn, "film") and not _table_exists(conn, "schema_version"):
        migrate_v1(conn)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    conn.execute(
        "INSERT INTO schema_version (version) SELECT ? WHERE NOT EXISTS (SELECT 1 FROM schema_version)",
        (SCHEMA_VERSION,),
    )
    conn.commit()
```

If Task 3 showed a different requirement for libsql (for example, that `PRAGMA foreign_keys` must be issued differently), apply it here and note why in a comment.

- [ ] **Step 4: Add the definition-sync test** (append to `tests/test_migration.py`):

```python
def test_migration_tables_match_schema(tmp_path: Path) -> None:
    legacy(tmp_path / "a.db").close()
    migrated = db.connect(tmp_path / "a.db")
    fresh = db.connect(tmp_path / "b.db")
    shape = lambda c, t: [tuple(r)[1:6] for r in c.execute(f"PRAGMA table_info({t})")]
    for table in ("film", "diary_entry", "recommendation_item", "recommendation_exclusion", "seen_film", "recommendation_batch"):
        assert shape(migrated, table) == shape(fresh, table), table
```

- [ ] **Step 5: Run, expect PASS** — `uv run pytest tests/test_migration.py -v`. The rest of the suite **fails** at this point (library still uses the old columns); Task 5 fixes it. Commit only after Task 5: `feat(db): schema v1 migration`.

### Task 5: Cut library, core, recommend and frontend over to schema v1 (behaviour unchanged)

**Files:**
- Modify: `src/tvhub/library.py`, `src/tvhub/core.py`, `src/tvhub/recommend.py`, `src/tvhub/api.py`, `frontend/src/lib/api.ts`, `frontend/src/lib/LogForm.svelte`, `frontend/src/lib/Playlists.svelte`, and the affected tests
- Delete: `src/tvhub/importer.py`, `tests/test_importer.py`, and the importer tests in `tests/test_api.py` / `tests/test_library.py`

**Interfaces:**
- Produces (later milestones rely on these):
  - `library.add_diary_entry(conn, film_id, req, origin) -> int` (state `pending`)
  - `library.mark_synced(conn, entry_id, now, lb_entry_id: str | None = None)`
  - `library.pending_diary_entries(conn)` (filters `lb_sync_state = 'pending'`)
  - `library.add_recommendation_item(conn, batch_id, position, film_id, title, year, poster_url, available, source, score, pool_score, llm_confidence, reason) -> int`
  - `library.upsert_recommendation_exclusion(conn, film_id, kind, now, expires_at=None)`
  - `library.list_recommendation_exclusions(conn)` → rows `film_id, kind, created_at, expires_at, title, year, tmdb_id, slug`
  - `library.add_seen_film(conn, film_id, source, now)`, `library.add_seen_films(conn, film_ids, source, now)`
  - `library.list_seen_films(conn)` → rows `film_id, source, added_at, title, year, tmdb_id, slug`
  - `library.recommendation_items` / `maybe_later_items` rows also carry `letterboxd_slug` (from the joined film; dropped again in M3)
  - The `Hub.log` and feedback result key `post_state` becomes `lb_sync_state` (`'synced' | 'pending'`)
  - `ScoredPick.lbd_score` → `pool_score`; `ScoredPick.lbd_rank` → `pool_rank`

- [ ] **Step 1: library.py.** Make each change:
  - Drop the `from .importer import ImportPlan` import and delete `import_status` and `write_import`.
  - `upsert_film`: before inserting, if `info.tmdb_id` is already on another film row (possible after the M1 backfill), update and return that row instead of inserting. Otherwise the new `UNIQUE(tmdb_id)` raises. Add a test for this case to `tests/test_library.py`.
  - `add_diary_entry`: remove the `post_state` parameter; the column default `pending` applies.
  - Replace `set_diary_post_state` with:

    ```python
    def mark_synced(conn: sqlite3.Connection, entry_id: int, now: str, lb_entry_id: str | None = None) -> None:
        conn.execute(
            """UPDATE diary_entry SET lb_sync_state = CASE lb_sync_state WHEN 'syncing' THEN 'synced'
                 WHEN 'pending' THEN 'synced' WHEN 'failed' THEN 'synced' ELSE lb_sync_state END,
                 lb_synced_at = ?, lb_entry_id = COALESCE(?, lb_entry_id), lb_error = NULL, lb_claimed_at = NULL
               WHERE id = ?""",
            (now, lb_entry_id, entry_id),
        )
    ```

    The `CASE` keeps `dirty` and `deleted` when an edit or delete happened while the post was in flight.
  - `pending_diary_entries`: `WHERE d.lb_sync_state = 'pending'`.
  - `list_diary`: add `AND d.lb_sync_state != 'deleted'` (or a `WHERE` clause), and select `d.lb_sync_state` where it selected `post_state`.
  - `add_recommendation_item`: the new signature above. The SQL no longer has `letterboxd_slug`, and `lbd_score` becomes `pool_score`.
  - `recommendation_items` and `maybe_later_items`: `SELECT i.*, f.letterboxd_slug FROM recommendation_item i JOIN film f ON f.id = i.film_id …`. In `maybe_later_items` the join becomes `JOIN recommendation_exclusion e ON e.film_id = i.film_id`.
  - `upsert_recommendation_exclusion(conn, film_id, kind, now, expires_at=None)`, with `ON CONFLICT(film_id)`.
  - `list_recommendation_exclusions`: `SELECT e.*, f.title, f.year, f.tmdb_id, f.letterboxd_slug AS slug FROM recommendation_exclusion e JOIN film f ON f.id = e.film_id`.
  - `add_seen_film` / `add_seen_films`: take film ids and use `ON CONFLICT(film_id) DO UPDATE SET source = excluded.source, added_at = excluded.added_at`.
  - `list_seen_films`: join `film` the same way as `list_recommendation_exclusions`.

- [ ] **Step 2: core.py.**
  - Delete `import_status`, `import_export` and the `parse_export` / `slug_resolver` usage.
    - Remove the `slug_resolver` constructor parameter **only if** `grep -n slug_resolver src tests` shows no other user; otherwise leave it for M6.
  - `log`: call `library.add_diary_entry(conn, session["film_id"], req, origin="app")`. On success call `library.mark_synced(conn, entry_id, self.now())`. Return `{"diary_entry_id": …, "lb_sync_state": "synced" | "pending", "error": …}`.
  - `retry_pending`: call `mark_synced`.

- [ ] **Step 3: recommend.py.**
  - `feedback`:
    - `library.add_diary_entry(conn, item["film_id"], req, origin="app")`;
    - `library.upsert_recommendation_exclusion(conn, item["film_id"], status, now, expires_at)`;
    - `library.add_seen_film(conn, item["film_id"], "feedback", now)`;
    - post with `self.letterboxd.log(item["letterboxd_slug"], req)`; the row still carries the slug through the join;
    - `mark_synced`;
    - result key `lb_sync_state`.
  - `_collect_exclusions`: for lbd `watched` cache rows, get film ids with `library.ensure_film(conn, slug, name, year)`, then call `library.add_seen_films(conn, ids, "letterboxd", now)`.
  - `_persist`: drop `resolved.film.slug` from `add_recommendation_item`, pass `pick.pool_score`, and call `upsert_recommendation_exclusion(conn, film_id, "shown", now, expires_at)`.
  - Rename `ScoredPick.lbd_rank` / `lbd_score` to `pool_rank` / `pool_score`, and the `score_item` keyword `lbd_rank` to `pool_rank`, everywhere, including `tests/test_recommend.py`.

- [ ] **Step 4: api.py.** Delete the `/api/import/status` and `/api/import` routes and the `UploadFile` / `File` imports if they are now unused.

- [ ] **Step 5: frontend.**
  - `api.ts`:
    - delete `ImportStatus`, `importStatus`, `importExport` and `upload` (if unused);
    - in `LogResult`, `post_state` becomes `lb_sync_state: 'synced' | 'pending'`;
    - the diary entry type's `post_state` becomes `lb_sync_state`;
    - in the recommendation `logSeen` mapping (around line 219), rename the key the same way.
  - `LogForm.svelte`: `result.lb_sync_state === 'synced'` / `=== 'pending'`.
  - `Playlists.svelte`: remove the import form, `imported` and `importZip`, and load `api.playlists()` directly in `onMount`.

- [ ] **Step 6: Tests.** Delete `tests/test_importer.py` and the import tests in `test_api.py` / `test_library.py`. Update assertions that mention `post_state` / `set_diary_post_state` / `lbd_score` / `slug`-keyed exclusions to the new names (`grep -rn "post_state\|lbd_score\|lbd_rank\|set_diary_post_state\|import_" tests`). Behaviour assertions stay the same.

- [ ] **Step 7: Run** `uv run pytest` (all green) and `cd frontend && npm run check`.
- [ ] **Step 8: Commit** — `feat(db): schema v1 — own film identity, diary sync states; remove importer`.

### ✅ Checkpoint M2 (Turso copy first, then production)

1. **Back up production.** Create the copy `tvhub-backup-YYYYMMDD` from `tvhub` with the Platform API (same calls as Task 3, body `{"name": "...", "group": "...", "seed": {"type": "database", "name": "tvhub"}}`). Keep it until M6 is merged.
2. **Test copy.** Create `tvhub-m2` the same way and mint its token. Write `config.m2.toml` (a copy of `config.toml` with `[turso] url` pointing at `tvhub-m2` and `db_path = "data/m2.db"`) and put the `tvhub-m2` token in `TURSO_AUTH_TOKEN` for these commands only.
3. `uv run tvhub --config config.m2.toml serve`. The migration runs at startup; confirm `schema_version = 1` in the log or with a query.
4. In the browser, all of these still work exactly as before:
   - search, then open a film;
   - Playlists;
   - Diary;
   - Recommended, including "Maybe later";
   - logging a session (it posts to Letterboxd as today);
   - marking a recommendation as seen.
5. Merge the PR. The next PC start migrates production. Afterwards, check that production has `schema_version = 1` and the same row counts as the backup for `film`, `diary_entry`, `seen_film` and `recommendation_exclusion`, plus the minimal film rows the migration may create. Delete `tvhub-m2` and `config.m2.toml`.

---

# M3 — Film lookup through TMDB

### Task 6: Lookup by tvhub id and TMDB

**Files:**
- Modify: `src/tvhub/library.py`, `src/tvhub/core.py`, `src/tvhub/api.py`, `src/tvhub/errors.py` (if `TmdbError` mapping needs it), `src/tvhub/cli/common.py`, tests
- Test: `tests/test_lookup.py` (new)

**Interfaces:**
- Consumes: `Tmdb`, `TmdbDetails`, `StubTmdb`.
- Produces:
  - `library.find_or_create_film(conn, *, title, year, tmdb_id=None, letterboxd_slug=None, justwatch_id=None, poster_url=None) -> int`
  - `library.get_film_by_tmdb(conn, tmdb_id) -> Row | None`
  - `library.update_film_details(conn, film_id, details: TmdbDetails, now) -> None`
  - `Hub(..., tmdb: Tmdb | None = None)`; `Hub.tmdb`
  - `Hub.resolve_ref(ref: str, title: str | None = None, year: int | None = None) -> int`
  - `Hub.film(film_id: int) -> dict` (same shape as `film_detail` today)
  - `Hub.film_detail(ref, title=None, year=None) -> dict` = `self.film(self.resolve_ref(...))`
  - `GET /api/films/{film_id}`; `GET /api/films?ref=&title=&year=`
  - `TmdbError` → `502 {"error": "tmdb_error"}`

- [ ] **Step 1: Write the failing tests** — `tests/test_lookup.py`. Build the Hub with the existing test helpers (`tests/test_api.py` has `runner`, `export_resolver`, `SLUG`; reuse its fixture pattern). Pass `tmdb=StubTmdb()` and a `Letterboxd` whose runner **raises** for any command, so these tests prove lookup needs no Letterboxd:

```python
from pathlib import Path

import pytest

from fake_roku import FakeRoku
from stub_justwatch import StubJustWatch
from stub_tmdb import StubTmdb
from tvhub import library
from tvhub.core import Hub
from tvhub.letterboxd import Letterboxd
from tvhub.roku import Roku
from tvhub.tmdb import TmdbDetails


def no_lbd(args: list[str]) -> str:
    raise AssertionError(f"lbd called: {args}")


@pytest.fixture
def hub(tmp_path: Path):
    tmdb = StubTmdb()
    tmdb.movies[348] = TmdbDetails(348, "Alien", 1979, 117, "Ridley Scott", None)
    fake = FakeRoku()
    h = Hub(tmp_path / "t.db", Letterboxd(no_lbd), StubJustWatch(), lambda: Roku("x", transport=fake.transport),
            ["tubi"], sleep=lambda s: None, tmdb=tmdb)
    return h, tmdb


def test_tmdb_ref_creates_film_with_details(hub) -> None:
    h, _ = hub
    film = h.film_detail("tmdb:348")["film"]
    assert (film["title"], film["year"], film["runtime"], film["director"], film["tmdb_id"]) == ("Alien", 1979, 117, "Ridley Scott", 348)
    assert film["letterboxd_slug"] is None


def test_same_tmdb_ref_reuses_film(hub) -> None:
    h, _ = hub
    assert h.resolve_ref("tmdb:348") == h.resolve_ref("tmdb:348")


def test_open_by_id(hub) -> None:
    h, _ = hub
    fid = h.resolve_ref("tmdb:348")
    assert h.film(fid)["film"]["id"] == fid


def test_tmdb_down_uses_hints(hub) -> None:
    h, tmdb = hub
    tmdb.fail = True
    film = h.film_detail("tmdb:999", title="Hinted", year=2001)["film"]
    assert (film["title"], film["year"], film["tmdb_id"]) == ("Hinted", 2001, 999)


def test_letterboxd_ref_only_for_known_films(hub) -> None:
    h, _ = hub
    with h._db() as conn:
        fid = library.find_or_create_film(conn, title="Heat", year=1995, letterboxd_slug="heat")
    assert h.resolve_ref("https://letterboxd.com/film/heat/") == fid
    with pytest.raises(ValueError, match="Search by title"):
        h.resolve_ref("https://letterboxd.com/film/unknown-film/")


def test_find_or_create_never_duplicates(tmp_path: Path, hub) -> None:
    h, _ = hub
    with h._db() as conn:
        a = library.find_or_create_film(conn, title="X", year=2000, justwatch_id="tm1")
        b = library.find_or_create_film(conn, title="X", year=2000, tmdb_id=5, justwatch_id="tm1")
        c = library.find_or_create_film(conn, title="X", year=2000, tmdb_id=5)
        assert a == b == c
        assert library.get_film(conn, a)["tmdb_id"] == 5  # missing reference filled in
```

- [ ] **Step 2: Run, expect FAIL** — `uv run pytest tests/test_lookup.py -v`.

- [ ] **Step 3: Implement.** `library.py`:

```python
_REF_COLUMNS = ("tmdb_id", "letterboxd_slug", "justwatch_id")


def get_film_by_tmdb(conn: sqlite3.Connection, tmdb_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM film WHERE tmdb_id = ?", (tmdb_id,)).fetchone()


def _fill_refs(conn: sqlite3.Connection, film_id: int, refs: dict[str, object]) -> None:
    for column, value in refs.items():
        if value is None:
            continue
        conn.execute(
            f"""UPDATE film SET {column} = ? WHERE id = ? AND {column} IS NULL
                AND NOT EXISTS (SELECT 1 FROM film WHERE {column} = ?)""",
            (value, film_id, value),
        )


def find_or_create_film(
    conn: sqlite3.Connection, *, title: str, year: int | None, tmdb_id: int | None = None,
    letterboxd_slug: str | None = None, justwatch_id: str | None = None, poster_url: str | None = None,
) -> int:
    """The only way film rows are created: reuse a row that shares any external id."""
    refs = {"tmdb_id": tmdb_id, "letterboxd_slug": letterboxd_slug, "justwatch_id": justwatch_id}
    for column in _REF_COLUMNS:
        if refs[column] is None:
            continue
        row = conn.execute(f"SELECT id FROM film WHERE {column} = ?", (refs[column],)).fetchone()
        if row is not None:
            _fill_refs(conn, row["id"], refs)
            return row["id"]
    cur = conn.execute(
        """INSERT INTO film (title, year, poster_url, tmdb_id, letterboxd_slug, justwatch_id, fetched_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (title, year, poster_url, tmdb_id, letterboxd_slug, justwatch_id, STUB_FETCHED_AT),
    )
    return cur.lastrowid


def update_film_details(conn: sqlite3.Connection, film_id: int, details: "TmdbDetails", now: str) -> None:
    conn.execute(
        "UPDATE film SET title = ?, year = ?, runtime = ?, director = ?, fetched_at = ? WHERE id = ?",
        (details.title, details.year, details.runtime, details.director, now, film_id),
    )
```

`ensure_film` becomes a thin wrapper: `return find_or_create_film(conn, title=title, year=year, letterboxd_slug=slug)`.

`core.py`:
- `Hub.__init__` gains `tmdb: Tmdb | None = None`, stored as `self.tmdb = tmdb if tmdb is not None else Tmdb(None)`.
- Split `film_detail` in two. The body from `with self._db() as conn: film = dict(library.get_film(conn, film_id))` to the end becomes `film(self, film_id: int) -> dict`, which starts with:

```python
    def film(self, film_id: int) -> dict:
        with self._db() as conn:
            row = library.get_film(conn, film_id)
        if row is None:
            raise NotFound(f"film {film_id}")
        if row["tmdb_id"] is not None and self._is_stale(row["fetched_at"]):
            try:
                details = self.tmdb.details(row["tmdb_id"])
            except TmdbError as e:
                log.warning("TMDB details for film %d unavailable: %s", film_id, e)
            else:
                with self._db() as conn:
                    library.update_film_details(conn, film_id, details, self.now())
        with self._db() as conn:
            film = dict(library.get_film(conn, film_id))
        ...  # existing poster / JustWatch / offers / plans code, unchanged
```

```python
    def resolve_ref(self, ref: str, title: str | None = None, year: int | None = None) -> int:
        cleaned = ref.strip()
        if cleaned.isdigit():
            return int(cleaned)
        if cleaned.startswith("tmdb:"):
            try:
                tmdb_id = int(cleaned[5:])
            except ValueError:
                raise ValueError(f"not a TMDB id ref: {ref!r}") from None
            with self._db() as conn:
                row = library.get_film_by_tmdb(conn, tmdb_id)
            if row is not None:
                return row["id"]
            details = None
            try:
                details = self.tmdb.details(tmdb_id)
            except TmdbError:
                if title is None:
                    raise
                log.warning("TMDB unavailable; creating film %s from hints", tmdb_id)
            with self._db() as conn:
                film_id = library.find_or_create_film(
                    conn, title=details.title if details else title, year=details.year if details else year,
                    tmdb_id=tmdb_id,
                )
                if details is not None:
                    library.update_film_details(conn, film_id, details, self.now())
            return film_id
        try:
            slug = slug_from_ref(cleaned)
        except ValueError:
            raise ValueError("Search by title instead.") from None
        with self._db() as conn:
            row = library.get_film_by_slug(conn, slug)
        if row is None:
            raise ValueError("No film with that Letterboxd link yet. Search by title instead.")
        return row["id"]

    def film_detail(self, ref: str, title: str | None = None, year: int | None = None) -> dict:
        return self.film(self.resolve_ref(ref, title, year))
```

`api.py`:
- `GET /api/films` takes optional `title: str | None = None, year: int | None = None` and calls `hub.film_detail(ref, title, year)`.
- Add `@app.get("/api/films/{film_id}")` → `hub.film(film_id)`.
- Add `(TmdbError, 502, "tmdb_error")` to `_ERRORS`, placed before broader classes per the MRO comment there.

`cli/common.py`: `make_hub` passes `tmdb=make_tmdb(config)`.

- [ ] **Step 4: Update existing tests.** Tests that open films by Letterboxd slug (`SLUG` in `test_api.py`, `test_core.py`) must now either:
  - open `tmdb:<id>` with a `StubTmdb` entry, or
  - pre-create the film with `find_or_create_film(..., letterboxd_slug=SLUG)`.

  Read each failing test and choose the one that keeps its intent. Tests of `Letterboxd.film` itself (`test_letterboxd.py`) stay until M6.

- [ ] **Step 5: Run** `uv run pytest`. **Commit** — `feat: film lookup by tvhub id and TMDB`.

### Task 7: Frontend and CLI open films by id

**Files:**
- Modify: `frontend/src/lib/api.ts`, `frontend/src/App.svelte`, `frontend/src/lib/Playlists.svelte`, `frontend/src/lib/Recommended.svelte`, `src/tvhub/library.py`, `src/tvhub/cli/play.py`, `src/tvhub/cli/jw.py`, `src/tvhub/cli/common.py`

**Interfaces:**
- Produces:
  - `api.filmById(id: number)`
  - `api.film(ref: string, hint?: { title: string; year: number | null })`
  - `openFilm(target: number | string)` in `App.svelte`
  - `cli.common.resolve_cli_ref(hub, ref) -> int`

- [ ] **Step 1: api.ts.**

```ts
  film: (ref: string, hint?: { title: string; year: number | null }) => {
    const q = new URLSearchParams({ ref });
    if (hint) {
      q.set('title', hint.title);
      if (hint.year != null) q.set('year', String(hint.year));
    }
    return call<FilmDetail>('GET', `/api/films?${q}`);
  },
  filmById: (id: number) => call<FilmDetail>('GET', `/api/films/${id}`),
```

Remove `letterboxd_slug` from the recommendation item type; `film_id: number` must be present (non-null).

- [ ] **Step 2: App.svelte.**
  - `openFilm(target: number | string)` calls `typeof target === 'number' ? api.filmById(target) : api.film(target)`.
  - `openHit` calls `api.film(\`tmdb:${hit.tmdb_id}\`, { title: hit.title, year: hit.year })`.
  - `lookup` (the Letterboxd-link path) is unchanged.
- [ ] **Step 3:** `Playlists.svelte`: `onplay(entry.id)` (`playlist_entries` returns `f.*`, so `id` is the film id). `Recommended.svelte`: `onopen(item.film_id)` in both places.
- [ ] **Step 4: library.py.** Drop the `f.letterboxd_slug` join added in Task 5 from `recommendation_items` / `maybe_later_items`. Recommendation feedback now gets the slug with `library.get_film(conn, item["film_id"])["letterboxd_slug"]` (still posting synchronously until M4).
- [ ] **Step 5: CLI.**

```python
def resolve_cli_ref(hub: Hub, ref: str) -> int:
    """Film id, tmdb:<id>, a known Letterboxd link, or a title (first search hit)."""
    try:
        return hub.resolve_ref(ref)
    except ValueError:
        hits = hub.search(ref)
        if not hits:
            raise SystemExit(f"no film found for {ref!r}")
        return hub.resolve_ref(f"tmdb:{hits[0].tmdb_id}", hits[0].title, hits[0].year)
```

  - `cli/play.py`: `detail = hub.film(resolve_cli_ref(hub, args.ref))`, with the help text "film id, tmdb:<id> or title".
  - `cli/jw.py offers`: build a hub, resolve the ref the same way, and print from `hub.film(film_id)`'s `film` and `where_to_watch`. Read the current output format and keep it.
- [ ] **Step 6: Run** `uv run pytest` and `npm run check`. **Commit** — `feat(frontend): open films by tvhub id`.

### ✅ Checkpoint M3 (PC, production database, Letterboxd switched off)

1. Make Letterboxd unavailable: copy `config.toml` to `config.nolbd.toml` with `lbd = "lbd-disabled"`, then run `uv run tvhub --config config.nolbd.toml serve`.
2. Search a film **not** in the database, open it, and confirm runtime, director and poster appear. Open a Playlist film, a Recommended film and a Diary film; all open.
3. Play a film. Logging works, and the entry shows as **pending** (posting fails because `lbd` is disabled); the diary still shows it.
4. CLI: `uv run tvhub --config config.nolbd.toml play "night of the living dead"` resolves by title.
5. Back on the normal config, the pending entry is posted by `retry_pending` at the next start (posting still runs inline until M4).

---

# M4 — Letterboxd sync

### Task 8: Sync engine

**Files:**
- Create: `src/tvhub/lbsync.py`, `tests/test_lbsync.py`
- Modify: `src/tvhub/library.py`

**Interfaces:**
- Consumes: `Letterboxd.log(slug, req) -> str`, `Letterboxd.slug_for_tmdb(tmdb_id) -> str`, `LbdError`, `LbdMissing`, `LbdNotFound`.
- Produces:
  - In `library`:
    - `sync_queue(conn) -> list[Row]` (rows `d.*, letterboxd_slug, tmdb_id, title`; states `pending`/`failed`)
    - `claim_diary_entry(conn, entry_id, now) -> bool`
    - `release_claim(conn, entry_id) -> None`
    - `release_stale_claims(conn, before: str) -> int`
    - `mark_sync_failed(conn, entry_id, error) -> None`
    - `sync_counts(conn) -> dict[str, int]`
    - `set_film_slug(conn, film_id, slug) -> bool`
    - `update_diary_entry(conn, entry_id, req) -> bool`
    - `delete_diary_entry(conn, entry_id) -> bool`
  - `lbsync.request_from_row(row) -> LogRequest`
  - `lbsync.SyncReport(synced: int, failed: list[tuple[int, str]], planned: list[int])`
  - `lbsync.LetterboxdSync(connect, letterboxd, now)` with `.run(dry_run=False) -> SyncReport` and `.status() -> dict[str, int]`
  - `lbsync.CLAIM_TIMEOUT = timedelta(minutes=10)`

- [ ] **Step 1: Write the failing tests** — `tests/test_lbsync.py`:

```python
import threading
from contextlib import contextmanager
from datetime import date
from pathlib import Path

import pytest

from tvhub import db, library
from tvhub.lbsync import LetterboxdSync
from tvhub.letterboxd import LbdError, LbdNotFound
from tvhub.models import LogRequest

NOW = "2026-12-21T13:00:00+00:00"


class FakeLetterboxd:
    def __init__(self) -> None:
        self.posted: list[tuple[str, date]] = []
        self.lock = threading.Lock()
        self.fail_slugs: set[str] = set()
        self.slugs = {348: "alien"}

    def log(self, slug: str, req: LogRequest, *, dry_run: bool = False) -> str:
        if slug in self.fail_slugs:
            raise LbdError("log", "session expired")
        with self.lock:
            self.posted.append((slug, req.watched_date))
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
    threads = [threading.Thread(target=r.run) for r in runs]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert lb.posted.count(("alien", date(2026, 12, 1))) == 1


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


def test_edit_during_post_stays_dirty(setup) -> None:
    connect, lb, sync, (e1, _) = setup
    with connect() as conn:
        library.claim_diary_entry(conn, e1, NOW)
        library.update_diary_entry(conn, e1, LogRequest(date(2026, 12, 1), rating=3.0))
        library.mark_synced(conn, e1, NOW, "lb-9")
    row = state(connect, e1)
    assert (row["lb_sync_state"], row["lb_entry_id"]) == ("dirty", "lb-9")
```

- [ ] **Step 2: Run, expect FAIL** — `uv run pytest tests/test_lbsync.py -v`.

- [ ] **Step 3: Implement.** `library.py`:

```python
def sync_queue(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        """SELECT d.*, f.letterboxd_slug, f.tmdb_id, f.title FROM diary_entry d JOIN film f ON f.id = d.film_id
           WHERE d.lb_sync_state IN ('pending', 'failed') ORDER BY d.id"""
    ).fetchall()


def claim_diary_entry(conn: sqlite3.Connection, entry_id: int, now: str) -> bool:
    cur = conn.execute(
        """UPDATE diary_entry SET lb_sync_state = 'syncing', lb_claimed_at = ?
           WHERE id = ? AND lb_sync_state IN ('pending', 'failed')""",
        (now, entry_id),
    )
    return cur.rowcount == 1


def release_claim(conn: sqlite3.Connection, entry_id: int) -> None:
    conn.execute(
        "UPDATE diary_entry SET lb_sync_state = 'pending', lb_claimed_at = NULL WHERE id = ? AND lb_sync_state = 'syncing'",
        (entry_id,),
    )


def release_stale_claims(conn: sqlite3.Connection, before: str) -> int:
    cur = conn.execute(
        """UPDATE diary_entry SET lb_sync_state = 'pending', lb_claimed_at = NULL
           WHERE lb_sync_state = 'syncing' AND lb_claimed_at < ?""",
        (before,),
    )
    return cur.rowcount


def mark_sync_failed(conn: sqlite3.Connection, entry_id: int, error: str) -> None:
    conn.execute(
        """UPDATE diary_entry SET lb_sync_state = CASE lb_sync_state WHEN 'syncing' THEN 'failed' ELSE lb_sync_state END,
             lb_error = ?, lb_claimed_at = NULL WHERE id = ?""",
        (error, entry_id),
    )


def sync_counts(conn: sqlite3.Connection) -> dict[str, int]:
    rows = conn.execute("SELECT lb_sync_state, COUNT(*) AS n FROM diary_entry GROUP BY lb_sync_state").fetchall()
    counts = {s: 0 for s in ("pending", "syncing", "synced", "failed", "dirty", "deleted")}
    counts.update({r["lb_sync_state"]: r["n"] for r in rows})
    return counts


def set_film_slug(conn: sqlite3.Connection, film_id: int, slug: str) -> bool:
    cur = conn.execute(
        """UPDATE film SET letterboxd_slug = ? WHERE id = ?
           AND NOT EXISTS (SELECT 1 FROM film WHERE letterboxd_slug = ? AND id != ?)""",
        (slug, film_id, slug, film_id),
    )
    return cur.rowcount == 1


def update_diary_entry(conn: sqlite3.Connection, entry_id: int, req: LogRequest) -> bool:
    cur = conn.execute(
        """UPDATE diary_entry SET watched_date = ?, rating = ?, liked = ?, rewatch = ?, review_text = ?, tags = ?,
             lb_sync_state = CASE WHEN lb_sync_state IN ('synced', 'syncing') THEN 'dirty' ELSE lb_sync_state END
           WHERE id = ? AND lb_sync_state != 'deleted'""",
        (req.watched_date.isoformat(), req.rating, int(req.liked), int(req.rewatch), req.review,
         ",".join(req.tags) or None, entry_id),
    )
    return cur.rowcount == 1


def delete_diary_entry(conn: sqlite3.Connection, entry_id: int) -> bool:
    cur = conn.execute(
        "UPDATE diary_entry SET lb_sync_state = 'deleted' WHERE id = ? AND lb_sync_state != 'deleted'", (entry_id,)
    )
    return cur.rowcount == 1
```

`mark_sync_failed` also needs `failed` for entries whose slug can't be resolved before any claim. To keep a single path, the sync always claims first (see below), so the `CASE` is enough.

`lbsync.py`:

```python
"""Copies tvhub diary entries to Letterboxd. The only module that writes to Letterboxd."""

import json
import logging
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from . import library
from .letterboxd import LbdError, LbdMissing, LbdNotFound, Letterboxd
from .models import LogRequest

log = logging.getLogger(__name__)
CLAIM_TIMEOUT = timedelta(minutes=10)


class NotOnLetterboxd(Exception):
    pass


@dataclass
class SyncReport:
    synced: int = 0
    failed: list[tuple[int, str]] = field(default_factory=list)
    planned: list[int] = field(default_factory=list)


def request_from_row(row) -> LogRequest:
    return LogRequest(
        watched_date=date.fromisoformat(row["watched_date"]),
        rating=row["rating"],
        review=row["review_text"],
        liked=bool(row["liked"]),
        rewatch=bool(row["rewatch"]),
        tags=tuple(t for t in (row["tags"] or "").split(",") if t),
    )


def _entry_id(output: str) -> str | None:
    try:
        data = json.loads(output)
    except ValueError:
        return None
    value = data.get("id") if isinstance(data, dict) else None
    return str(value) if value is not None else None


class LetterboxdSync:
    def __init__(self, connect: Callable[[], AbstractContextManager], letterboxd: Letterboxd, now: Callable[[], str]) -> None:
        self.connect = connect
        self.letterboxd = letterboxd
        self.now = now

    def status(self) -> dict[str, int]:
        with self.connect() as conn:
            return library.sync_counts(conn)

    def _slug(self, row) -> str:
        if row["letterboxd_slug"]:
            return row["letterboxd_slug"]
        if row["tmdb_id"] is None:
            raise NotOnLetterboxd("film not on Letterboxd (no TMDB id)")
        try:
            slug = self.letterboxd.slug_for_tmdb(row["tmdb_id"])
        except LbdNotFound as e:
            raise NotOnLetterboxd("film not on Letterboxd") from e
        with self.connect() as conn:
            if not library.set_film_slug(conn, row["film_id"], slug):
                raise NotOnLetterboxd(f"Letterboxd film {slug} is already linked to another tvhub film")
        return slug

    def run(self, *, dry_run: bool = False) -> SyncReport:
        report = SyncReport()
        stale_before = (datetime.fromisoformat(self.now()) - CLAIM_TIMEOUT).isoformat()
        with self.connect() as conn:
            if not dry_run:
                library.release_stale_claims(conn, stale_before)
            queue = library.sync_queue(conn)
        for row in queue:
            if dry_run:
                report.planned.append(row["id"])
                continue
            with self.connect() as conn:
                if not library.claim_diary_entry(conn, row["id"], self.now()):
                    continue
            try:
                output = self.letterboxd.log(self._slug(row), request_from_row(row))
            except LbdMissing:
                with self.connect() as conn:
                    library.release_claim(conn, row["id"])
                raise
            except (LbdError, NotOnLetterboxd) as e:
                with self.connect() as conn:
                    library.mark_sync_failed(conn, row["id"], str(e))
                report.failed.append((row["id"], str(e)))
                continue
            with self.connect() as conn:
                library.mark_synced(conn, row["id"], self.now(), _entry_id(output))
            report.synced += 1
        return report
```

`mark_synced` (Task 5) already keeps `dirty`/`deleted`. Make sure its `CASE` also maps `syncing` → `synced` (it does).

- [ ] **Step 4: Run, expect PASS** — `uv run pytest tests/test_lbsync.py -v`.
- [ ] **Step 5: Commit** — `feat: Letterboxd sync engine with claims`.

### Task 9: Wire the sync into Hub, API, CLI and UI

**Files:**
- Modify: `src/tvhub/config.py`, `src/tvhub/core.py`, `src/tvhub/recommend.py`, `src/tvhub/api.py`, `src/tvhub/errors.py`, `src/tvhub/cli/common.py`, `src/tvhub/cli/__init__.py`, `frontend/src/lib/api.ts`, `frontend/src/lib/LogForm.svelte`, `frontend/src/lib/Diary.svelte`, tests
- Create: `src/tvhub/cli/letterboxd.py`
- Delete: `src/tvhub/cli/lb.py`

**Interfaces:**
- Consumes: Task 8.
- Produces:
  - `Config.letterboxd_sync: bool` (`[letterboxd] sync`, default `False`)
  - `errors.SyncDisabled` → `409 {"error": "sync_disabled"}`
  - `Hub(..., letterboxd_sync: bool = False)`; `Hub.lb_sync: LetterboxdSync | None`
  - `Hub.sync_letterboxd() -> dict` (`{"synced", "failed": [{"id", "error"}]}`)
  - `Hub.sync_letterboxd_quietly() -> None`
  - `Hub.letterboxd_status() -> {"enabled": bool, "counts": dict[str, int]}`
  - `Hub.update_diary(entry_id, req) -> dict`, `Hub.delete_diary(entry_id) -> None`
  - `Hub.log(...)` → `{"diary_entry_id", "lb_sync_state": "pending"}`; recommendation "seen" → `{"item", "diary_entry_id", "lb_sync_state": "pending"}`
  - Routes: `POST /api/letterboxd/sync`, `GET /api/letterboxd/status`, `PATCH /api/diary/{entry_id}`, `DELETE /api/diary/{entry_id}`
  - CLI: `tvhub letterboxd sync [--dry-run]` (exit 1 when anything failed), `tvhub letterboxd status`

- [ ] **Step 1: Write the failing tests** (append to `tests/test_api.py`, reusing its client fixture, built with `letterboxd_sync=True` and the existing stub runner):
  - **Log, then sync:** `POST /api/sessions/{id}/log` returns `lb_sync_state == "pending"`. The background task posts it, so `GET /api/letterboxd/status` shows `counts["synced"] == 1`. FastAPI's `TestClient` runs background tasks before returning.
  - **Sync disabled:** with `letterboxd_sync=False`, `POST /api/letterboxd/sync` → `409 sync_disabled`, the entry stays `pending`, and the stub runner recorded no `log` call.
  - **Edit and delete:** `PATCH /api/diary/{id}` on a synced entry → it shows `lb_sync_state == "dirty"`. `DELETE /api/diary/{id}` → it disappears from `GET /api/diary`. Unknown id → 404.
  - **`retry_pending` is gone:** `Hub.retry_pending` no longer exists, and `startup` with sync enabled posts pending entries.

- [ ] **Step 2: Run, expect FAIL.**

- [ ] **Step 3: Implement.**
  - **`config.py`:** parse `[letterboxd]`. It must be a table; `sync` must be a bool. Raise `ValueError` like the `[turso]` checks otherwise. Set `letterboxd_sync=bool(section.get("sync", False))`.
  - **`errors.py`:** add `class SyncDisabled(Exception)`.
  - **`core.py`:**
    - `__init__` gains `letterboxd_sync: bool = False` and sets `self.lb_sync = LetterboxdSync(self._db, letterboxd, now) if letterboxd_sync else None`.
    - `startup`: replace the `retry_pending` block with `self.sync_letterboxd_quietly()`.
    - Delete `retry_pending`.
    - `log`: add the entry, close the session, and return `{"diary_entry_id": entry_id, "lb_sync_state": "pending"}`. No posting.
    - Add:

```python
    def sync_letterboxd(self) -> dict:
        if self.lb_sync is None:
            raise SyncDisabled("Letterboxd sync is off on this device")
        report = self.lb_sync.run()
        return {"synced": report.synced, "failed": [{"id": i, "error": e} for i, e in report.failed]}

    def sync_letterboxd_quietly(self) -> None:
        if self.lb_sync is None:
            return
        try:
            report = self.lb_sync.run()
        except LbdError as e:
            log.warning("Letterboxd sync skipped: %s", e)
            return
        if report.synced or report.failed:
            log.info("Letterboxd sync: %d copied, %d failed", report.synced, len(report.failed))

    def letterboxd_status(self) -> dict:
        with self._db() as conn:
            counts = library.sync_counts(conn)
        return {"enabled": self.lb_sync is not None, "counts": counts}

    def update_diary(self, entry_id: int, req: LogRequest) -> dict:
        with self._db() as conn:
            if not library.update_diary_entry(conn, entry_id, req):
                raise NotFound(f"diary entry {entry_id}")
            row = conn.execute("SELECT * FROM diary_entry WHERE id = ?", (entry_id,)).fetchone()
        return dict(row)

    def delete_diary(self, entry_id: int) -> None:
        with self._db() as conn:
            if not library.delete_diary_entry(conn, entry_id):
                raise NotFound(f"diary entry {entry_id}")
```

  - **`recommend.py` `feedback`:** remove the posting block and `mark_synced`; for `seen`, return `{"item": …, "diary_entry_id": entry_id, "lb_sync_state": "pending"}`. The engine no longer calls `self.letterboxd.log`.
  - **`api.py`:**
    - Map `SyncDisabled` → 409 `sync_disabled`.
    - The log route and the feedback route (when `status == "seen"`) add `background.add_task(hub.sync_letterboxd_quietly)`.
    - New routes:

```python
    @app.post("/api/letterboxd/sync")
    def letterboxd_sync() -> dict:
        return hub.sync_letterboxd()

    @app.get("/api/letterboxd/status")
    def letterboxd_status() -> dict:
        return hub.letterboxd_status()

    @app.patch("/api/diary/{entry_id}")
    def update_diary(entry_id: int, body: LogBody) -> dict:
        return hub.update_diary(entry_id, body.to_request())

    @app.delete("/api/diary/{entry_id}")
    def delete_diary(entry_id: int) -> dict:
        hub.delete_diary(entry_id)
        return {"deleted": entry_id}
```

    Use whatever `LogBody` → `LogRequest` conversion the log route already uses. Read it and reuse it; don't write a second one.
  - **`cli/common.py`:** `make_hub` passes `letterboxd_sync=config.letterboxd_sync`.
  - **`cli/letterboxd.py`:**
    - Register `letterboxd sync [--dry-run]` and `letterboxd status`.
    - `sync` builds `LetterboxdSync` directly (an explicit command, so it ignores the config flag) with `make_letterboxd(config)` and a `connect` matching `Hub._db`.
    - `sync` prints `copied N, failed M`, one line per failure (`#id: error`) and, with `--dry-run`, the planned entry ids.
    - `sync` exits with `sys.exit(1)` when anything failed.
    - `status` prints the counts.
    - Remove the `lb` registration and delete `cli/lb.py` (its `film` command goes in M6 anyway; its `log` is superseded).
  - **Frontend:**
    - `api.ts`: `LogResult = { diary_entry_id: number; lb_sync_state: 'pending' }`; add `letterboxdStatus()` → `{ enabled: boolean; counts: Record<string, number> }` and `letterboxdSync()`.
    - `LogForm.svelte`: always call `ondone()` after a successful save; remove the pending/error branch.
    - `Diary.svelte`: at the top, show `{pending + failed} waiting for Letterboxd · copied every Monday` when non-zero, and `{dirty + deleted} changes not copied to Letterboxd` when non-zero. When `enabled`, add a **Sync now** button that calls `api.letterboxdSync()` and reloads the status and diary.
    - Add `sync_disabled: 'Letterboxd sync is off on this device.'` to `MESSAGES`.

- [ ] **Step 4: Run** `uv run pytest` and `npm run check`. **Commit** — `feat: diary is the source of truth; Letterboxd sync on demand`.

### Task 10: Weekly GitHub Action

**Files:**
- Create: `.github/workflows/letterboxd-sync.yml`

- [ ] **Step 1: Confirm the session file location.** Run `lbd doctor` and read the `session` line. The workflow must write the session to that same path relative to `$HOME` (expected `~/.letterboxd-cli/session.json`). If it differs, use the real path below.
- [ ] **Step 2: Secrets and variables (user).** Do not paste values into chat.

```bash
gh secret set LBD_SESSION < ~/.letterboxd-cli/session.json
gh secret set TURSO_AUTH_TOKEN          # paste at the prompt
gh variable set TURSO_URL --body "libsql://tvhub-matthieugagne.aws-ca-central-1.turso.io"
```

- [ ] **Step 3: Workflow.**

```yaml
name: letterboxd-sync
on:
  schedule:
    - cron: "0 13 * * 1"   # Monday 13:00 UTC
  workflow_dispatch:
concurrency:
  group: lb-sync
  cancel-in-progress: false
permissions:
  contents: read
jobs:
  sync:
    runs-on: ubuntu-latest
    timeout-minutes: 20
    steps:
      - uses: actions/checkout@v4
      - uses: astral-sh/setup-uv@v6
      - run: uv sync --frozen --no-dev
      - run: uv tool install "git+https://github.com/jamespheffernan/letterboxd-cli.git@bde41a5e39c1c5bc0feffcc45ad8e629d67408d9"
      - name: Restore Letterboxd session
        env:
          LBD_SESSION: ${{ secrets.LBD_SESSION }}
        run: |
          mkdir -p ~/.letterboxd-cli
          printf '%s' "$LBD_SESSION" > ~/.letterboxd-cli/session.json
          chmod 600 ~/.letterboxd-cli/session.json
          lbd auth status
      - name: Write config
        run: |
          cat > ci.config.toml <<EOF
          db_path = "/tmp/tvhub.db"
          [turso]
          url = "${{ vars.TURSO_URL }}"
          [letterboxd]
          sync = true
          EOF
      - name: Sync
        env:
          TURSO_AUTH_TOKEN: ${{ secrets.TURSO_AUTH_TOKEN }}
        run: uv run tvhub --config ci.config.toml letterboxd sync
```

- [ ] **Step 4: Commit** — `ci: weekly Letterboxd sync`.

### ✅ Checkpoint M4

1. Leave sync **off** on the PC. Log a real film you watched (not a test entry: it will be copied to your Letterboxd). `uv run tvhub letterboxd status` shows `pending 1`.
2. `uv run tvhub letterboxd sync --dry-run` lists that entry and nothing is posted.
3. After merging, run `gh workflow run letterboxd-sync`, then `gh run watch`. The run passes, the entry is on letterboxd.com, and `status` shows it `synced`, with `lb_entry_id` set if `lbd` returned one (report whether it did; the edit/delete follow-up needs it).
4. Turn on `[letterboxd] sync = true` in the PC's `config.toml`. Log another film; it reaches Letterboxd within seconds. The Diary page shows the waiting counts and the **Sync now** button.
5. Run the workflow a second time with nothing pending: it passes and posts nothing.

---

# M5 — Recommendations without `lbd`

### Task 11: TMDB candidate pools

**Files:**
- Create: `src/tvhub/pools.py`, `tests/test_pools.py`
- Modify: `src/tvhub/library.py`

**Interfaces:**
- Consumes: `Tmdb` (`recommendations`, `details`, `top_rated`, `discover_with_person`), `TmdbError`.
- Produces:
  - `library.seed_films(conn, limit: int) -> list[Row]` (`film_id, tmdb_id, title, year, rating, liked`; best rating ≥ 5, liked first, newest watch first)
  - `library.excluded_keys(conn, now) -> tuple[set[int], set[str]]` (TMDB ids and plain titles of diary films, `seen_film` films and active exclusions)
  - `pools.PoolCandidate(tmdb_id: int, title: str, year: int | None, rank: int, score: float, origin: Literal["for_you", "acclaimed", "both"])`
  - `pools.build_pool(tmdb, seeds, excluded_tmdb, excluded_titles) -> list[PoolCandidate]`
  - Constants: `SEED_LIMIT = 30`, `FOR_YOU_MIN_VOTES = 300`, `ACCLAIMED_MIN_VOTES = 1500`, `TOP_RATED_PAGES = 5`, `TOP_PEOPLE = 20`, `POOL_LIMIT = 300`

- [ ] **Step 1: Write the failing tests** — `tests/test_pools.py`:

```python
from stub_tmdb import StubTmdb
from tvhub.pools import build_pool
from tvhub.text import plain
from tvhub.tmdb import TmdbDetails, TmdbMovie


def seed(tmdb_id, title):
    return {"tmdb_id": tmdb_id, "title": title}


def setup() -> StubTmdb:
    t = StubTmdb()
    t.movies[1] = TmdbDetails(1, "Taxi Driver", 1976, 114, "Martin Scorsese", None, ((10, "Martin Scorsese"),), ((20, "Robert De Niro"),))
    t.movies[2] = TmdbDetails(2, "Raging Bull", 1980, 129, "Martin Scorsese", None, ((10, "Martin Scorsese"),), ((20, "Robert De Niro"),))
    america = TmdbMovie(100, "Once Upon a Time in America", 1984, 8.4, 6000)
    sequel = TmdbMovie(101, "Taxi Driver 2", 2030, 5.0, 50)
    t.recs[1] = [america, sequel]
    t.recs[2] = [america]
    t.top = [TmdbMovie(200, "12 Angry Men", 1957, 8.5, 9000), TmdbMovie(1, "Taxi Driver", 1976, 8.1, 12000)]
    t.by_person[10] = [TmdbMovie(300, "Shutter Island", 2010, 8.2, 25000), america]
    return t


def test_blend_ranks_shared_and_filters() -> None:
    pool = build_pool(setup(), [seed(1, "Taxi Driver"), seed(2, "Raging Bull")], excluded_tmdb={1, 2}, excluded_titles=set())
    ids = [c.tmdb_id for c in pool]
    assert ids[0] == 100                        # recommended by both seeds and acclaimed via Scorsese
    assert pool[0].origin == "both"
    assert 101 not in ids                       # below the For-you vote floor
    assert 1 not in ids                         # already seen
    assert {200, 300} <= set(ids)
    assert [c.rank for c in pool] == list(range(1, len(pool) + 1))


def test_excluded_titles_drop_candidates() -> None:
    pool = build_pool(setup(), [seed(1, "Taxi Driver")], excluded_tmdb={1}, excluded_titles={plain("12 Angry Men")})
    assert 200 not in [c.tmdb_id for c in pool]


def test_tmdb_failure_gives_empty_pool() -> None:
    t = setup()
    t.fail = True
    assert build_pool(t, [seed(1, "Taxi Driver")], set(), set()) == []
```

- [ ] **Step 2: Run, expect FAIL.**

- [ ] **Step 3: Implement.** `library.py`:

```python
def seed_films(conn: sqlite3.Connection, limit: int) -> list[sqlite3.Row]:
    return conn.execute(
        """SELECT f.id AS film_id, f.tmdb_id, f.title, f.year, MAX(d.rating) AS rating, MAX(d.liked) AS liked,
                  MAX(d.watched_date) AS last_watched
           FROM diary_entry d JOIN film f ON f.id = d.film_id
           WHERE d.lb_sync_state != 'deleted' AND f.tmdb_id IS NOT NULL
           GROUP BY f.id HAVING MAX(d.rating) >= 5
           ORDER BY MAX(d.liked) DESC, last_watched DESC LIMIT ?""",
        (limit,),
    ).fetchall()


def excluded_keys(conn: sqlite3.Connection, now: str) -> tuple[set[int], set[str]]:
    rows = conn.execute(
        """SELECT f.tmdb_id, f.title FROM film f WHERE f.id IN (
             SELECT film_id FROM diary_entry WHERE lb_sync_state != 'deleted'
             UNION SELECT film_id FROM seen_film
             UNION SELECT film_id FROM recommendation_exclusion
               WHERE kind IN ('seen', 'dismissed') OR expires_at IS NULL OR expires_at > ?)""",
        (now,),
    ).fetchall()
    return {r["tmdb_id"] for r in rows if r["tmdb_id"] is not None}, {plain(r["title"]) for r in rows}
```

First move `_plain` out of `recommend.py` (`recommend` imports `library`, so `library` can't import it back): create `src/tvhub/text.py` with the function renamed `plain`, import it in `library.py` (`from .text import plain`), and update `recommend.py` to call `plain`.

`pools.py`:

```python
"""Recommendation candidate pools from TMDB: 'For you' (similar to the user's 5-star films)
and 'Acclaimed' (top rated, boosted when they share directors or cast with those films)."""

import logging
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

from .text import plain
from .tmdb import Tmdb, TmdbError, TmdbMovie

log = logging.getLogger(__name__)

SEED_LIMIT = 30
FOR_YOU_MIN_VOTES = 300
ACCLAIMED_MIN_VOTES = 1500
TOP_RATED_PAGES = 5
TOP_PEOPLE = 20
POOL_LIMIT = 300
PERSON_BOOST = 0.2
BOTH_BONUS = 0.15

Origin = Literal["for_you", "acclaimed", "both"]


@dataclass(frozen=True)
class PoolCandidate:
    tmdb_id: int
    title: str
    year: int | None
    rank: int
    score: float
    origin: Origin


def _normalize(scores: dict[int, float]) -> dict[int, float]:
    if not scores:
        return {}
    lo, hi = min(scores.values()), max(scores.values())
    if hi == lo:
        return {k: 1.0 for k in scores}
    return {k: (v - lo) / (hi - lo) for k, v in scores.items()}


def build_pool(
    tmdb: Tmdb, seeds: Sequence[Any], excluded_tmdb: set[int], excluded_titles: set[str]
) -> list[PoolCandidate]:
    try:
        return _build(tmdb, seeds, excluded_tmdb, excluded_titles)
    except TmdbError as e:
        log.warning("TMDB pools unavailable: %s", e)
        return []


def _build(tmdb: Tmdb, seeds: Sequence[Any], excluded_tmdb: set[int], excluded_titles: set[str]) -> list[PoolCandidate]:
    meta: dict[int, TmdbMovie] = {}

    def keep(m: TmdbMovie) -> bool:
        return m.tmdb_id not in excluded_tmdb and plain(m.title) not in excluded_titles

    hits: Counter[int] = Counter()
    seed_collections: set[int] = set()
    people: Counter[int] = Counter()
    for s in seeds:
        details = tmdb.details(s["tmdb_id"])
        if details.collection_id is not None:
            seed_collections.add(details.collection_id)
        for pid, _ in details.directors:
            people[pid] += 2
        for pid, _ in details.cast:
            people[pid] += 1
        for m in tmdb.recommendations(s["tmdb_id"]):
            if keep(m) and m.vote_count >= FOR_YOU_MIN_VOTES:
                meta[m.tmdb_id] = m
                hits[m.tmdb_id] += 1
    for_you = {i: n + (meta[i].vote_average - 6.5) for i, n in hits.items()}

    acclaimed_people: defaultdict[int, int] = defaultdict(int)
    for page in range(1, TOP_RATED_PAGES + 1):
        for m in tmdb.top_rated(page):
            if keep(m) and m.vote_count >= ACCLAIMED_MIN_VOTES:
                meta[m.tmdb_id] = m
                acclaimed_people[m.tmdb_id] += 0
    for pid, weight in people.most_common(TOP_PEOPLE):
        if weight < 2:
            break
        for m in tmdb.discover_with_person(pid, ACCLAIMED_MIN_VOTES):
            if keep(m):
                meta[m.tmdb_id] = m
                acclaimed_people[m.tmdb_id] += 1
    acclaimed = {i: (meta[i].vote_average - 7) / 2 + PERSON_BOOST * n for i, n in acclaimed_people.items()}

    fy, ac = _normalize(for_you), _normalize(acclaimed)
    blended = {
        i: 0.5 * fy.get(i, 0.0) + 0.5 * ac.get(i, 0.0) + (BOTH_BONUS if i in fy and i in ac else 0.0)
        for i in set(fy) | set(ac)
    }
    ordered = sorted(blended, key=lambda i: (-blended[i], i))[:POOL_LIMIT]
    return [
        PoolCandidate(
            tmdb_id=i, title=meta[i].title, year=meta[i].year, rank=rank, score=round(blended[i] * 100, 1),
            origin="both" if i in fy and i in ac else ("for_you" if i in fy else "acclaimed"),
        )
        for rank, i in enumerate(ordered, 1)
    ]
```

The spec's same-collection filter needs each candidate's collection, which TMDB list endpoints don't return (one `details` call per candidate would be too many). `seed_collections` is collected here for the tuning issue; record that in the follow-up issue rather than adding per-candidate calls now. Remove the variable if the reviewer prefers no unused code. **Flag this to the user at plan review.**

- [ ] **Step 4: Run, expect PASS** — `uv run pytest tests/test_pools.py -v`.
- [ ] **Step 5: Commit** — `feat: TMDB recommendation pools`.

### Task 12: Engine without Letterboxd

**Files:**
- Modify: `src/tvhub/recommend.py`, `src/tvhub/core.py`, `src/tvhub/library.py`, `src/tvhub/config.py`, `frontend/src/lib/Recommended.svelte`, `frontend/src/lib/api.ts`, `tests/test_recommend.py`, `tests/test_recommend_api.py`

**Interfaces:**
- Consumes: Task 11; `library.find_or_create_film`.
- Produces:
  - `RecommendationEngine(db_path, justwatch, tmdb, llm, config, subscribed, *, now, turso)` (no `letterboxd`)
  - `Source = Literal["llm", "tmdb", "both"]`
  - `resolve_pick(justwatch, title, year) -> ResolvedFilm | None`
  - `ResolvedFilm(tmdb_id: int, title: str, year: int | None, justwatch_id: str, poster_url: str | None, available: tuple[str, ...])`
  - `library.finish_recommendation_batch(conn, batch_id, status, error=None, note=None)`
  - The `latest()` batch dict includes `note`

- [ ] **Step 1: Write the failing tests** (in `tests/test_recommend.py`). Build the engine with `StubTmdb`, the existing DeepSeek stub and `StubJustWatch`, and **no Letterboxd argument**:
  - **Pool to batch:** a seeded diary (one 5★ film with a TMDB id) plus `StubTmdb` recommendations produces a batch in which a TMDB-pool title chosen by the stub LLM has `source == "tmdb"` and a `film_id` whose `tmdb_id` matches.
  - **TMDB down:** with `StubTmdb.fail = True`, the batch still completes from the LLM proposals plus JustWatch, and `latest()["batch"]["note"]` mentions TMDB.
  - **Seen films excluded:** a candidate whose TMDB id is in the diary is never persisted.
  - **No `lbd`:** the engine has no `letterboxd` attribute, so nothing can reach `lbd`.

  Read the existing tests first and adapt their fixtures (they currently feed `lbd recs` and `cache_rows` JSON through a runner). Replace those inputs with `StubTmdb` data, keep each test's intent, and delete tests that only covered `lbd` parsing (`_slug_from_uri`, `_lbd_candidates`).

- [ ] **Step 2: Run, expect FAIL.**

- [ ] **Step 3: Implement** in `recommend.py`:
  - Imports: drop `Letterboxd`, `LbdError` and `slug_from_ref`; add `Tmdb`, `build_pool`, `PoolCandidate`, `SEED_LIMIT` and `plain`.
  - `Source = Literal["llm", "tmdb", "both"]`.
  - `ResolvedFilm` gets the new fields above (no `FilmInfo`). `resolve_pick(justwatch, title, year)` keeps the JustWatch matching loop and returns `ResolvedFilm(hit.tmdb_id, hit.title, hit.year, hit.justwatch_id, hit.poster_url, tuple(sorted(offered_services(list(offers)))))`.
  - Delete `_LbdCandidate`, `_slug_from_uri` and `_lbd_candidates`.
  - `_collect_exclusions` → `return library.excluded_keys(conn, self.now())`, which yields `(excluded_tmdb, excluded_titles)`. Delete the lbd cache loop.
  - `_build_profile`:
    - keep the diary section;
    - replace the lbd ratings section with the same lines computed from `library.list_diary(conn)`: the rating distribution over all diary ratings, "Highest-rated films" (top 30 by rating), and "Other liked films" (liked with no rating);
    - deduplicate per film by keeping its highest rating.
  - `_run`:

```python
    def _run(self, batch_id: int) -> None:
        excluded_tmdb, excluded_titles = self._collect_exclusions()
        profile = self._build_profile()
        with self._db() as conn:
            seeds = library.seed_films(conn, SEED_LIMIT)
        pool = build_pool(self.tmdb, seeds, excluded_tmdb, excluded_titles)
        if not pool and seeds:
            self._note = "TMDB unavailable: built from AI proposals and streaming titles only."
        streaming = self._streaming_candidates(excluded_titles)
        proposals = self._propose(profile, excluded_titles)
        picks = self._blend(profile, proposals, pool, streaming, excluded_tmdb, excluded_titles)
        ...  # unchanged from here
```

    `run_refresh` resets `self._note = None` first and passes `note=self._note` to `finish_recommendation_batch`. The `note` column exists since M2; add the `note` parameter to `library.finish_recommendation_batch` and select it in `latest_recommendation_batch`.
  - `_propose`: drop the `excluded_slugs` parameter (it was only used for the hint list).
  - `_blend`:
    - `lbd_pool` becomes `pool: list[PoolCandidate]`, and `excluded_slugs` becomes `excluded_tmdb: set[int]`;
    - prompt text: "Letterboxd candidates" → "TMDB candidates (ranked: similar to the user's favourites, and acclaimed films sharing their directors or cast)";
    - every `'letterboxd'` source literal in the prompt and the validation becomes `'tmdb'`;
    - the `lbd score` line text becomes `score`;
    - `resolve_spec` calls `resolve_pick(self.justwatch, …)` and drops the pick if `resolved.tmdb_id in excluded_tmdb or plain(resolved.title) in excluded_titles`;
    - `score_item(..., pool_rank=c.rank, pool_size=len(pool), ...)`;
    - `ScoredPick(pool_rank=…, pool_score=c.score)`.
  - `_persist`:

```python
                film_id = library.find_or_create_film(
                    conn, title=resolved.title, year=resolved.year, tmdb_id=resolved.tmdb_id,
                    justwatch_id=resolved.justwatch_id, poster_url=resolved.poster_url,
                )
                library.set_justwatch_match(conn, film_id, resolved.justwatch_id, resolved.poster_url)
                library.add_recommendation_item(
                    conn, batch_id, position, film_id, resolved.title, resolved.year, resolved.poster_url,
                    available, pick.source, pick.score, pick.pool_score, pick.llm_confidence, pick.reason,
                )
                library.upsert_recommendation_exclusion(conn, film_id, "shown", now, expires_at)
```

  - `core.py`: build the engine as `RecommendationEngine(db_path, justwatch, self.tmdb, llm, rec_config, self.subscribed, now=now, turso=turso)`. `self.tmdb` must be set before this line.
  - `config.py`: remove `lbd_pages` from `RecommendConfig` and from `load_config`. If a user config still has `lbd_pages`, ignore it silently (same as other unknown keys today).
  - Frontend:
    - `Recommended.svelte`: `SOURCE_LABEL = { llm: 'AI', tmdb: 'TMDB', letterboxd: 'Letterboxd', both: 'Both' }`;
    - show `data.batch.note` as a muted line when present;
    - in the `api.ts` item type, `source` adds `'tmdb'` and `lbd_score` becomes `pool_score`;
    - the batch type gains `note: string | null`.

- [ ] **Step 4: Run** `uv run pytest` and `npm run check`. **Commit** — `feat(recommend): TMDB pools replace lbd`.

### ✅ Checkpoint M5

1. With `config.nolbd.toml` (from M3), run `uv run tvhub --config config.nolbd.toml recommend refresh`, then `recommend show`. A full batch appears, with `tmdb`, `llm` and `both` sources, and no `lbd` errors in the log.
2. Open the Recommended page and check that:
   - the labels show;
   - **Open** works;
   - **Seen** logs a pending diary entry and the item disappears from the next refresh.
3. Remove `TMDB_API_KEY` for one run (`TMDB_API_KEY= uv run …`). The batch still completes, and the note is shown.
4. Show the user the top 15 next to the spike's list for a sanity check. Tuning is the follow-up issue, not this checkpoint.

---

# M6 — Remove Letterboxd from everything but the sync

### Task 13: Delete dead Letterboxd code and prove the app runs without `lbd`

**Files:**
- Modify: `src/tvhub/letterboxd.py`, `src/tvhub/models.py`, `src/tvhub/core.py`, `src/tvhub/library.py`, `src/tvhub/cli/common.py`, `src/tvhub/cli/jw.py`, `tests/test_letterboxd.py`, tests using `FilmInfo`/`upsert_film`
- Create: `tests/test_no_letterboxd.py`

- [ ] **Step 1: Write the failing test** — `tests/test_no_letterboxd.py` runs the user flow through the API with a `Letterboxd` whose runner raises `LbdMissing` for every command, and `letterboxd_sync=False`:

```python
from pathlib import Path

from fastapi.testclient import TestClient

from fake_roku import FakeRoku
from stub_justwatch import StubJustWatch
from stub_tmdb import StubTmdb
from tvhub.api import create_app
from tvhub.core import Hub
from tvhub.letterboxd import LbdMissing, Letterboxd
from tvhub.roku import Roku
from tvhub.tmdb import TmdbDetails


def missing(args: list[str]) -> str:
    raise LbdMissing(" ".join(args), "lbd not installed")


def test_whole_app_without_letterboxd(tmp_path: Path) -> None:
    tmdb = StubTmdb()
    fake = FakeRoku()
    hub = Hub(tmp_path / "t.db", Letterboxd(missing), StubJustWatch(), lambda: Roku("x", transport=fake.transport),
              ["tubi"], sleep=lambda s: None, tmdb=tmdb)
    hub.startup()
    client = TestClient(create_app(hub))
    hit = client.get("/api/search", params={"q": "<a title StubJustWatch knows>"}).json()["results"][0]
    tmdb.movies[hit["tmdb_id"]] = TmdbDetails(hit["tmdb_id"], hit["title"], hit["year"], 90, "Someone", None)
    film = client.get("/api/films", params={"ref": f"tmdb:{hit['tmdb_id']}"}).json()["film"]
    assert client.get(f"/api/films/{film['id']}").status_code == 200
    plan = client.get(f"/api/films/{film['id']}").json()["plans"][0]
    session = client.post(f"/api/films/{film['id']}/play", json={"service_id": plan["service_id"], "kind": plan["kind"]}).json()
    logged = client.post(f"/api/sessions/{session['session_id']}/log", json={"watched_date": "2026-12-21", "rating": 4}).json()
    assert logged["lb_sync_state"] == "pending"
    assert [e["title"] for e in client.get("/api/diary").json()] == [hit["title"]]
    assert client.get("/api/letterboxd/status").json()["counts"]["pending"] == 1
```

  Fill in the search query and the log body shape from `stub_justwatch.py` and the log route's body model.

- [ ] **Step 2: Run** — it should already pass after M5. If it fails, the failure points at a remaining Letterboxd dependency on the main path: fix that dependency, not the test.
- [ ] **Step 3: Delete dead code.**
  - `letterboxd.py`: remove `film`, `recs` and `cache_rows`, and any regexes only they used. Keep `slug_from_ref`, `film_url`, `log`, `slug_for_tmdb`, `_run`/`_json` and the error classes.
  - `models.py`: remove `FilmInfo` if nothing imports it any more (`grep -rn FilmInfo src tests`).
  - `library.py`: remove `upsert_film` and `ensure_film` once no caller remains. Production callers are gone after M3 and M5; tests should use `find_or_create_film`.
  - `core.py`: remove the `slug_resolver` parameter and the `resolve_slug` import if still present. `Hub` keeps `letterboxd` only to build `LetterboxdSync`.
  - `tests/test_letterboxd.py`: delete the tests for removed methods.
  - Search for leftovers with `grep -rn "lbd_pages\|cache_rows\|\.recs(\|\.film(slug\|import_export\|importer" src tests frontend/src`; it must come back empty.
  - Update `README.md` (if it documents the importer, `tvhub lb …`, or Letterboxd links as the way to open films). Describe the new behaviour in user terms: films come from search, the diary is tvhub's, and Letterboxd gets a weekly copy.
- [ ] **Step 4: Run** `uv run pytest` and `npm run check`. **Commit** — `refactor: Letterboxd only in the sync`.

### ✅ Checkpoint M6 (final, real runtime)

1. Temporarily rename `~/.local/bin/lbd.exe` to `lbd.exe.off`, run `uv run tvhub serve`, then do a whole evening's flow:
   - search a new film, open it, play it on the TV and log it;
   - open the Diary and Recommended, and refresh recommendations;
   - check that everything works and that Diary shows "1 waiting for Letterboxd".
2. Rename `lbd.exe` back. Press **Sync now** (or wait for Monday); the entry reaches Letterboxd.
3. Update issue #54's checklist with evidence, and file the two follow-up issues named in it: edit/delete sync (spike first), and TMDB pool tuning, including the same-collection filter (deferred in Task 11) and recent-film vote floors.
4. Delete the `tvhub-backup-YYYYMMDD` Turso copy only after the user confirms.

---

## Spec coverage

| Spec § | Task |
|---|---|
| 1 Purpose / no Letterboxd on main path | M3, M5, Task 13 test |
| 2 Evidence | Global constraints, deviation 8 |
| 3.1–3.3 Identity, references, `find_or_create_film` | 4, 6 |
| 3.4 Diary sync fields | 4, 8 |
| 3.5 Migration (slug optional, backfill, film_id refs, state mapping) | 2 (backfill), 3, 4, 5 |
| 4 Film details and lookup | 1, 6, 7 |
| 5.1–5.4 Sync boundary, states, claims, per-entry | 8 |
| 5.5 Triggers (weekly Action, PC, phone/cloud waiting count) | 9, 10 |
| 6 Recommendations | 11, 12 |
| 7 Removals | 5 (importer), 7 (`lb film`), 9 (`lb log`), 12 (`lbd_pages`), 13 |
| 8 Error handling | 6 (TMDB down, Letterboxd ref), 8 (sync failures), 12 (TMDB down), 1 (no key) |
| 9 Testing | 2, 4, 6, 8, 9, 11, 12, 13 |
| 10 Effect on #55 | Out of scope here; tracked in #55 |
| 11 Risks | Checkpoints M1 (wrong matches), M4 (session, cron), M5 (pool quality) |
