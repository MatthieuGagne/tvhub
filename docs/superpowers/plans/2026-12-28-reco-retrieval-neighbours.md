# Retrieval from neighbours with rotating seeds (#190) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Each refill draws candidates from the crowd and content neighbours of a rotating subset of my
positive films, and from TMDB sources on rotating seeds and deeper pages, so consecutive pools overlap far
less and refills stop running dry.

**Architecture:** A pure module `tvhub.reco.retrieve` picks this refill's seeds (a deterministic window
over a fixed shuffle of the positives, advanced by the refill count) and merges their stored neighbours
(`Neighbors.for_film`, shipped in #189). `RecommendationEngine._refill` adds those ids to the TMDB-gathered
set; they flow through the existing meta/slot/taste/availability pipeline unchanged. `gather` takes rotated
TMDB seeds and a rotating discover page. No active reco version = no neighbour source = v2 behaviour.

**Tech Stack:** Python 3.13, sqlite/Turso, pytest, TMDB API.

**Spec:** `docs/superpowers/specs/2026-12-27-reco-engine-v3-design.md` §2 Retrieval; epic #187.

## Global Constraints

- $0 beyond existing DeepSeek spend; no new paid calls. JustWatch budget still counts network lookups only.
- Existing exclusions (diary, seen, shown, dismissed, Maybe later cooldown) and the JustWatch availability
  filter stay.
- No model yet (no `reco_active` row) = v2 behaviour.
- Positive = `reco.labels.label(...)` returns `y == 1` (rated ≥ 3★ or liked, not abandoned).
- Ranking is out of scope (#192); neighbour candidates are scored by the existing taste formula.
- No schema change.

## File structure

| File | Responsibility |
|---|---|
| `src/tvhub/reco/retrieve.py` (new) | `rotate`, `neighbour_candidates`: seed rotation and neighbour merge, pure |
| `src/tvhub/library.py` | `positive_tmdb_ids`, `refill_count`; `seed_films` loses its LIMIT |
| `src/tvhub/tmdb.py`, `tests/stub_tmdb.py` | `page` on `discover_with_person` / `discover_with_keyword` |
| `src/tvhub/pools.py` | `gather(..., page=)` passes the rotating page to discover calls |
| `src/tvhub/recommend.py` | `_refill` rotates TMDB seeds, adds neighbour candidates, fills missing titles lazily |
| `src/tvhub/core.py` | builds `Neighbors` before the engine and passes it in |

---

### Task 1: Seed rotation and neighbour merge

**Files:**
- Create: `src/tvhub/reco/retrieve.py`
- Test: `tests/test_reco_retrieve.py`

**Interfaces:**
- Consumes: `tvhub.reco.neighbors.NeighborSet(crowd, content)` — lists of `(tmdb_id, score)`.
- Produces:
  - `rotate(items: Sequence[T], index: int, n: int, *, salt: int = 0, key: Callable[[T], Any] | None = None) -> list[T]`
  - `neighbour_candidates(sets: Iterable[NeighborSet], per_seed: int) -> dict[int, float]`
  - constants `NEIGHBOUR_SEEDS = 12`, `PER_SEED = 25`

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_reco_retrieve.py
from tvhub.reco.neighbors import NeighborSet
from tvhub.reco.retrieve import neighbour_candidates, rotate


def test_rotate_covers_every_item_before_repeating():
    items = list(range(10))
    windows = [rotate(items, i, 4) for i in range(3)]       # 4 + 4 + 2 wrap → all 10 seen
    assert set().union(*map(set, windows)) == set(items)
    assert all(len(w) == 4 and len(set(w)) == 4 for w in windows)


def test_rotate_is_deterministic_and_order_independent():
    assert rotate([3, 1, 2, 5], 1, 2) == rotate([5, 2, 1, 3], 1, 2)
    rows = [{"tmdb_id": i} for i in (4, 1, 3)]
    assert rotate(rows, 0, 2, key=lambda r: r["tmdb_id"]) == rotate(rows[::-1], 0, 2, key=lambda r: r["tmdb_id"])


def test_rotate_small_or_empty_input():
    assert sorted(rotate([1, 2], 7, 5)) == [1, 2]
    assert rotate([], 3, 5) == []


def test_consecutive_windows_differ():
    items = list(range(100))
    assert not set(rotate(items, 0, 12)) & set(rotate(items, 1, 12))


def test_neighbour_candidates_merges_crowd_and_content_and_caps_per_seed():
    a = NeighborSet(crowd=[(1, 0.9), (2, 0.8), (3, 0.1)], content=[(2, 0.7)])
    b = NeighborSet(crowd=[], content=[(1, 0.5)])
    got = neighbour_candidates([a, b], per_seed=2)
    assert set(got) == {1, 2}                    # 3 is past the per-seed cap
    assert got[1] > got[2]                       # 1 reached from two seeds
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_reco_retrieve.py -v` — Expected: FAIL, `ModuleNotFoundError: tvhub.reco.retrieve`.

- [ ] **Step 3: Implement**

```python
# src/tvhub/reco/retrieve.py
"""Refill retrieval: which positives seed this refill, and the candidates their neighbours give."""

import random
from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from typing import Any, TypeVar

from .neighbors import NeighborSet

T = TypeVar("T")

NEIGHBOUR_SEEDS = 12
PER_SEED = 25


def rotate(
    items: Sequence[T], index: int, n: int, *, salt: int = 0, key: Callable[[T], Any] | None = None
) -> list[T]:
    """Window `index` of size `n` over a fixed shuffle of `items`: successive refills walk the whole set.

    The shuffle is seeded and taken over the items sorted by `key` (the item itself when omitted), so it
    does not depend on input order and survives restarts; a new positive changes the shuffle, which is fine.
    """
    if not items:
        return []
    order = sorted(items, key=key)
    random.Random(salt).shuffle(order)
    if len(order) <= n:
        return order
    start = (index * n) % len(order)
    return [order[(start + i) % len(order)] for i in range(n)]


def neighbour_candidates(sets: Iterable[NeighborSet], per_seed: int) -> dict[int, float]:
    """Candidate id -> summed similarity over the top `per_seed` crowd and content neighbours of each seed."""
    scores: defaultdict[int, float] = defaultdict(float)
    for s in sets:
        for column in (s.crowd, s.content):
            for tmdb_id, score in column[:per_seed]:
                scores[tmdb_id] += score
    return dict(scores)
```

- [ ] **Step 4: Run to verify pass** — `uv run pytest tests/test_reco_retrieve.py -v` → PASS.
- [ ] **Step 5: Commit** — `feat(reco): seed rotation and neighbour merge (#190)`

---

### Task 2: Rotating TMDB seeds and deeper discover pages

**Files:**
- Modify: `src/tvhub/tmdb.py` (`discover_with_person`, `discover_with_keyword`)
- Modify: `tests/stub_tmdb.py` (same two methods)
- Modify: `src/tvhub/pools.py` (`gather`)
- Modify: `src/tvhub/library.py` (`seed_films`, new `refill_count`, new `positive_tmdb_ids`)
- Test: `tests/test_pools.py`, `tests/test_library.py` (or the file holding `seed_films` tests — grep first)

**Interfaces:**
- Produces:
  - `Tmdb.discover_with_person(person_id, min_votes, page: int = 1)`
  - `Tmdb.discover_with_keyword(keyword_id, *, min_votes, released_after=None, page: int = 1)`
  - `gather(..., love_seeds, page: int = 1)` — passes `page` to every discover call
  - `library.seed_films(conn) -> list[Row]` (no limit; all 5★ films, same order)
  - `library.refill_count(conn) -> int` — rows in `recommendation_refill`
  - `library.positive_tmdb_ids(conn) -> list[int]` — `rated_history` rows where `labels.label(rating, liked, abandoned)` is `(1, _)`
  - `pools.DISCOVER_PAGES = 3` — page cycle length

- [ ] **Step 1: Failing tests**

```python
# tests/test_pools.py
def test_gather_passes_page_to_discover_calls():
    tmdb = StubTmdb()
    tmdb.movies[1] = TmdbDetails(1, "Seed", 1990, None, None, None, directors=((7, "Dir"),))
    tmdb.by_person_pages[(7, 2)] = [TmdbMovie(4, "Deep", 1995, 7.5, 9000)]
    tmdb.by_keyword_pages[(50, 2)] = [TmdbMovie(5, "DeepKw", 1980, 7.0, 900)]
    w = Weights(keywords={50: 1.0})
    movies, _, _ = gather(tmdb, [{"tmdb_id": 1}], w, RecommendConfig(favourite_directors=()),
                          date(2026, 12, 20), set(), [], page=2)
    assert {4, 5} <= set(movies)
    assert all(c["page"] == 2 for c in tmdb.keyword_calls)
```

```python
# library tests
def test_positive_tmdb_ids_uses_labels(conn):   # use the file's existing diary fixture helpers
    # diary: 5★ (pos), 3★ (pos), liked unrated (pos), 2★ (neg), 4★ abandoned (neg), unrated (none)
    ...build rows with the file's helper...
    assert sorted(library.positive_tmdb_ids(conn)) == [<5★ id>, <3★ id>, <liked id>]


def test_refill_count(conn):
    assert library.refill_count(conn) == 0
    library.log_refill(conn, "2026-12-28T00:00:00+00:00", [1])
    library.log_refill(conn, "2026-12-28T01:00:00+00:00", [2])
    assert library.refill_count(conn) == 2
```

(Implementer: fill the diary rows with the helper the library test file already uses for `rated_history`;
the assertion is the contract.)

- [ ] **Step 2: Run** `uv run pytest tests/test_pools.py -k page -v` → FAIL (`page` unexpected / stub attrs missing).

- [ ] **Step 3: Implement**

`tmdb.py`: add `page: int = 1` to both methods and pass `page=page` into `self._movies(...)`.

`stub_tmdb.py`: add `self.by_person_pages: dict[tuple[int, int], list[TmdbMovie]] = {}` and
`self.by_keyword_pages: dict[tuple[int, int], list[TmdbMovie]] = {}`; both methods take `page=1`, record
`"page": page` in `keyword_calls`, return the `*_pages[(id, page)]` entry when present, else the existing
list on page 1 and `[]` on other pages.

`pools.py`:
```python
DISCOVER_PAGES = 3
...
def gather(tmdb, seeds, weights, cfg, today, excluded_tmdb, love_seeds, page: int = 1):
    ...
            found = tmdb.discover_with_person(pid, cfg.new_min_votes, page=page)
    ...
            found = tmdb.discover_with_keyword(kid, min_votes=cfg.gem_min_votes, page=page)
    ...
            found = tmdb.discover_with_keyword(kid, min_votes=cfg.new_min_votes, released_after=cutoff, page=page)
```
Leave `SEED_LIMIT = 30` (now the rotation window size). `build_pool` is untouched.

`library.py`:
```python
def seed_films(conn):            # drop the `limit` parameter and `LIMIT ?`; ORDER BY kept
    ...

def refill_count(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COUNT(*) FROM recommendation_refill").fetchone()[0]

def positive_tmdb_ids(conn: sqlite3.Connection) -> list[int]:
    """Diary films the labels call positive: the seeds neighbour retrieval rotates over."""
    from .reco.labels import label   # or a top-level import if it creates no cycle
    out = []
    for r in rated_history(conn):
        lab = label(r["rating"], bool(r["liked"]), bool(r["abandoned"]))
        if lab is not None and lab[0] == 1:
            out.append(r["tmdb_id"])
    return out
```
Update every `seed_films(conn, ...)` caller: `recommend.py:799` (Task 3 rotates it) and
`seen_session.py:134` — that one keeps its old behaviour with `seed_films(conn)[:SEED_LIMIT]`.

- [ ] **Step 4: Run** `uv run pytest tests/test_pools.py tests/test_library.py -v` → PASS.
- [ ] **Step 5: Commit** — `feat(reco): rotating TMDB seeds and discover pages (#190)`

---

### Task 3: Neighbour candidates in the refill

**Files:**
- Modify: `src/tvhub/recommend.py` (`RecommendationEngine.__init__`, `_refill`, availability loop)
- Modify: `src/tvhub/core.py:179-185` (construct `Neighbors` first, pass it in)
- Test: `tests/test_recommend.py`

**Interfaces:**
- Consumes: Task 1 `rotate`, `neighbour_candidates`, `NEIGHBOUR_SEEDS`, `PER_SEED`; Task 2
  `library.refill_count`, `library.positive_tmdb_ids`, `library.seed_films(conn)`, `gather(..., page=)`,
  `DISCOVER_PAGES`; #189 `Neighbors.for_film(tmdb_id) -> NeighborSet`.
- Produces: `RecommendationEngine(..., neighbors: Neighbors | None = None)`.

- [ ] **Step 1: Failing tests** (in `tests/test_recommend.py`, using the file's `make_engine`/`seed_film`
helpers and `FakeJustWatch` hits)

```python
class FakeNeighbors:
    def __init__(self, by_film):
        self.by_film, self.calls = by_film, []
    def for_film(self, tmdb_id):
        self.calls.append(tmdb_id)
        return self.by_film.get(tmdb_id, NeighborSet([], []))


def test_refill_banks_a_neighbour_of_a_positive_film(tmp_path, llm):
    # Positive diary film 10 (4★); TMDB gives nothing; neighbour 500 exists only via Neighbors,
    # has TMDB details (title "Crowd Pick") and a FakeJustWatch hit on tubi.
    ...
    engine.neighbors = FakeNeighbors({10: NeighborSet([(500, 0.9)], [])})
    engine.refresh()  # or the helper the file uses to run a refill synchronously
    assert 500 in pool_tmdb_ids(tmp_path)
    assert "Crowd Pick" in jw.searched_titles   # title filled lazily from TMDB


def test_refill_rotates_neighbour_seeds(tmp_path, llm):
    # 30 positive diary films; two refills
    ...
    first, second = run_refill(), run_refill()
    assert not set(first_calls) & set(second_calls)   # FakeNeighbors.calls split per refill


def test_excluded_neighbour_is_logged_and_dropped(tmp_path, llm):
    # neighbour 500 is in the diary → never banked, but present in the logged refill candidates
    ...
    assert 500 in library.refill_candidates(conn)[-1]


def test_no_neighbors_keeps_v2_behaviour(tmp_path, llm):
    # engine built without neighbors: existing refill tests already cover it; assert no crash and
    # the TMDB-gathered film is still banked.
```

(Implementer: write these against the existing helpers in the file; adapt names, keep each assertion.)

- [ ] **Step 2: Run** `uv run pytest tests/test_recommend.py -k neighbour -v` → FAIL.

- [ ] **Step 3: Implement**

`__init__`: add `neighbors: Neighbors | None = None` keyword, store as `self.neighbors`.

`_refill`, seed section:
```python
with self._db() as conn:
    index = library.refill_count(conn)
    seeds = rotate(library.seed_films(conn), index, SEED_LIMIT)   # rows: sort key must be tmdb_id
    positives = library.positive_tmdb_ids(conn)
    ...
gathered = gather(self.tmdb, seeds, weights, self.config, today, excluded_tmdb,
                  list(seeds_by_love), page=1 + index % DISCOVER_PAGES)
```
`sqlite3.Row` is not orderable: call `rotate(rows, index, SEED_LIMIT, key=lambda r: r["tmdb_id"])`.

Neighbour retrieval, right after `gather`:
```python
neighbour_ids: dict[int, float] = {}
if self.neighbors is not None and positives:
    seeds_nb = rotate(positives, index, NEIGHBOUR_SEEDS, salt=1)
    neighbour_ids = neighbour_candidates((self.neighbors.for_film(t) for t in seeds_nb), PER_SEED)
neighbour_excluded = {t for t in neighbour_ids if t in excluded_tmdb}
for t in neighbour_excluded:
    del neighbour_ids[t]
with self._db() as conn:
    library.log_refill(conn, self.now(), set(movies) | gather_excluded | set(neighbour_ids) | neighbour_excluded)
drops["excluded"] += len(gather_excluded) + len(neighbour_excluded - gather_excluded)
```
Then add neighbours to `gathered_movies` with an empty title (resolved later):
```python
for tmdb_id in neighbour_ids:
    gathered_movies.setdefault(tmdb_id, TmdbMovie(tmdb_id, "", None))
```
The year comes from `meta.release_date` when building the `Candidate`: where the gathered loop builds
`Candidate(tmdb_id, movie.title, movie.year, ...)`, use
`movie.year if movie.year is not None else _year_of(meta.release_date)` (small helper, `int(date[:4])`).

Availability loop: before `self._lookup_offers(conn, c)`, when `not c.title`, fill it:
```python
def _titled(self, conn, c: Candidate) -> Candidate | None:
    if c.title:
        return c
    film = library.get_film_by_tmdb(conn, c.tmdb_id)
    if film is not None:
        return replace(c, title=film["title"], year=c.year or film["year"])
    try:
        d = self.tmdb.details(c.tmdb_id)
    except TmdbError as e:
        log.warning("TMDB details %s skipped: %s", c.tmdb_id, e)
        return None
    self._posters[d.tmdb_id] = d.poster_url
    return replace(c, title=d.title, year=c.year or d.year)
```
`None` → `drops["unresolved"] += 1; continue`. After titling, apply the title exclusion
(`plain(c.title) in excluded_titles` → `drops["excluded"]`). Only budgeted candidates are titled, so at
most `refill_budget` extra TMDB calls per refill.

`core.py`: build `self.neighbors = Neighbors(...)` before `self.recommender`, pass `neighbors=self.neighbors`.

- [ ] **Step 4: Run** `uv run pytest tests/test_recommend.py tests/test_recommend_api.py tests/test_pools.py tests/test_reco_retrieve.py -v` → PASS.
- [ ] **Step 5: Commit** — `feat(reco): refills draw from neighbours of rotating positives (#190)`

---

### Task 4: Deploy and measure

- [ ] **Step 1:** Before merging, record the baseline: `uv run tvhub reco eval` → note `pool overlap` (last 10 refills).
- [ ] **Step 2:** Merge, deploy (existing release flow), then trigger refills from the app until ≥ 5 new ones
  are logged (Refresh in the phone app over USB, `pwsh frontend/scripts/emulator.ps1` for the emulator).
- [ ] **Step 3:** `uv run tvhub reco eval` again; overlap over the new refills must be far below the baseline
  (target ≤ half), and the refill stats show no 0-film refill (`drops` in the latest batch).
- [ ] **Step 4:** Post both numbers on #190; on close, delete its row from `docs/backlog.md` and tick #190 in #187.

## Self-review notes

- Spec §2 bullets: neighbours + rotation (Tasks 1, 3); TMDB sources deeper pages (Task 2); DeepSeek
  proposals and want list unchanged (already in `_refill`); exclusions and JustWatch filter unchanged.
- `rotate` carries `key` from Task 1 so Task 3 can pass `sqlite3.Row` seeds.
