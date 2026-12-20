# Recommendation engine v2 — slice 1 (slots and scoring) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Batches of New / Gem / Classic picks, scored in code from the diary and blended 50/50 with DeepSeek's in-slot rank, built robustly on Turso.

**Architecture:** Pure, separately tested modules for slot rules (`slots.py`) and taste scoring (`taste.py`); a TMDB metadata cache (`tmdb_meta`) feeding both; `pools.py` gathers candidates; `recommend.py` orchestrates two DeepSeek calls (proposals by title, ranking by ID), availability checks and one short final write.

**Tech Stack:** Python 3.13, FastAPI, libsql/SQLite, httpx, pytest; Svelte 5 + TypeScript frontend.

**Spec:** `docs/superpowers/specs/2026-12-20-recommendation-engine-v2-design.md` (slice 1 = §2–§10). Requirements: issue #94 and its 2026-12-20 lessons comment.

## Global Constraints

- Exclusion is applied in code only; no prompt contains an exclusion list (L1).
- The ranking call returns candidate IDs; titles from DeepSeek are only accepted from the proposal call and only after TMDB resolution (title match, year ±1, `(year)` suffix stripped) (L2).
- Shortlist per slot = 3 × slot size (L3).
- Drop reasons are exactly: `excluded`, `unresolved`, `unavailable`, `below_floor`, `duplicate` (L4).
- JustWatch is availability-only; `_streaming_candidates` is deleted (L5).
- The final persist is one transaction using `executemany`; exclusions are written only there (L6, L7).
- `latest()` issues no write unless a `running` batch exists (L8).
- Defaults: slots new=4, gem=8, classic=3; `fame_votes`=5000; `new_window_years`=2; `new_min_votes`=50; `gem_min_votes`=150; favourite-director boost +15.
- **No rating floor:** TMDB `vote_average` never filters or ranks (user loves bad movies); it is stored for display only. Discover queries sort by `popularity.desc`.
- Default `favourite_directors`: Quentin Tarantino, Martin Scorsese, David Lynch, John Carpenter, Joel Coen, Ethan Coen, Brian De Palma, Lana Wachowski, Lilly Wachowski, Paul Thomas Anderson.
- Run tests with `uv run pytest`; frontend checks with `npm run check` and `npm run build` in `frontend/`.
- Commit with the eval `commit` namespace, one commit per task.

## File structure

| File | Responsibility |
|---|---|
| `src/tvhub/db.py` | schema v2 columns, `tmdb_meta` table, `migrate_v2` |
| `src/tvhub/tmdb.py` | `TmdbDetails` gains `keywords`, `release_date`, `vote_average`, `vote_count`; `discover_with_keyword` |
| `src/tvhub/library.py` | `tmdb_meta` read/write, batched item/exclusion insert, stats column |
| `src/tvhub/config.py` | slot/floor/favourite settings in `RecommendConfig`; `llm_share`, `surprise_share` removed |
| `src/tvhub/slots.py` (new) | `Slot`, `classify(meta, today, cfg) -> Slot | None`, `fill_slots` |
| `src/tvhub/taste.py` (new) | `DiaryWeights`, `build_weights`, `taste_fit`, `director_boost` |
| `src/tvhub/pools.py` | candidate gathering: seeds, people (incl. favourites), keywords, New window |
| `src/tvhub/recommend.py` | pipeline orchestration, DeepSeek prompts/parsing, drop stats, persist |
| `src/tvhub/api.py` / `core.py` | pass new fields through (no route changes) |
| `frontend/src/lib/api.ts`, `frontend/src/lib/Recommended.svelte` | types, badge, score line, sort by score |
| `tests/stub_tmdb.py`, `tests/test_slots.py` (new), `tests/test_taste.py` (new), `tests/test_recommend.py`, `tests/test_db.py`, `tests/test_recommend_api.py` | tests |

---

### Task 1: Schema v2 and migration

**Files:**
- Modify: `src/tvhub/db.py` (SCHEMA, `SCHEMA_VERSION`, `init_schema`, new `migrate_v2`)
- Test: `tests/test_db.py`

**Interfaces:**
- Produces: tables/columns used by Tasks 2, 8: `recommendation_item.slot|taste_score|director_boost|llm_rank_score|vote_average|vote_count`, `recommendation_batch.stats`, table `tmdb_meta(tmdb_id INTEGER PRIMARY KEY, directors TEXT NOT NULL, cast_members TEXT NOT NULL, keywords TEXT NOT NULL, genres TEXT NOT NULL, release_date TEXT, vote_average REAL NOT NULL, vote_count INTEGER NOT NULL, fetched_at TEXT NOT NULL)`.

- [ ] **Step 1: Write failing tests**

```python
def test_fresh_schema_has_v2_columns(tmp_path):
    conn = db.connect(tmp_path / "a.db")
    cols = {r[1] for r in conn.execute("PRAGMA table_info(recommendation_item)").fetchall()}
    assert {"slot", "taste_score", "director_boost", "llm_rank_score", "vote_average", "vote_count"} <= cols
    assert "stats" in {r[1] for r in conn.execute("PRAGMA table_info(recommendation_batch)").fetchall()}
    assert conn.execute("SELECT version FROM schema_version").fetchone()[0] == 2


def test_v1_database_upgrades_in_place_and_keeps_items(tmp_path):
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path)
    raw.executescript(V1_SCHEMA_FIXTURE)  # schema as of commit 8aa2afa, version row = 1
    raw.execute("INSERT INTO film (id, title, fetched_at) VALUES (1, 'A', 'x')")
    raw.execute("INSERT INTO recommendation_batch (id, created_at, status) VALUES (1, 't', 'ok')")
    raw.execute("INSERT INTO recommendation_item (batch_id, position, film_id, title, source, score) "
                "VALUES (1, 0, 1, 'A', 'tmdb', 50)")
    raw.commit(); raw.close()
    conn = db.connect(path)
    row = conn.execute("SELECT title, slot FROM recommendation_item").fetchone()
    assert tuple(row) == ("A", None)
    assert conn.execute("SELECT version FROM schema_version").fetchone()[0] == 2
```

Build `V1_SCHEMA_FIXTURE` in the test module from `git show 8aa2afa:src/tvhub/db.py` SCHEMA text (copy the string literally into `tests/fixtures/schema_v1.sql` and read it).

- [ ] **Step 2: Run** `uv run pytest tests/test_db.py -k "v2 or upgrades" -v` → FAIL.

- [ ] **Step 3: Implement.** Add the new columns to the CREATE statements in `SCHEMA`, add `tmdb_meta`, set `SCHEMA_VERSION = 2`, and:

```python
_V2_COLUMNS = (
    ("recommendation_item", "slot", "TEXT CHECK (slot IN ('new', 'gem', 'classic'))"),
    ("recommendation_item", "taste_score", "REAL"),
    ("recommendation_item", "director_boost", "REAL"),
    ("recommendation_item", "llm_rank_score", "REAL"),
    ("recommendation_item", "vote_average", "REAL"),
    ("recommendation_item", "vote_count", "INTEGER"),
    ("recommendation_batch", "stats", "TEXT"),
)


def migrate_v2(conn: Any) -> None:
    for table, column, decl in _V2_COLUMNS:
        existing = {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        if column not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")
    conn.execute("UPDATE schema_version SET version = 2")
```

In `init_schema`, after `executescript(SCHEMA)`: if the stored version is 1, call `migrate_v2(conn)`; the existing `INSERT … WHERE NOT EXISTS` inserts `SCHEMA_VERSION` for fresh databases. Update `_migration_applied` to accept `row[0] >= 1` (v1 migration check is about the film table only).

- [ ] **Step 4: Run** `uv run pytest tests/test_db.py -v` → PASS.
- [ ] **Step 5: Commit** "Add recommendation schema v2".

---

### Task 2: TMDB metadata (keywords, votes, release date) and cache

**Files:**
- Modify: `src/tvhub/tmdb.py`, `src/tvhub/library.py`, `tests/stub_tmdb.py`
- Test: `tests/test_tmdb.py`, `tests/test_library.py` (or the existing library test module)

**Interfaces:**
- Produces:
  - `TmdbDetails` new fields: `keywords: tuple[tuple[int, str], ...] = ()`, `release_date: str | None = None`, `vote_average: float = 0.0`, `vote_count: int = 0`.
  - `TmdbMovie` new field `release_date: str | None = None` (from list endpoints).
  - `Tmdb.discover_with_keyword(keyword_id: int, *, min_votes: int, released_after: str | None = None) -> list[TmdbMovie]` (sort `popularity.desc`). `discover_with_person` also switches from `vote_average.desc` to `popularity.desc`.
  - `library.FilmMeta` dataclass: `tmdb_id, directors, cast, keywords, genres, release_date, vote_average, vote_count` (tuples of `(id, name)` for people/keywords, `tuple[str, ...]` for genres).
  - `library.get_tmdb_meta(conn, ids: Iterable[int], fresh_after: str) -> dict[int, FilmMeta]`
  - `library.put_tmdb_meta(conn, metas: Sequence[FilmMeta], now: str) -> None` (one `executemany` upsert)
  - `StubTmdb.by_keyword: dict[int, list[TmdbMovie]]` and `discover_with_keyword`.

- [ ] **Step 1: Failing tests.** `test_details_parses_keywords_and_votes` using the existing httpx MockTransport pattern in `tests/test_tmdb.py`: response with `"keywords": {"keywords": [{"id": 9, "name": "heist"}]}, "vote_average": 7.9, "vote_count": 1234, "release_date": "1995-12-15"` → fields parsed; assert the request has `append_to_response=credits,videos,keywords`. `test_tmdb_meta_round_trip`: `put_tmdb_meta` two metas, `get_tmdb_meta` with `fresh_after` before `now` returns both equal; with `fresh_after` after `now` returns `{}`.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.**

```python
# tmdb.py, in details():
raw = self._get(f"/movie/{tmdb_id}", append_to_response="credits,videos,keywords",
                include_video_language=",".join(TRAILER_LANGUAGES))
keywords = tuple((int(k["id"]), str(k["name"])) for k in (raw.get("keywords") or {}).get("keywords", []))
# …TmdbDetails(…, keywords=keywords, release_date=raw.get("release_date") or None,
#               vote_average=float(raw.get("vote_average") or 0.0), vote_count=int(raw.get("vote_count") or 0))

def discover_with_keyword(self, keyword_id: int, *, min_votes: int, released_after: str | None = None) -> list[TmdbMovie]:
    params: dict[str, Any] = {"with_keywords": keyword_id, "sort_by": "popularity.desc", "vote_count.gte": min_votes}
    if released_after is not None:
        params["primary_release_date.gte"] = released_after
    return self._movies("/discover/movie", **params)
```

`_movie()` also reads `release_date`. `library`:

```python
@dataclass(frozen=True)
class FilmMeta:
    tmdb_id: int
    directors: tuple[tuple[int, str], ...]
    cast: tuple[tuple[int, str], ...]
    keywords: tuple[tuple[int, str], ...]
    genres: tuple[str, ...]
    release_date: str | None
    vote_average: float
    vote_count: int

    @classmethod
    def from_details(cls, d: "TmdbDetails") -> "FilmMeta":
        return cls(d.tmdb_id, d.directors, d.cast, d.keywords, d.genres, d.release_date, d.vote_average, d.vote_count)


def put_tmdb_meta(conn, metas, now):
    conn.executemany(
        """INSERT INTO tmdb_meta (tmdb_id, directors, cast_members, keywords, genres, release_date,
                                  vote_average, vote_count, fetched_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(tmdb_id) DO UPDATE SET directors=excluded.directors, cast_members=excluded.cast_members,
             keywords=excluded.keywords, genres=excluded.genres, release_date=excluded.release_date,
             vote_average=excluded.vote_average, vote_count=excluded.vote_count, fetched_at=excluded.fetched_at""",
        [(m.tmdb_id, json.dumps(m.directors), json.dumps(m.cast), json.dumps(m.keywords), json.dumps(m.genres),
          m.release_date, m.vote_average, m.vote_count, now) for m in metas],
    )


def get_tmdb_meta(conn, ids, fresh_after):
    ids = list(ids)
    out: dict[int, FilmMeta] = {}
    for start in range(0, len(ids), 500):
        chunk = ids[start:start + 500]
        rows = conn.execute(
            f"SELECT * FROM tmdb_meta WHERE fetched_at > ? AND tmdb_id IN ({','.join('?' * len(chunk))})",
            (fresh_after, *chunk),
        ).fetchall()
        for r in rows:
            pairs = lambda s: tuple((int(i), str(n)) for i, n in json.loads(s))
            out[r["tmdb_id"]] = FilmMeta(r["tmdb_id"], pairs(r["directors"]), pairs(r["cast_members"]),
                                         pairs(r["keywords"]), tuple(json.loads(r["genres"])), r["release_date"],
                                         r["vote_average"], r["vote_count"])
    return out
```

- [ ] **Step 4: Run** `uv run pytest tests/test_tmdb.py tests/test_library.py -v` → PASS.
- [ ] **Step 5: Commit** "Cache TMDB keywords, votes and release dates".

---

### Task 3: Config and slot rules

**Files:**
- Modify: `src/tvhub/config.py`
- Create: `src/tvhub/slots.py`
- Test: `tests/test_slots.py`, `tests/test_config.py`

**Interfaces:**
- Consumes: `library.FilmMeta` (Task 2).
- Produces:
  - `RecommendConfig` fields (remove `llm_share`, `surprise_share`; `batch_size` becomes a property = sum of slots): `slot_new=4, slot_gem=8, slot_classic=3, fame_votes=5000, new_window_years=2, new_min_votes=50, gem_min_votes=150, favourite_directors: tuple[str, ...]`, plus existing `model`, `cooldown_days`.
  - `slots.Slot = Literal["new", "gem", "classic"]`; `slots.SLOTS: tuple[Slot, ...] = ("new", "gem", "classic")`
  - `slots.slot_sizes(cfg) -> dict[Slot, int]`
  - `slots.classify(meta: FilmMeta, today: date, cfg: RecommendConfig) -> Slot | None` (None = below floor)
  - `slots.fill(ranked: dict[Slot, list[T]], sizes: dict[Slot, int], score: Callable[[T], float], available: Callable[[T], bool]) -> list[T]` — walks each slot best-first, calling `available` lazily, then fills short slots from the best remaining candidates of any slot (also availability-checked).

- [ ] **Step 1: Failing tests** (`tests/test_slots.py`):

```python
TODAY = date(2026, 12, 20)
CFG = RecommendConfig()

def meta(release, avg, votes):
    return FilmMeta(1, (), (), (), (), release, avg, votes)

@pytest.mark.parametrize("release,avg,votes,expected", [
    ("2025-01-10", 2.1, 50, "new"),          # rating never matters
    ("2024-12-21", 7.0, 49, None),           # new below vote floor
    ("2024-12-20", 7.0, 4999, "gem"),        # exactly 2 years old → not new
    ("1999-05-01", 3.4, 150, "gem"),
    ("1999-05-01", 9.0, 149, None),          # gem below vote floor
    ("1999-05-01", 4.0, 5000, "classic"),
    (None, 8.0, 100000, "classic"),          # unknown date counts as old
])
def test_classify(release, avg, votes, expected):
    assert classify(meta(release, avg, votes), TODAY, CFG) == expected


def test_fill_takes_best_available_then_backfills_short_slot():
    ranked = {"new": ["n1"], "gem": ["g1", "g2", "g3"], "classic": []}
    scores = {"n1": 90, "g1": 80, "g2": 70, "g3": 60}
    out = fill(ranked, {"new": 2, "gem": 1, "classic": 1}, scores.get, lambda c: c != "g1")
    assert out == ["n1", "g2", "g3"]
```

Config test: `[recommend] slot_gem = 6` in a temp TOML → `cfg.recommend.slot_gem == 6` and `batch_size == 13`.

- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.**

```python
def classify(meta: FilmMeta, today: date, cfg: RecommendConfig) -> Slot | None:
    released = date.fromisoformat(meta.release_date) if meta.release_date else None
    cutoff = today.replace(year=today.year - cfg.new_window_years)
    if released is not None and released > cutoff:
        return "new" if meta.vote_count >= cfg.new_min_votes else None
    if meta.vote_count >= cfg.fame_votes:
        return "classic"
    return "gem" if meta.vote_count >= cfg.gem_min_votes else None


def fill(ranked, sizes, score, available):
    chosen: list = []
    leftovers: list = []
    for slot in SLOTS:
        taken = 0
        for cand in ranked.get(slot, []):
            if taken < sizes[slot]:
                if available(cand):
                    chosen.append(cand); taken += 1
            else:
                leftovers.append(cand)
    total = sum(sizes.values())
    for cand in sorted(leftovers, key=score, reverse=True):
        if len(chosen) >= total:
            break
        if available(cand):
            chosen.append(cand)
    return chosen
```

`load_config` reads each new key with the dataclass default; `favourite_directors` reads a TOML array. Delete `llm_share`/`surprise_share` and every reference (`rg -n "llm_share|surprise_share" src tests` must be empty after Task 7).

- [ ] **Step 4: Run** `uv run pytest tests/test_slots.py tests/test_config.py -v` → PASS.
- [ ] **Step 5: Commit** "Add recommendation slots and config".

---

### Task 4: Taste weights and fit

**Files:**
- Create: `src/tvhub/taste.py`
- Test: `tests/test_taste.py`

**Interfaces:**
- Consumes: `FilmMeta`.
- Produces:
  - `taste.DiaryFilm(meta: FilmMeta, rating: float | None, liked: bool)`
  - `taste.Weights` (dicts `directors`, `cast`, `keywords: dict[int, float]`, `decades: dict[int, float]`)
  - `taste.build_weights(films: Sequence[DiaryFilm]) -> Weights`
  - `taste.raw_fit(meta: FilmMeta, w: Weights) -> float`
  - `taste.normalized_fits(metas: Sequence[FilmMeta], w: Weights) -> dict[int, float]` (0–100, min–max; all-equal → 50)
  - `taste.director_boost(meta: FilmMeta, favourites: Sequence[str]) -> float` (15.0 or 0.0; name compare via `plain`)

- [ ] **Step 1: Failing tests.**

```python
def m(i, directors=(), cast=(), keywords=(), release="1990-01-01"):
    return FilmMeta(i, directors, cast, keywords, (), release, 7.0, 1000)

def test_loved_director_outranks_disliked_one():
    w = build_weights([
        DiaryFilm(m(1, directors=((10, "A"),)), 5.0, True),
        DiaryFilm(m(2, directors=((20, "B"),)), 1.5, False),
    ])
    fits = normalized_fits([m(3, directors=((10, "A"),)), m(4, directors=((20, "B"),))], w)
    assert fits[3] == 100.0 and fits[4] == 0.0

def test_unrated_liked_counts_positive_and_unknown_features_score_zero():
    w = build_weights([DiaryFilm(m(1, keywords=((5, "heist"),)), None, True)])
    assert w.keywords[5] == 1.0
    assert raw_fit(m(9, keywords=((6, "x"),), release=None), w) == 0.0

def test_director_boost_matches_case_and_accents():
    assert director_boost(m(1, directors=((1, "David Lynch"),)), ["david lynch"]) == 15.0
    assert director_boost(m(1, directors=((1, "Ridley Scott"),)), ["David Lynch"]) == 0.0

def test_equal_fits_normalize_to_50():
    assert normalized_fits([m(1), m(2)], build_weights([])) == {1: 50.0, 2: 50.0}
```

- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** per spec §5:

```python
def _w(f: DiaryFilm) -> float | None:
    if f.rating is None:
        return 1.0 if f.liked else None
    return (f.rating - 3.0) + (0.5 if f.liked else 0.0)

def build_weights(films):
    acc = {k: defaultdict(list) for k in ("directors", "cast", "keywords", "decades")}
    for f in films:
        w = _w(f)
        if w is None:
            continue
        for pid, _ in f.meta.directors: acc["directors"][pid].append(w)
        for pid, _ in f.meta.cast[:5]: acc["cast"][pid].append(w)
        for kid, _ in f.meta.keywords: acc["keywords"][kid].append(w)
        if (d := _decade(f.meta)) is not None: acc["decades"][d].append(w)
    mean = lambda d: {k: sum(v) / len(v) for k, v in d.items()}
    return Weights(**{k: mean(v) for k, v in acc.items()})

def raw_fit(meta, w):
    directors = [w.directors[p] for p, _ in meta.directors if p in w.directors]
    cast = sorted((w.cast[p] for p, _ in meta.cast if p in w.cast), reverse=True)[:3]
    kws = sorted((w.keywords[k] for k, _ in meta.keywords if k in w.keywords), reverse=True)[:5]
    dec = w.decades.get(_decade(meta), 0.0) if _decade(meta) is not None else 0.0
    avg = lambda xs: sum(xs) / len(xs) if xs else 0.0
    return 0.4 * (max(directors) if directors else 0.0) + 0.2 * avg(cast) + 0.3 * avg(kws) + 0.1 * dec
```

`_decade` = `int(release_date[:3]) * 10` or None.

- [ ] **Step 4: Run** `uv run pytest tests/test_taste.py -v` → PASS.
- [ ] **Step 5: Commit** "Add diary taste weights".

---

### Task 5: Candidate gathering

**Files:**
- Modify: `src/tvhub/pools.py`, `tests/stub_tmdb.py`
- Test: `tests/test_pools.py`

**Interfaces:**
- Consumes: `Tmdb.discover_with_keyword` (Task 2), `taste.Weights` (Task 4), `RecommendConfig` (Task 3).
- Produces: `pools.gather(tmdb, seeds, weights, cfg, today, excluded_tmdb) -> tuple[dict[int, TmdbMovie], Counter[str]] | None` — candidate movies by TMDB id (already filtered by `excluded_tmdb`, counted as `excluded`) plus drop counts; `None` when every TMDB call failed. Sources: seed recommendations; discover by top 20 seed people plus `favourite_directors` (resolved with `search_person`, cached per process); keyword discover for the top 15 keywords by weight (only weights > 0), once with `min_votes=cfg.gem_min_votes` and once with `released_after = today − new_window_years`, `min_votes=cfg.new_min_votes`. `build_pool`, `PoolCandidate`, `top_rated` usage and the 'for_you/acclaimed' blend are deleted (ranking moves to `taste.py`).

- [ ] **Step 1: Failing tests.**

```python
def test_gather_merges_sources_and_counts_exclusions():
    tmdb = StubTmdb()
    tmdb.movies[1] = TmdbDetails(1, "Seed", 1990, None, None, None, directors=((7, "Dir"),))
    tmdb.recs[1] = [TmdbMovie(2, "Rec", 1991), TmdbMovie(3, "Seen", 1992)]
    tmdb.by_person[7] = [TmdbMovie(4, "ByDir", 1995, 7.5, 9000)]
    tmdb.by_keyword[50] = [TmdbMovie(5, "ByKw", 2025, 7.0, 80, "2025-03-01")]
    w = Weights(directors={}, cast={}, keywords={50: 1.5, 51: -1.0}, decades={})
    movies, drops = gather(tmdb, [{"tmdb_id": 1}], w, RecommendConfig(favourite_directors=()), date(2026, 12, 20), {3})
    assert set(movies) == {2, 4, 5}
    assert drops["excluded"] == 1
    assert all(c["keyword_id"] != 51 for c in tmdb.keyword_calls)   # negative keywords never queried

def test_gather_returns_none_when_tmdb_down():
    tmdb = StubTmdb(); tmdb.fail = True
    assert gather(tmdb, [{"tmdb_id": 1}], Weights({}, {}, {}, {}), RecommendConfig(), date(2026, 12, 20), set()) is None
```

(`StubTmdb.discover_with_keyword` records `{"keyword_id", "min_votes", "released_after"}` in `keyword_calls` and filters by `vote_count` and `release_date`.)

- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** `gather` reusing the seed/people loop from the current `_build` (keep `SEED_LIMIT`, `TOP_PEOPLE`); wrap each TMDB call in `try/except TmdbError` with a warning, track whether any call succeeded, and return `None` if none did. Delete the old ranking code and its tests in `tests/test_pools.py`.
- [ ] **Step 4: Run** `uv run pytest tests/test_pools.py -v` → PASS.
- [ ] **Step 5: Commit** "Gather recommendation candidates from seeds, people and keywords".

---

### Task 6: DeepSeek proposal and ranking calls

**Files:**
- Modify: `src/tvhub/recommend.py`
- Test: `tests/test_recommend.py`

**Interfaces:**
- Consumes: `slots.Slot`, `FilmMeta`.
- Produces (methods on `RecommendationEngine`, pure parsers module-level):
  - `parse_proposals(data: dict) -> list[tuple[str, int | None, str]]` (title with `(year)` stripped via existing `_split_year`, year, reason); raises `DeepSeekError` on a missing list.
  - `parse_ranking(data: dict, shortlist: dict[Slot, list[int]]) -> dict[Slot, list[tuple[int, str]]]` — keeps only IDs present in that slot's shortlist, first occurrence wins, missing slot → `[]`.
  - `rank_score(rank: int, n: int) -> float` = `100·(1 − (rank−1)/(n−1))`, 100 when `n == 1`.
  - `RecommendationEngine._propose(profile) -> list[tuple[str, int | None, str]]` — prompt asks for ~20 Gem/Classic feature films; **no exclusion list** in the prompt.
  - `RecommendationEngine._rank(profile, shortlist: dict[Slot, list[Candidate]]) -> dict[Slot, list[tuple[int, str]]]` — each line `"{tmdb_id}. {title} ({year}) — {director} — {top 3 keywords}"`; reply schema `{"ranking":{"new":[{"id":int,"reason":str}],"gem":[...],"classic":[...]}}`.

- [ ] **Step 1: Failing tests.**

```python
def test_parse_ranking_ignores_unknown_and_cross_slot_ids():
    data = {"ranking": {"gem": [{"id": 5, "reason": "a"}, {"id": 99, "reason": "b"}, {"id": 5, "reason": "c"}],
                        "classic": [{"id": 6, "reason": "d"}]}}
    out = parse_ranking(data, {"new": [], "gem": [5], "classic": [7]})
    assert out == {"new": [], "gem": [(5, "a")], "classic": []}

def test_parse_proposals_strips_year_suffix():
    assert parse_proposals({"proposals": [{"title": "Thief (1981)", "reason": "r"}]}) == [("Thief", 1981, "r")]

def test_rank_score_bounds():
    assert (rank_score(1, 4), rank_score(4, 4), rank_score(1, 1)) == (100.0, 0.0, 100.0)

def test_prompts_carry_no_exclusion_list(tmp_path):
    llm = FakeLLM([{"proposals": []}, {"ranking": {}}])
    engine, _, _ = make_engine(tmp_path, llm)
    seed_film(tmp_path)
    engine.refresh()
    assert all("Do not" not in user for _, user in llm.calls)
```

(`FakeLLM` already records calls; extend it to store `(system, user)` in `calls` if it does not.)

- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** the parsers and both prompt builders; delete `_blend`, `_exclusion_hint`, `_streaming_candidates`, `score_item`, `select_final`, `ScoredPick` and their tests.
- [ ] **Step 4: Run** `uv run pytest tests/test_recommend.py -k "parse or rank_score or exclusion_list" -v` → PASS.
- [ ] **Step 5: Commit** "Rank recommendation shortlists by ID".

---

### Task 7: Pipeline assembly, degraded mode, drop stats

**Files:**
- Modify: `src/tvhub/recommend.py`
- Test: `tests/test_recommend.py`

**Interfaces:**
- Consumes: Tasks 2–6.
- Produces:
  - `Candidate` dataclass: `tmdb_id, title, year, meta: FilmMeta, slot: Slot, source: Source, taste: float, boost: float, llm_rank: float | None, reason: str`, property `code_score = min(100, taste + boost)`, property `score = round(code_score if llm_rank is None else 0.5*code_score + 0.5*llm_rank, 1)`.
  - `RecommendationEngine._run(batch_id) -> tuple[list[Pick], dict]` returning final picks (with `ResolvedFilm` from JustWatch) and stats `{"drops": {reason: n}, "slots": {slot: n}, "degraded": bool}`.
  - `self._note` set to `"AI ranking unavailable: ranked by taste only."` in degraded mode.

Pipeline (spec §7): exclusions → diary metas (fill missing/stale via `tmdb.details` in a `ThreadPoolExecutor(8)`, one `put_tmdb_meta`) → `build_weights` → `gather` → candidate metas (same fill) → `classify` (drop `below_floor`) → proposals (resolve via `tmdb.search` + `titles_match` + year ±1; unresolved → `unresolved`; excluded → `excluded`; already a candidate → mark `source="both"`, else `source="llm"`; then metas/classify) → `normalized_fits` + `director_boost` → shortlist top `3×size` per slot by `code_score` → `_rank` (on `DeepSeekError`: degraded) → `slots.fill` with `available` = JustWatch `resolve_pick` + subscribed check (count `unresolved` / `unavailable`) → poster from `tmdb_meta`-adjacent `details` already fetched.

- [ ] **Step 1: Failing tests** (use `make_engine`, `StubTmdb`, `FakeJustWatch`):

```python
def test_refresh_fills_slots_and_saves_score_parts(tmp_path): ...
    # arrange 2 new, 3 gem, 2 classic candidates all available, RecommendConfig(slot_new=1, slot_gem=2, slot_classic=1)
    # assert result items slots == {"new": 1, "gem": 2, "classic": 1}, each has taste_score, llm_rank_score, vote_count
    # and items are sorted by score descending

def test_deepseek_down_still_builds_batch_with_note(tmp_path): ...
    # FakeLLM raising DeepSeekError on both calls → status ok, note == "AI ranking unavailable: ranked by taste only.",
    # every item llm_rank_score is None

def test_zero_picks_fails_with_drop_counts(tmp_path): ...
    # all candidates unavailable → status failed, error contains "unavailable=" with the count

def test_unavailable_pick_is_replaced_from_slot_shortlist(tmp_path): ...
    # best gem unavailable → next gem chosen, stats drops unavailable == 1
```

Write each test fully with concrete stub data (titles, ids, votes, release dates per the slot rules in Task 3).

- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** `_run` as above; `run_refresh` passes `stats` to `finish_recommendation_batch`; the failure message is `"no recommendations could be resolved (" + ", ".join(f"{k}={v}" for k, v in sorted(drops.items())) + ")"`; log the stats once at INFO.
- [ ] **Step 4: Run** `uv run pytest tests/test_recommend.py -v` → PASS; `rg -n "llm_share|surprise_share|_streaming_candidates|select_final" src tests` → empty.
- [ ] **Step 5: Commit** "Build recommendation batches from slots and taste scoring".

---

### Task 8: Short final write and read-only polling

**Files:**
- Modify: `src/tvhub/recommend.py` (`_persist`, `latest`), `src/tvhub/library.py` (`add_recommendation_items`, `upsert_recommendation_exclusions`, `finish_recommendation_batch(stats=)`, `fail_stale_recommendation_batches`)
- Test: `tests/test_recommend.py`

**Interfaces:**
- Produces: `library.add_recommendation_items(conn, batch_id, rows: Sequence[ItemRow])` and `library.upsert_recommendation_exclusions(conn, film_ids, kind, now, expires_at)` — each a single `executemany`. `ItemRow` is a `NamedTuple` of every `recommendation_item` column except `id`, `feedback`, `feedback_at`.

- [ ] **Step 1: Failing tests.**

```python
def test_failed_refresh_writes_no_shown_exclusions(tmp_path):
    # JustWatch raises on the 2nd availability check after 1 pick chosen → batch failed
    # assert SELECT count(*) FROM recommendation_exclusion WHERE kind='shown' == 0

def test_latest_does_not_write_without_running_batch(tmp_path, monkeypatch):
    engine, _, _ = make_engine(tmp_path, FakeLLM([]))
    called = []
    monkeypatch.setattr(library, "fail_stale_recommendation_batches", lambda *a: called.append(a) or 0)
    engine.latest()
    assert called == []
```

- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.** `_persist(batch_id, picks, stats)`: upsert films (still per film, needed for ids — keep `find_or_create_film` but commit nothing until the end), then one `add_recommendation_items`, one `upsert_recommendation_exclusions`, `finish_recommendation_batch(conn, batch_id, "ok", note, stats=json.dumps(stats))`, all inside one `with self._db()` block, and remove the per-pick `conn.commit()` added in 3d3e39f. In `latest()`, call `_fail_interrupted` only when `latest_recommendation_batch(conn, "running")` is not None.
- [ ] **Step 4: Run** `uv run pytest tests/test_recommend.py tests/test_db.py -v` → PASS.
- [ ] **Step 5: Commit** "Persist recommendation batches in one short transaction".

---

### Task 9: API fields, badges and score line

**Files:**
- Modify: `src/tvhub/recommend.py` (`latest` item dicts include new columns; batch includes parsed `stats`), `frontend/src/lib/api.ts`, `frontend/src/lib/Recommended.svelte`
- Test: `tests/test_recommend_api.py`

**Interfaces:**
- Produces (TypeScript):

```ts
export type RecommendationSlot = 'new' | 'gem' | 'classic';
export type RecommendationItem = { /* existing fields */ slot: RecommendationSlot | null;
  taste_score: number | null; director_boost: number | null; llm_rank_score: number | null;
  vote_average: number | null; vote_count: number | null };
```

- [ ] **Step 1: Failing API test:** GET `/api/recommendations` after a stubbed refresh returns items with `slot`, `taste_score`, `llm_rank_score`, `vote_average` keys and `batch.stats.drops` as an object.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.** Svelte card:

```ts
const SLOT_LABEL: Record<RecommendationSlot, string> = { new: 'New', gem: 'Gem', classic: 'Classic' };
function scoreLine(i: RecommendationItem): string {
  const parts = [`${Math.round(i.score)}`];
  if (i.taste_score !== null) parts.push(`taste ${Math.round(i.taste_score)}`);
  if (i.director_boost) parts.push('+fav');
  if (i.llm_rank_score !== null) parts.push(`AI ${Math.round(i.llm_rank_score)}`);
  if (i.vote_average !== null) parts.push(`★${i.vote_average.toFixed(1)}`);
  return parts.join(' · ');
}
// meta={[...(item.slot ? [SLOT_LABEL[item.slot]] : []), scoreLine(item)]}
// items sorted: [...items].sort((a, b) => b.score - a.score)
```

- [ ] **Step 4: Run** `uv run pytest tests/test_recommend_api.py -v` → PASS; `cd frontend && npm run check && npm run build` → no errors.
- [ ] **Step 5: Commit** "Show recommendation slots and score parts".

---

### Task 10: Acceptance on the real database

- [ ] Push; wait for `deploy-backend` and the Android release workflows to succeed (`gh run watch`).
- [ ] On the phone (adb), tap Refresh; screenshot: badges present, mix ≈ 4/8/3, score lines shown.
- [ ] `gcloud logging read` the refresh's stats line; record per-slot fill and drop counts in a #94 comment draft (show the user before posting).
- [ ] Degraded check locally: run the engine with `DEEPSEEK_API_KEY` unset in the process env against a **copy** of the local database (`data/tvhub.db` → temp path, Turso off) and confirm an `ok` batch with the degraded note.
- [ ] Ask the user to judge "few picks feel obvious" (#94 Done-when).

## Self-review notes

- Spec coverage: slots §3 → T3; sources §4 → T5/T6; scoring §5 → T4/T7; cache §6 → T2; pipeline §7 → T7; schema §8 → T1; API/UI §9 → T9; lessons L1–L8 → T6 (L1, L2), T7 (L3, L4), T5/T7 (L5), T8 (L6, L7, L8); acceptance → T10.
- Out of slice 1 (slices 2–4): taste summary, reason chips/penalties, abandoned penalty, "want it" signal, Fantasia.
