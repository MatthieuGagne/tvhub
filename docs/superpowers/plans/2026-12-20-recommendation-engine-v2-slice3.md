# Recommendation engine v2, slice 3: Feedback that teaches — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let "Not interested" carry an optional reason that later batches learn from, make abandoned films a strong negative, and make "Want it" films positive taste input and candidates.

**Architecture:** Two nullable columns on `recommendation_item` (schema v5) store the answer reason and the per-item genre penalty. `taste.py` gains the pure scoring rules (abandoned weight, fading genre penalty). `RecommendationEngine` wires them into the refresh (penalty subtracted from the code score before the availability shortlist) and gains `set_reason`. A new API route feeds the Recommended tab's "Why?" strip.

**Tech Stack:** Python 3.13, FastAPI, sqlite3 / libsql (Turso), pytest (`uv run pytest`); Svelte 5 + TypeScript, vitest (`npm test`), svelte-check (`npm run check`) in `frontend/`.

**Spec:** `docs/superpowers/specs/2026-12-20-recommendation-engine-v2-design.md` §11.

## Global Constraints

- Reasons: `known` (Already know it), `genre` (Not my genre), `mood` (Not in the mood), `weak` (Looks weak). `mood` is never stored: it turns the item into Maybe later (`not_seen`, 30-day cooldown).
- Genre penalty: each "Not my genre" answer spreads 1 point evenly over that film's TMDB genres; a point fades linearly from full on day 0 to 0 on day 60; answers stack; a candidate loses `min(40, 20 × Σ current penalty of its genres)` points from its code score.
- Abandoned diary films (tag `abandoned`) weigh **−3** in taste weights, whatever their rating.
- Want-it films (`seen_session_answer.status = 'want'`) weigh **+1** and are no longer excluded; when picked, the reason starts with `On your Want list · `.
- Schema version **5**. The answer reason column is `feedback_reason` (`reason` already holds DeepSeek's text).
- Writes to Turso stay short: no new per-item round trips in `_persist`.
- Work in a worktree: `git worktree add .worktrees/feat-94-slice3 -b feat/94-slice3 origin/master` (the main checkout is used by another session).
- Commits: `git add <files>` + `git commit` inside the worktree.

## File Structure

| File | Change |
|---|---|
| `src/tvhub/db.py` | `SCHEMA` gains two columns; `migrate_v5`; `SCHEMA_VERSION = 5` |
| `src/tvhub/library.py` | `ItemRow.genre_penalty`; `set_recommendation_feedback` clears the reason; `set_feedback_reason`; `genre_feedback`; `want_films`; `watched_films` returns `abandoned`; `excluded_keys` stops excluding Want-it |
| `src/tvhub/taste.py` | `DiaryFilm.abandoned`; `_w` −3; `genre_penalties`; `genre_penalty` |
| `src/tvhub/recommend.py` | diary/want weights; want candidates and label; genre penalty in `Candidate`; `set_reason` |
| `src/tvhub/core.py`, `src/tvhub/api.py` | `Hub.recommendation_reason`; `POST /api/recommendations/{id}/reason` |
| `frontend/src/lib/api.ts`, `filmCard.ts`, `Recommended.svelte` | types, call, score line, "Why?" strip |
| Tests | `tests/test_db.py`, `tests/test_migration.py`, `tests/test_library.py`, `tests/test_taste.py`, `tests/test_recommend.py`, `tests/test_recommend_api.py`, `frontend/src/lib/filmCard.test.ts` |

---

### Task 1: Schema v5 and library queries

**Files:**
- Modify: `src/tvhub/db.py` (`SCHEMA` `recommendation_item` table, `SCHEMA_VERSION`, new `migrate_v5`, `init_schema`)
- Modify: `src/tvhub/library.py` (`watched_films`, `excluded_keys`, `ItemRow`, `_INSERT_RECOMMENDATION_ITEM`, `add_recommendation_items`, `set_recommendation_feedback`; new `set_feedback_reason`, `genre_feedback`, `want_films`)
- Modify: `src/tvhub/recommend.py` (`_persist`: pass `genre_penalty=None` until Task 3)
- Test: `tests/test_db.py`, `tests/test_migration.py`, `tests/test_library.py`

**Interfaces:**
- Produces:
  - `library.ItemRow` gains a last field `genre_penalty: float | None`.
  - `library.set_feedback_reason(conn, item_id: int, reason: str) -> None`
  - `library.genre_feedback(conn, since: str) -> list[sqlite3.Row]` with columns `tmdb_id`, `feedback_at` (items with feedback `dismissed`, reason `genre`, `feedback_at > since`, film has a TMDB id).
  - `library.want_films(conn) -> list[sqlite3.Row]` with columns `tmdb_id`, `title`, `year` (Want-it answers whose film has a TMDB id).
  - `library.watched_films` rows gain `abandoned` (1 if any non-deleted entry is tagged `abandoned`, else 0).

- [ ] **Step 1: Write the failing tests**

In `tests/test_migration.py`, replace every `fetchone()[0] == 3` that reads `schema_version` (lines 41, 66, 127) with `== db.SCHEMA_VERSION` (these already fail on master since v4). In `tests/test_db.py`, change the final assert of `test_v3_database_gains_toutv_art_and_drops_the_artless_cache` to `== db.SCHEMA_VERSION`, and add:

```python
def test_v4_database_gains_feedback_reason_and_genre_penalty(tmp_path: Path) -> None:
    path = tmp_path / "v4.db"
    conn = db.connect(path)
    with conn:
        conn.execute("ALTER TABLE recommendation_item DROP COLUMN feedback_reason")
        conn.execute("ALTER TABLE recommendation_item DROP COLUMN genre_penalty")
        conn.execute("UPDATE schema_version SET version = 4")
    conn.close()
    conn = db.connect(path)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(recommendation_item)").fetchall()}
    assert {"feedback_reason", "genre_penalty"} <= cols
    assert conn.execute("SELECT version FROM schema_version").fetchone()[0] == 5
    conn.close()
```

In `tests/test_library.py` add (reuse the file's existing connection fixture/helpers; if it has none, open `db.connect(tmp_path / "l.db")`):

```python
def _item(conn, film_id: int, batch_id: int) -> int:
    library.add_recommendation_items(conn, batch_id, [library.ItemRow(
        position=1, film_id=film_id, title="T", year=2000, poster_url=None, available=None,
        source="tmdb", score=50.0, pool_score=None, llm_confidence=None, reason="r", slot="gem",
        taste_score=50.0, director_boost=0.0, llm_rank_score=None, vote_average=7.0, vote_count=500,
        genre_penalty=None,
    )])
    return conn.execute("SELECT MAX(id) FROM recommendation_item").fetchone()[0]


def test_genre_feedback_lists_recent_genre_dismissals_only(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "l.db")
    with conn:
        batch = library.create_recommendation_batch(conn, "2026-12-01T00:00:00+00:00", "m")
        a = library.find_or_create_film(conn, title="A", year=2000, tmdb_id=11)
        b = library.find_or_create_film(conn, title="B", year=2000, tmdb_id=12)
        c = library.find_or_create_film(conn, title="C", year=2000, tmdb_id=13)
        ia, ib, ic = _item(conn, a, batch), _item(conn, b, batch), _item(conn, c, batch)
        library.set_recommendation_feedback(conn, ia, "dismissed", "2026-12-10T00:00:00+00:00")
        library.set_feedback_reason(conn, ia, "genre")
        library.set_recommendation_feedback(conn, ib, "dismissed", "2026-12-10T00:00:00+00:00")
        library.set_feedback_reason(conn, ib, "weak")
        library.set_recommendation_feedback(conn, ic, "dismissed", "2026-09-01T00:00:00+00:00")
        library.set_feedback_reason(conn, ic, "genre")
    rows = library.genre_feedback(conn, "2026-10-21T00:00:00+00:00")
    assert [(r["tmdb_id"], r["feedback_at"]) for r in rows] == [(11, "2026-12-10T00:00:00+00:00")]


def test_new_feedback_clears_the_reason(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "l.db")
    with conn:
        batch = library.create_recommendation_batch(conn, "2026-12-01T00:00:00+00:00", "m")
        film = library.find_or_create_film(conn, title="A", year=2000, tmdb_id=11)
        item = _item(conn, film, batch)
        library.set_recommendation_feedback(conn, item, "dismissed", "2026-12-10T00:00:00+00:00")
        library.set_feedback_reason(conn, item, "genre")
        library.set_recommendation_feedback(conn, item, "not_seen", "2026-12-11T00:00:00+00:00")
    assert library.get_recommendation_item(conn, item)["feedback_reason"] is None


def test_want_films_are_listed_and_not_excluded(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "l.db")
    with conn:
        film = library.find_or_create_film(conn, title="Wanted", year=1999, tmdb_id=21)
        library.record_session_answer(conn, film, "want", "2026-12-01T00:00:00+00:00")
    assert [(r["tmdb_id"], r["title"]) for r in library.want_films(conn)] == [(21, "Wanted")]
    tmdb_ids, titles = library.excluded_keys(conn, "2026-12-20T00:00:00+00:00")
    assert 21 not in tmdb_ids and "wanted" not in titles


def test_watched_films_flags_abandoned(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "l.db")
    with conn:
        quit_ = library.find_or_create_film(conn, title="Quit", year=2000, tmdb_id=31)
        kept = library.find_or_create_film(conn, title="Kept", year=2000, tmdb_id=32)
        library.add_diary_entry(conn, quit_, LogRequest(watched_date=date(2026, 12, 1), rating=4.0,
                                                        tags=("abandoned",)), origin="app")
        library.add_diary_entry(conn, kept, LogRequest(watched_date=date(2026, 12, 1), rating=4.0), origin="app")
    flags = {r["tmdb_id"]: r["abandoned"] for r in library.watched_films(conn)}
    assert flags == {31: 1, 32: 0}
```

Add imports `from datetime import date` and `from tvhub.models import LogRequest` if missing.

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest -q tests/test_db.py tests/test_migration.py tests/test_library.py`
Expected: FAIL (`no such column: feedback_reason`, `genre_feedback` / `want_films` / `set_feedback_reason` not defined, `ItemRow` unexpected keyword `genre_penalty`).

- [ ] **Step 3: Implement**

`src/tvhub/db.py` — in `SCHEMA`'s `recommendation_item` table, after `vote_count INTEGER`:

```sql
    vote_count INTEGER,
    feedback_reason TEXT CHECK (feedback_reason IN ('known', 'genre', 'weak')),
    genre_penalty REAL
```

Set `SCHEMA_VERSION = 5`, add after `migrate_v4`:

```python
_V5_COLUMNS = (
    ("recommendation_item", "feedback_reason", "TEXT CHECK (feedback_reason IN ('known', 'genre', 'weak'))"),
    ("recommendation_item", "genre_penalty", "REAL"),
)


def migrate_v5(conn: Any) -> None:
    """Add the Not interested reason and the genre penalty score part (issue #94 slice 3)."""
    for table, column, decl in _V5_COLUMNS:
        existing = {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        if column not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")
    conn.execute("UPDATE schema_version SET version = 5")
```

and in `init_schema` after `migrate_v4`:

```python
    if version < 5:
        migrate_v5(conn)
```

`src/tvhub/library.py`:

`watched_films` — add a column to the SELECT (tags are comma-joined, as in `db.py`'s v2 migration):

```python
                  MAX(d.liked) AS liked,
                  MAX(CASE WHEN ',' || COALESCE(d.tags, '') || ',' LIKE '%,abandoned,%' THEN 1 ELSE 0 END)
                    AS abandoned
```

`excluded_keys` — delete the line `UNION SELECT film_id FROM seen_session_answer WHERE status = 'want'`.

`ItemRow` — add the last field `genre_penalty: float | None`; in `_INSERT_RECOMMENDATION_ITEM` append `, genre_penalty` to the column list; in `add_recommendation_items` change `["?"] * 18` to `["?"] * 19`.

Replace `set_recommendation_feedback` and add the new helpers:

```python
def set_recommendation_feedback(
    conn: sqlite3.Connection, item_id: int, status: str, now: str
) -> None:
    """Record feedback; a new answer clears any earlier Not interested reason."""
    conn.execute(
        "UPDATE recommendation_item SET feedback = ?, feedback_at = ?, feedback_reason = NULL WHERE id = ?",
        (status, now, item_id),
    )


def set_feedback_reason(conn: sqlite3.Connection, item_id: int, reason: str) -> None:
    conn.execute("UPDATE recommendation_item SET feedback_reason = ? WHERE id = ?", (reason, item_id))


def genre_feedback(conn: sqlite3.Connection, since: str) -> list[sqlite3.Row]:
    """"Not my genre" answers given after `since`: the film's TMDB id and when it was answered."""
    return conn.execute(
        """SELECT f.tmdb_id, i.feedback_at FROM recommendation_item i JOIN film f ON f.id = i.film_id
           WHERE i.feedback = 'dismissed' AND i.feedback_reason = 'genre'
             AND i.feedback_at > ? AND f.tmdb_id IS NOT NULL
           ORDER BY i.feedback_at""",
        (since,),
    ).fetchall()


def want_films(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Films answered "Not seen, want it" in a seen session."""
    return conn.execute(
        """SELECT f.tmdb_id, f.title, f.year FROM seen_session_answer a JOIN film f ON f.id = a.film_id
           WHERE a.status = 'want' AND f.tmdb_id IS NOT NULL ORDER BY a.answered_at"""
    ).fetchall()
```

`src/tvhub/recommend.py` `_persist` — add `genre_penalty=None,` after `vote_count=...` in the `library.ItemRow(...)` call (Task 3 replaces it).

Any other `library.ItemRow(` construction (`grep -rn "ItemRow(" src tests`) gets `genre_penalty=None`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest -q tests/test_db.py tests/test_migration.py tests/test_library.py tests/test_recommend.py`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/tvhub/db.py src/tvhub/library.py src/tvhub/recommend.py tests/test_db.py tests/test_migration.py tests/test_library.py
git commit -m "Schema v5: Not interested reason and genre penalty columns (#94)"
```

---

### Task 2: Taste rules (abandoned weight, fading genre penalty)

**Files:**
- Modify: `src/tvhub/taste.py`
- Test: `tests/test_taste.py`

**Interfaces:**
- Produces:
  - `DiaryFilm(meta, rating, liked, title="", abandoned=False)`
  - `taste.genre_penalties(answers: Iterable[tuple[Sequence[str], float]]) -> dict[str, float]` — each answer is `(genres, age_days)`.
  - `taste.genre_penalty(genres: Sequence[str], penalties: dict[str, float]) -> float` — points, rounded to 1 decimal, capped at 40.
  - Constants `GENRE_FADE_DAYS = 60`, `GENRE_POINTS = 20.0`, `GENRE_PENALTY_CAP = 40.0`, `ABANDONED_WEIGHT = -3.0`.

- [ ] **Step 1: Write the failing tests** (append to `tests/test_taste.py`; extend the import line with `genre_penalties, genre_penalty`)

```python
def test_abandoned_film_weighs_minus_three_even_when_rated():
    w = build_weights([DiaryFilm(m(1, keywords=((1, "a"),)), 4.5, True, "Quit", abandoned=True)])
    assert w.keywords[1] == -3.0


def test_genre_penalty_fades_linearly_over_60_days():
    assert genre_penalties([(("Romance",), 0)]) == {"Romance": 1.0}
    assert genre_penalties([(("Romance",), 30)]) == {"Romance": 0.5}
    assert genre_penalties([(("Romance",), 60)]) == {}


def test_genre_penalty_splits_across_genres_and_stacks():
    p = genre_penalties([(("Comedy", "Romance"), 0), (("Romance",), 0)])
    assert p == {"Comedy": 0.5, "Romance": 1.5}
    assert genre_penalty(("Horror", "Comedy"), p) == 10.0
    assert genre_penalty(("Romance",), p) == 30.0


def test_genre_penalty_is_capped_at_40():
    p = genre_penalties([(("Romance",), 0)] * 5)
    assert genre_penalty(("Romance",), p) == 40.0


def test_answer_without_genres_is_ignored():
    assert genre_penalties([((), 0)]) == {}
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest -q tests/test_taste.py`
Expected: FAIL (`unexpected keyword argument 'abandoned'`, `cannot import name 'genre_penalties'`).

- [ ] **Step 3: Implement** in `src/tvhub/taste.py`

`DiaryFilm` gains `abandoned: bool = False` after `title`. Replace `_w`:

```python
ABANDONED_WEIGHT = -3.0


def _w(f: DiaryFilm) -> float | None:
    if f.abandoned:
        return ABANDONED_WEIGHT
    if f.rating is None:
        return 1.0 if f.liked else None
    return (f.rating - 3.0) + (0.5 if f.liked else 0.0)
```

Append (change `from collections.abc import Sequence` to `from collections.abc import Iterable, Sequence`):

```python
GENRE_FADE_DAYS = 60
GENRE_POINTS = 20.0
GENRE_PENALTY_CAP = 40.0


def genre_penalties(answers: Iterable[tuple[Sequence[str], float]]) -> dict[str, float]:
    """Current "Not my genre" weight per genre from (genres, age in days) answers.

    Each answer spreads one point over its genres; the point fades linearly to 0 at GENRE_FADE_DAYS.
    """
    out: dict[str, float] = defaultdict(float)
    for genres, age_days in answers:
        if not genres or age_days >= GENRE_FADE_DAYS:
            continue
        share = (1.0 - max(0.0, age_days) / GENRE_FADE_DAYS) / len(genres)
        for genre in genres:
            out[genre] += share
    return dict(out)


def genre_penalty(genres: Sequence[str], penalties: dict[str, float]) -> float:
    """Points a candidate loses for its genres."""
    raw = GENRE_POINTS * sum(penalties.get(g, 0.0) for g in genres)
    return round(min(GENRE_PENALTY_CAP, raw), 1)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest -q tests/test_taste.py`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/tvhub/taste.py tests/test_taste.py
git commit -m "Taste: abandoned films weigh -3, fading genre penalty (#94)"
```

---

### Task 3: Engine wiring (abandoned, Want-it, genre penalty)

**Files:**
- Modify: `src/tvhub/recommend.py` (`Candidate`, `_love_reason`, `_run`, `_diary_films`, new `_genre_penalties`, `_persist`)
- Test: `tests/test_recommend.py`

**Interfaces:**
- Consumes: Task 1 `library.genre_feedback`, `library.want_films`, `watched_films[...]["abandoned"]`, `ItemRow.genre_penalty`, `set_feedback_reason`; Task 2 `DiaryFilm.abandoned`, `genre_penalties`, `genre_penalty`, `GENRE_FADE_DAYS`.
- Produces: `Candidate.penalty: float = 0.0`, `Candidate.want: bool = False`; `code_score = min(100, taste + boost) - penalty`; items carry `genre_penalty` (the candidate's penalty, `0.0` when none).

- [ ] **Step 1: Write the failing tests** (append to `tests/test_recommend.py`; helpers `StubTmdb`, `make_details`, `add_movie`, `jw_hits`, `FakeJustWatch`, `FakeLLM`, `make_engine`, `seed_film`, `TUBI` already exist there)

```python
def _two_gems(tmdb: StubTmdb):
    tmdb.movies[1] = make_details(1, "Seed", 1990, votes=1000)
    recs = [
        add_movie(tmdb, 301, "Romcom", 1999, votes=500, release_date="1999-01-01"),
        add_movie(tmdb, 302, "Thriller", 1998, votes=500, release_date="1998-01-01"),
    ]
    tmdb.movies[301] = replace(tmdb.movies[301], genres=("Romance",))
    tmdb.movies[302] = replace(tmdb.movies[302], genres=("Thriller",))
    tmdb.recs[1] = recs
    return recs


def test_not_my_genre_penalises_that_genre_in_later_batches(tmp_path: Path):
    tmdb = StubTmdb()
    recs = _two_gems(tmdb)
    tmdb.movies[401] = make_details(401, "Old Romance", 1995, votes=500)
    tmdb.movies[401] = replace(tmdb.movies[401], genres=("Romance",))
    jw = FakeJustWatch(jw_hits(*[(m.tmdb_id, m.title, m.year, (TUBI,)) for m in recs]))
    llm = FakeLLM([{"proposals": []}, DeepSeekError("down")])
    cfg = RecommendConfig(slot_new=0, slot_gem=2, slot_classic=0, favourite_directors=(), cooldown_days=30)
    engine, _, _ = make_engine(tmp_path, llm, tmdb=tmdb, justwatch=jw, config=cfg)
    seed_film(tmp_path)
    conn = db.connect(tmp_path / "r.db")
    with conn:
        batch = library.create_recommendation_batch(conn, "2026-12-10T00:00:00+00:00", "m")
        film = library.find_or_create_film(conn, title="Old Romance", year=1995, tmdb_id=401)
        library.add_recommendation_items(conn, batch, [library.ItemRow(
            1, film, "Old Romance", 1995, None, None, "tmdb", 50.0, None, None, "", "gem",
            50.0, 0.0, None, 7.0, 500, None)])
        item = conn.execute("SELECT MAX(id) FROM recommendation_item").fetchone()[0]
        library.set_recommendation_feedback(conn, item, "dismissed", "2026-12-20T12:00:00+00:00")
        library.set_feedback_reason(conn, item, "genre")
    conn.close()
    items = {i["title"]: i for i in engine.refresh()["items"]}
    assert items["Romcom"]["genre_penalty"] == 20.0
    assert items["Thriller"]["genre_penalty"] == 0.0
    assert items["Romcom"]["score"] < items["Thriller"]["score"]


def test_abandoned_film_counts_against_its_features(tmp_path: Path):
    engine, _, _ = make_engine(tmp_path, FakeLLM([]))  # setup_tmdb() has details for TMDB id 1
    conn = db.connect(tmp_path / "r.db")
    with conn:
        film = library.find_or_create_film(conn, title="Seed", year=1990, tmdb_id=1)
        library.add_diary_entry(conn, film, LogRequest(watched_date=date(2026, 12, 2), rating=5.0,
                                                       tags=("abandoned",)), origin="app")
    conn.close()
    [quit_] = engine._diary_films()
    assert quit_.abandoned is True
    assert build_weights([quit_]).keywords  # every keyword of the film now weighs -3
    assert set(build_weights([quit_]).keywords.values()) == {-3.0}


def test_want_it_film_is_a_labelled_candidate_and_taste_input(tmp_path: Path):
    tmdb = StubTmdb()
    tmdb.movies[1] = make_details(1, "Seed", 1990, votes=1000)
    wanted = add_movie(tmdb, 501, "Wanted", 1985, votes=900, release_date="1985-01-01")
    tmdb.recs[1] = []
    jw = FakeJustWatch(jw_hits((501, "Wanted", 1985, (TUBI,))))
    llm = FakeLLM([{"proposals": []}, {"ranking": {"new": [], "gem": [{"id": 501, "reason": "fits"}], "classic": []}}])
    engine, _, _ = make_engine(tmp_path, llm, tmdb=tmdb, justwatch=jw)
    seed_film(tmp_path)
    conn = db.connect(tmp_path / "r.db")
    with conn:
        film = library.find_or_create_film(conn, title="Wanted", year=1985, tmdb_id=501)
        library.record_session_answer(conn, film, "want", "2026-12-01T00:00:00+00:00")
    conn.close()
    assert any(f.meta.tmdb_id == 501 and f.liked and f.rating is None for f in engine._diary_films())
    [item] = engine.refresh()["items"]
    assert item["title"] == wanted.title
    assert item["reason"] == "On your Want list · fits"
```

Add imports as needed: `from dataclasses import replace`, `from datetime import date`, `from tvhub import db, library`, `from tvhub.models import LogRequest`, `from tvhub.deepseek import DeepSeekError`, `from tvhub.taste import build_weights`. `TmdbDetails` is a frozen dataclass, so `replace(details, genres=(...))` sets a test film's genres.

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest -q tests/test_recommend.py -k "genre or abandoned or want"`
Expected: FAIL (`genre_penalty` is `None`, `DiaryFilm` has no `abandoned`, no Want candidate).

- [ ] **Step 3: Implement** in `src/tvhub/recommend.py`

Imports: `from .taste import GENRE_FADE_DAYS, DiaryFilm, build_weights, genre_penalties, genre_penalty, love_seeds, normalized_fits`.

`Candidate` — after `love: str | None = None` add:

```python
    # Points lost to recent "Not my genre" answers (spec §11.2).
    penalty: float = 0.0
    # Answered "Not seen, want it" in a seen session.
    want: bool = False
```

and change `code_score`:

```python
    @property
    def code_score(self) -> float:
        return min(100.0, self.taste + self.boost) - self.penalty
```

Replace `_love_reason` with:

```python
def _labelled(candidate: "Candidate") -> "Candidate":
    if candidate.want:
        return replace(candidate, reason=f"On your Want list · {candidate.reason}")
    if candidate.love is not None:
        return replace(candidate, reason=f"Because you loved {candidate.love} · {candidate.reason}")
    return candidate
```

and rename its one call in `_run` (`_love_reason(candidates[tmdb_id])` → `_labelled(candidates[tmdb_id])`).

`_diary_films` — abandoned flag and Want-it films:

```python
    def _diary_films(self) -> list[DiaryFilm]:
        with self._db() as conn:
            rows = library.watched_films(conn)
            wants = library.want_films(conn)
        watched_ids = {row["tmdb_id"] for row in rows}
        metas = self._fill_meta([row["tmdb_id"] for row in rows] + [w["tmdb_id"] for w in wants])
        films: list[DiaryFilm] = []
        for row in rows:
            tmdb_id = row["tmdb_id"]
            meta = metas.get(tmdb_id) if tmdb_id is not None else None
            if meta is None:
                continue
            films.append(DiaryFilm(
                meta=meta, rating=row["rating"], liked=bool(row["liked"]), title=row["title"] or "",
                abandoned=bool(row["abandoned"]),
            ))
        for want in wants:
            meta = metas.get(want["tmdb_id"])
            if meta is None or want["tmdb_id"] in watched_ids:
                continue
            films.append(DiaryFilm(meta=meta, rating=None, liked=True, title=want["title"] or ""))
        return films
```

New method next to it:

```python
    def _genre_penalties(self) -> dict[str, float]:
        now = datetime.fromisoformat(self.now())
        since = (now - timedelta(days=GENRE_FADE_DAYS)).isoformat(timespec="seconds")
        with self._db() as conn:
            rows = library.genre_feedback(conn, since)
        metas = self._fill_meta([row["tmdb_id"] for row in rows])
        answers = [
            (metas[row["tmdb_id"]].genres, (now - datetime.fromisoformat(row["feedback_at"])).total_seconds() / 86400)
            for row in rows
            if row["tmdb_id"] in metas
        ]
        return genre_penalties(answers)
```

In `_run`:
- After `seeds_by_love = ...` add `penalties = self._genre_penalties()` and
  ```python
          with self._db() as conn:
              wants = {row["tmdb_id"]: row for row in library.want_films(conn)}
  ```
- After the loop that builds `gathered_movies` (the title-exclusion filter), add the Want-it films as candidates:
  ```python
          for tmdb_id, row in wants.items():
              if tmdb_id not in excluded_tmdb:
                  gathered_movies.setdefault(tmdb_id, TmdbMovie(tmdb_id, row["title"], row["year"]))
  ```
- In the `if candidates:` block, replace the `replace(...)` call with:
  ```python
                  tmdb_id: replace(
                      candidate,
                      taste=fits.get(tmdb_id, 0.0),
                      love=loved(candidate),
                      penalty=genre_penalty(candidate.meta.genres, penalties),
                      want=tmdb_id in wants,
                  )
  ```

`_persist` — set `genre_penalty=candidate.penalty,` in the `ItemRow(...)` call (replacing Task 1's `None`).

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest -q tests/test_recommend.py tests/test_taste.py tests/test_pools.py tests/test_library.py`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/tvhub/recommend.py tests/test_recommend.py
git commit -m "Engine: genre penalty, abandoned and Want-it signals in refresh (#94)"
```

---

### Task 4: Reason endpoint

**Files:**
- Modify: `src/tvhub/recommend.py` (new `RecommendationEngine.set_reason`)
- Modify: `src/tvhub/core.py` (new `Hub.recommendation_reason`, next to `recommendation_feedback`)
- Modify: `src/tvhub/api.py` (new `ReasonBody`, new route after `/feedback`)
- Test: `tests/test_recommend_api.py`

**Interfaces:**
- Consumes: Task 1 `library.set_feedback_reason`, `set_recommendation_feedback`, `upsert_recommendation_exclusion`.
- Produces: `POST /api/recommendations/{item_id}/reason`, body `{"reason": "known" | "genre" | "mood" | "weak"}`, response `{"item": <recommendation_item row>}`; 404 unknown item, 409 `conflict` when the item's feedback is not `dismissed`, 422 bad reason.

- [ ] **Step 1: Write the failing tests** (append to `tests/test_recommend_api.py`)

```python
def _dismissed_item(client: TestClient) -> int:
    client.post("/api/recommendations/refresh")
    item_id = client.get("/api/recommendations").json()["items"][0]["id"]
    client.post(f"/api/recommendations/{item_id}/feedback", json={"status": "dismissed"})
    return item_id


def test_reason_is_stored_and_can_be_replaced(tmp_path: Path) -> None:
    client = make_client(tmp_path, FakeLLM(RESPONSES), [])
    item_id = _dismissed_item(client)
    r = client.post(f"/api/recommendations/{item_id}/reason", json={"reason": "genre"})
    assert r.status_code == 200
    assert (r.json()["item"]["feedback"], r.json()["item"]["feedback_reason"]) == ("dismissed", "genre")
    r = client.post(f"/api/recommendations/{item_id}/reason", json={"reason": "weak"})
    assert r.json()["item"]["feedback_reason"] == "weak"


def test_not_in_the_mood_moves_the_film_to_maybe_later(tmp_path: Path) -> None:
    client = make_client(tmp_path, FakeLLM(RESPONSES), [])
    item_id = _dismissed_item(client)
    r = client.post(f"/api/recommendations/{item_id}/reason", json={"reason": "mood"})
    assert (r.json()["item"]["feedback"], r.json()["item"]["feedback_reason"]) == ("not_seen", None)
    body = client.get("/api/recommendations").json()
    assert [i["id"] for i in body["maybe_later"]] == [item_id]


def test_reason_errors(tmp_path: Path) -> None:
    client = make_client(tmp_path, FakeLLM(RESPONSES), [])
    r = client.post("/api/recommendations/999/reason", json={"reason": "known"})
    assert (r.status_code, r.json()["error"]) == (404, "not_found")
    client.post("/api/recommendations/refresh")
    item_id = client.get("/api/recommendations").json()["items"][0]["id"]
    r = client.post(f"/api/recommendations/{item_id}/reason", json={"reason": "known"})
    assert r.status_code == 409
    r = client.post(f"/api/recommendations/{item_id}/reason", json={"reason": "bogus"})
    assert r.status_code == 422
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest -q tests/test_recommend_api.py -k reason`
Expected: FAIL with 404/405 on the new route.

- [ ] **Step 3: Implement**

`src/tvhub/recommend.py` — after `feedback()`:

```python
    def set_reason(self, item_id: int, reason: Literal["known", "genre", "mood", "weak"]) -> dict:
        """Why a film was marked Not interested; "mood" turns it into Maybe later instead."""
        now = self.now()
        with self._db() as conn:
            item = library.get_recommendation_item(conn, item_id)
            if item is None:
                raise NotFound(f"recommendation {item_id}")
            if item["feedback"] != "dismissed":
                raise Conflict("a reason only follows Not interested")
            if reason == "mood":
                library.set_recommendation_feedback(conn, item_id, "not_seen", now)
                library.upsert_recommendation_exclusion(
                    conn, item["film_id"], "not_seen", now, self._future(self.config.cooldown_days)
                )
            else:
                library.set_feedback_reason(conn, item_id, reason)
            updated = library.get_recommendation_item(conn, item_id)
        return {"item": dict(updated) if updated else None}
```

`src/tvhub/core.py` — after `recommendation_feedback`:

```python
    def recommendation_reason(self, item_id: int, reason: Literal["known", "genre", "mood", "weak"]) -> dict:
        return self.recommender.set_reason(item_id, reason)
```

`src/tvhub/api.py` — after `FeedbackBody`:

```python
class ReasonBody(BaseModel):
    reason: Literal["known", "genre", "mood", "weak"]
```

and after the `/feedback` route:

```python
    @app.post("/api/recommendations/{item_id}/reason")
    def recommendation_reason(item_id: int, body: ReasonBody) -> dict:
        return hub.recommendation_reason(item_id, body.reason)
```

Confirm `Conflict` maps to 409 in `_ERRORS` (`grep -n "Conflict" src/tvhub/api.py`); it is already used for "refresh already running".

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest -q tests/test_recommend_api.py tests/test_recommend.py`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/tvhub/recommend.py src/tvhub/core.py src/tvhub/api.py tests/test_recommend_api.py
git commit -m "API: reason after Not interested (#94)"
```

---

### Task 5: App — "Why?" strip and genre penalty in the score line

**Files:**
- Modify: `frontend/src/lib/api.ts` (`RecommendationItem`, `api.recommendationReason`)
- Modify: `frontend/src/lib/filmCard.ts` (`scoreLine`)
- Modify: `frontend/src/lib/Recommended.svelte` (strip)
- Test: `frontend/src/lib/filmCard.test.ts`

**Interfaces:**
- Consumes: Task 4 route.
- Produces: `export type NotInterestedReason = 'known' | 'genre' | 'mood' | 'weak'`; `api.recommendationReason(id: number, reason: NotInterestedReason): Promise<{ item: RecommendationItem | null }>`.

- [ ] **Step 1: Write the failing test** — in `filmCard.test.ts`'s `describe('scoreLine')`, add `genre_penalty: null` to `base` and:

```ts
  it('shows a genre penalty', () => {
    expect(scoreLine({ ...base, genre_penalty: 12.4 })).toBe('87 · taste 74 · +fav · −12 genre · AI 100 · ★7.8');
  });
```

- [ ] **Step 2: Run it to verify it fails**

Run (in `frontend/`): `npm test -- filmCard`
Expected: FAIL (no `−12 genre`).

- [ ] **Step 3: Implement**

`api.ts` — in `RecommendationItem` after `vote_count`:

```ts
  feedback_reason: 'known' | 'genre' | 'weak' | null;
  genre_penalty: number | null;
```

after `RecommendationFeedbackBody`:

```ts
export type NotInterestedReason = 'known' | 'genre' | 'mood' | 'weak';
```

and in `api`, after `recommendationFeedback`:

```ts
  recommendationReason: (id: number, reason: NotInterestedReason) =>
    call<{ item: RecommendationItem | null }>('POST', `/api/recommendations/${id}/reason`, { reason }),
```

`filmCard.ts` `scoreLine` — add `'genre_penalty'` to the `Pick<...>` keys and, after the `+fav` line:

```ts
  if (i.genre_penalty) parts.push(`−${Math.round(i.genre_penalty)} genre`);
```

`Recommended.svelte` — import `type NotInterestedReason` from `./api`; add state and helpers in `<script>`:

```ts
  const WHY_MS = 6000;
  const REASONS: [NotInterestedReason, string][] = [
    ['known', 'Already know it'],
    ['genre', 'Not my genre'],
    ['mood', 'Not in the mood'],
    ['weak', 'Looks weak'],
  ];
  let why = $state<{ item: RecommendationItem; timer: ReturnType<typeof setTimeout> } | null>(null);

  function askWhy(item: RecommendationItem) {
    if (why) clearTimeout(why.timer);
    why = { item, timer: setTimeout(() => (why = null), WHY_MS) };
  }

  async function giveReason(reason: NotInterestedReason) {
    if (!why) return;
    const item = why.item;
    clearTimeout(why.timer);
    why = null;
    error = null;
    try {
      await api.recommendationReason(item.id, reason);
      await load();
    } catch (e) {
      error = describe(e);
    }
  }
```

In `mark`, after `await load();` add `if (status === 'dismissed') askWhy(item);`.

Markup — right after the header `<div class="card">…</div>`:

```svelte
{#if why}
  <div class="card why" role="group" aria-label="Why not interested">
    <span class="muted">Why not {why.item.title}?</span>
    <div class="row">
      {#each REASONS as [value, label] (value)}
        <button type="button" onclick={() => giveReason(value)}>{label}</button>
      {/each}
    </div>
  </div>
{/if}
```

and in `<style>`: `.why .row { flex-wrap: wrap; gap: 0.5rem; }`.

- [ ] **Step 4: Run checks**

Run (in `frontend/`): `npm test -- filmCard` then `npm run check`
Expected: PASS, 0 errors.

- [ ] **Step 5: Commit**

```bash
git add frontend/src/lib/api.ts frontend/src/lib/filmCard.ts frontend/src/lib/filmCard.test.ts frontend/src/lib/Recommended.svelte
git commit -m "App: Why? strip after Not interested, genre penalty in score line (#94)"
```

---

### Task 6: Runtime acceptance

**Files:** none (verification only); fix-ups go back into the task that owns the file.

- [ ] **Step 1: Full backend and frontend checks once**

Run: `uv run pytest -q` and (in `frontend/`) `npm test` and `npm run check`
Expected: all green.

- [ ] **Step 2: Real refresh with a genre answer** (in the worktree; uses `config.toml`/`.env` from the main checkout — copy or pass `--config ../../config.toml`)

1. `uv run tvhub recommend refresh` → note a pick and its genres.
2. Mark it Not interested + Not my genre through the API of a local `uv run tvhub serve` (or the app in step 3).
3. `uv run tvhub recommend refresh` again: picks sharing that genre show `genre_penalty` > 0 (`uv run tvhub recommend show` or `GET /api/recommendations`), and the batch is still about 4/8/3.

- [ ] **Step 3: App in the emulator**

Build the debug APK and run `pwsh frontend/scripts/emulator.ps1 -Apk frontend/android/app/build/outputs/apk/debug/app-debug.apk -KeepToken`. On Recommended: tap Not interested → the strip shows for ~6 s; tap Not my genre → card stays gone; tap Not interested on another, then Not in the mood → it appears under Maybe later; ignore the strip on a third → it disappears after ~6 s. A score line with `−N genre` appears after the next refresh.

- [ ] **Step 4: Update the spec and backlog**

In the spec §11.5 the column is `feedback_reason` (already corrected). In `docs/backlog.md`, update the #94 row to "slices 1–3 done; next: 4 Fantasia". Commit with the PR.
