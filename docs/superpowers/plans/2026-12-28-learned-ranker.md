# Learned Ranker (#192) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A LightGBM model predicting P(rating ≥ 3★) replaces the hand-set taste formula and the DeepSeek rank in the card score; the weekly job retrains and gates it; cards show "fit NN%".

**Architecture:** Features (`reco/features.py`) are computed leave-one-out from a diary profile and stored crowd/content neighbours. A binary LightGBM booster (`reco/ranker.py`) is trained by the weekly job, evaluated on the harness's seeded 5 folds, and promoted only through a gate against v2 and the active model. The model text is stored in Turso per `reco_version`; the service loads the active one and scores candidates; no model means current v2 behaviour.

**Tech Stack:** Python 3.13, LightGBM, numpy, libsql/Turso, FastAPI, Svelte/TypeScript frontend.

**Spec:** `docs/superpowers/specs/2026-12-28-learned-ranker-design.md`

## Global Constraints

- Free tiers only: no paid services; DeepSeek adds no calls beyond replacing the ranking call with a reasons call.
- Raw MovieLens ratings are never stored; only derived neighbours/model.
- No model version → v2 scoring unchanged.
- Gate: ranker NDCG@10 > v2 NDCG@10 AND ranker hit rate@10 ≥ v2 hit rate@10 AND (no active model OR ranker hit rate@10 ≥ active model hit rate@10).
- Validation split is the harness's seeded 5 folds (`evaluate.folds`), never a date split.
- Dependencies: `lightgbm` in `pyproject.toml`; `libgomp1` in the `Dockerfile`.
- Tests: `uv run pytest <file>`; frontend `npm test` in `frontend/`.

---

### Task 1: Schema v20 — `ranker_model` table and `ranker_fit` card column

**Files:**
- Modify: `src/tvhub/db.py` (SCHEMA, SCHEMA_VERSION, migration registry)
- Modify: `src/tvhub/reco/artifacts.py` (model storage functions)
- Test: `tests/test_migration.py`, `tests/test_reco_artifacts.py`

**Interfaces:**
- Produces: `artifacts.put_model(conn, version, model: str, metrics: dict, now: str) -> None`; `artifacts.active_model(conn) -> sqlite3.Row | None` (columns `version, model, metrics, created_at`, only when the row's `version == active_version(conn)`); `ranker_model` table; `recommendation_item.ranker_fit REAL`.

- [ ] **Step 1: Write failing tests**

In `tests/test_reco_artifacts.py`:

```python
def test_model_round_trips_with_active_version_and_ignores_stale(tmp_path):
    conn = db.connect(tmp_path / "m.db")
    try:
        v1 = art.apply(conn, [(1, art.pack_neighbors(np.array([2]), np.array([0.5])), None)], [], "2026-12-01T00:00:00+00:00")
        assert art.active_model(conn) is None
        art.put_model(conn, v1, "model-v1", {"ndcg": 0.3}, "2026-12-01T00:00:00+00:00")
        row = art.active_model(conn)
        assert row["model"] == "model-v1" and json.loads(row["metrics"]) == {"ndcg": 0.3}
        # new neighbour version with no model yet: the old model is not active
        v2 = art.apply(conn, [(1, art.pack_neighbors(np.array([3]), np.array([0.9])), None)], [], "2026-12-08T00:00:00+00:00")
        assert v2 != v1 and art.active_model(conn) is None
    finally:
        conn.close()
```

In `tests/test_migration.py` add to the schema-version check test:

```python
def test_v20_adds_ranker_model_and_ranker_fit(tmp_path):
    conn = db.connect(tmp_path / "v20.db")
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(recommendation_item)")}
        assert "ranker_fit" in cols
        conn.execute("SELECT version, model, metrics, created_at FROM ranker_model")
    finally:
        conn.close()
```

- [ ] **Step 2: Run tests and see them fail**

Run: `uv run pytest tests/test_reco_artifacts.py::test_model_round_trips_with_active_version_and_ignores_stale tests/test_migration.py::test_v20_adds_ranker_model_and_ranker_fit -v`
Expected: FAIL (missing table/column/function).

- [ ] **Step 3: Implement**

`db.py`:
- In `SCHEMA`, after `reco_active`:
```sql
CREATE TABLE IF NOT EXISTS ranker_model (
    version    INTEGER PRIMARY KEY REFERENCES reco_version(version),
    model      TEXT NOT NULL,
    metrics    TEXT NOT NULL,
    created_at TEXT NOT NULL
);
```
- Add `ranker_fit REAL` to the `recommendation_item` CREATE TABLE (after `llm_rank_score`).
- `SCHEMA_VERSION = 20`.
- Add `_migrate_v20`:
```python
def _migrate_v20(conn: Any) -> None:
    conn.execute(
        """CREATE TABLE IF NOT EXISTS ranker_model (
               version INTEGER PRIMARY KEY REFERENCES reco_version(version),
               model TEXT NOT NULL,
               metrics TEXT NOT NULL,
               created_at TEXT NOT NULL
           )"""
    )
    _add_columns(conn, "recommendation_item", (("ranker_fit", "REAL"),))
    conn.execute("UPDATE schema_version SET version = 20")
```
- `MIGRATIONS[20] = _migrate_v20`.

`artifacts.py`:
```python
import json

def put_model(conn: sqlite3.Connection, version: int, model: str, metrics: dict, now: str) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO ranker_model (version, model, metrics, created_at) VALUES (?, ?, ?, ?)",
        (version, model, json.dumps(metrics), now),
    )
    conn.commit()


def active_model(conn: sqlite3.Connection) -> sqlite3.Row | None:
    version = active_version(conn)
    if version is None:
        return None
    return conn.execute(
        "SELECT version, model, metrics, created_at FROM ranker_model WHERE version = ?", (version,)
    ).fetchone()
```

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_reco_artifacts.py tests/test_migration.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/tvhub/db.py src/tvhub/reco/artifacts.py tests/test_reco_artifacts.py tests/test_migration.py
git commit -m "feat: ranker_model storage and ranker_fit column (#192)"
```

---

### Task 2: Training labels and taste weight change

**Files:**
- Modify: `src/tvhub/reco/labels.py`
- Modify: `src/tvhub/taste.py` (`_w` rating offset `−3.0` → `−2.5`)
- Test: `tests/test_reco_labels.py`, `tests/test_taste.py`

**Interfaces:**
- Produces in `labels.py`:
  - `Label = tuple[int, float]` (target 0/1, weight)
  - `diary_label(f: DiaryFilm) -> Label | None`
  - `feedback_label(feedback: str | None, feedback_reason: str | None) -> Label | None`
  - `load_training(conn) -> list[tuple[FilmMeta, Label]]`: diary labels plus card feedback labels (weak-fit dismissals and Seen cards; a Seen card is a positive `(1, 1.0)` because `seen_session_answer` stores no rating), diary winning for the same `tmdb_id`; cards without `tmdb_meta` are skipped.

- [ ] **Step 1: Write failing tests**

In `tests/test_reco_labels.py`:

```python
from tvhub.reco.labels import diary_label, feedback_label
from tvhub.taste import DiaryFilm, _w


def film(rating, liked=False, abandoned=False):
    return DiaryFilm(meta=None, rating=rating, liked=liked, abandoned=abandoned)  # type: ignore[arg-type]


def test_diary_label_table():
    assert diary_label(film(5.0)) == (1, 1.5)
    assert diary_label(film(4.5, liked=True)) == (1, 1.5)
    assert diary_label(film(4.0, liked=True)) == (1, 1.5)
    assert diary_label(film(3.0)) == (1, 1.0)
    assert diary_label(film(2.5)) == (0, 0.5)
    assert diary_label(film(2.0)) == (0, 1.0)
    assert diary_label(film(5.0, abandoned=True)) == (0, 1.0)
    assert diary_label(film(None, liked=True)) == (1, 1.5)
    assert diary_label(film(None)) is None


def test_feedback_label():
    assert feedback_label("dismissed", "weak") == (0, 1.0)
    assert feedback_label("seen", None) == (1, 1.0)
    assert feedback_label("dismissed", "known") is None
    assert feedback_label("dismissed", "mood") is None
    assert feedback_label("not_seen", None) is None


def test_taste_weight_offset_is_2_5():
    assert _w(DiaryFilm(meta=None, rating=3.0, liked=False)) == 0.5  # type: ignore[arg-type]
```

Update `tests/test_taste.py` expected values for the `-2.5` offset (run the file, adjust literals the diff reports; behaviour intentionally changes).

- [ ] **Step 2: Run tests and see them fail**

Run: `uv run pytest tests/test_reco_labels.py -v`
Expected: FAIL (functions missing).

- [ ] **Step 3: Implement**

`labels.py`:

```python
TARGET = 1.0  # rating >= 3★ is a hit


def diary_label(f: DiaryFilm) -> tuple[int, float] | None:
    if f.abandoned:
        return (0, 1.0)
    if f.rating is None:
        return (1, 1.5) if f.liked else None
    if f.liked or f.rating >= 4.5:
        return (1, 1.5)
    if f.rating >= 3.0:
        return (1, 1.0)
    if f.rating == 2.5:
        return (0, 0.5)
    return (0, 1.0)


def feedback_label(feedback: str | None, reason: str | None) -> tuple[int, float] | None:
    if feedback == "dismissed" and reason == "weak":
        return (0, 1.0)
    if feedback == "seen":
        return (1, 1.0)  # seen_session_answer stores no rating
    return None


def load_training(conn: sqlite3.Connection) -> list[tuple[FilmMeta, tuple[int, float]]]:
    from . import evaluate

    metas: dict[int, FilmMeta] = {}
    rows: dict[int, tuple[FilmMeta, tuple[int, float]]] = {}
    for f in evaluate.load_history(conn):
        label = diary_label(f)
        if label is not None:
            rows[f.meta.tmdb_id] = (f.meta, label)
            metas[f.meta.tmdb_id] = f.meta
    feedback = conn.execute(
        """SELECT f.tmdb_id, i.feedback, i.feedback_reason FROM recommendation_item i
           JOIN film f ON f.id = i.film_id
           WHERE i.feedback IN ('seen', 'dismissed') AND i.feedback_reason IS NOT 'mood'"""
    ).fetchall()
    missing = {r["tmdb_id"] for r in feedback if r["tmdb_id"] is not None} - set(metas)
    metas.update(library.get_tmdb_meta(conn, list(missing)))
    for r in feedback:
        tid = r["tmdb_id"]
        if tid is None or tid in rows or tid not in metas:
            continue
        label = feedback_label(r["feedback"], r["feedback_reason"])
        if label is not None:
            rows[tid] = (metas[tid], label)
    return list(rows.values())
```

`taste.py`: `_w` returns `(f.rating - 2.5) + (0.5 if f.liked else 0.0)`.

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_reco_labels.py tests/test_taste.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/tvhub/reco/labels.py src/tvhub/taste.py tests/test_reco_labels.py tests/test_taste.py
git commit -m "feat: ranker training labels and taste weight offset (#192)"
```

---

### Task 3: Features and leave-one-out profile

**Files:**
- Create: `src/tvhub/reco/features.py`
- Test: `tests/test_reco_features.py`

**Interfaces:**
- Produces:
  - `FEATURE_NAMES: tuple[str, ...]`:
    `("crowd_pos_max", "crowd_pos_mean", "crowd_neg_max", "crowd_neg_mean", "content_pos_max", "content_pos_mean", "content_neg_max", "content_neg_mean", "director_fit", "cast_fit", "keyword_fit", "genre_mean", "decade_fit", "age_years", "log_votes", "vote_average")`
  - `class Profile` built by `Profile.from_films(films: Sequence[DiaryFilm])` with `.positive: frozenset[int]`, `.negative: frozenset[int]`, `.weights: Weights`, `.genres: dict[str, float]`
  - `film_features(meta: FilmMeta, profile: Profile, neighbors: tuple[list[tuple[int, float]], list[tuple[int, float]]] | None, *, this_year: int) -> list[float]`
  - `training_rows(films: Sequence[DiaryFilm], neighbors_of: Callable[[int], tuple | None], *, this_year: int) -> list[tuple[list[float], int, float]]` (leave-one-out: each film’s features computed from the profile with that film removed; only films with a label)

- [ ] **Step 1: Write failing tests**

`tests/test_reco_features.py`:

```python
import math
from tvhub.library import FilmMeta
from tvhub.reco.features import FEATURE_NAMES, Profile, film_features, training_rows
from tvhub.taste import DiaryFilm


def meta(tmdb_id, *, kw=1, director=(9, "D"), genres=("Horror",), year="1990-01-01", votes=5000, avg=7.0):
    return FilmMeta(tmdb_id, (director,), (), ((kw, f"k{kw}"),), genres, year, avg, votes)


def test_missing_neighbors_are_nan_and_feature_order_is_fixed():
    p = Profile.from_films([])
    row = film_features(meta(1), p, None, this_year=2026)
    assert len(row) == len(FEATURE_NAMES)
    assert all(math.isnan(row[i]) for i in range(8))
    assert row[FEATURE_NAMES.index("age_years")] == 36


def test_crowd_affinity_uses_positives_and_negatives():
    p = Profile.from_films([DiaryFilm(meta(10), 5.0, False), DiaryFilm(meta(20), 1.5, False)])
    neighbors = ([(10, 0.8), (20, 0.3)], [])
    row = film_features(meta(99), p, neighbors, this_year=2026)
    idx = {n: i for i, n in enumerate(FEATURE_NAMES)}
    assert row[idx["crowd_pos_max"]] == 0.8 and row[idx["crowd_pos_mean"]] == 0.8
    assert row[idx["crowd_neg_max"]] == 0.3 and row[idx["crowd_neg_mean"]] == 0.3


def test_leave_one_out_never_uses_own_rating():
    films = [DiaryFilm(meta(1), 5.0, False), DiaryFilm(meta(2), 1.5, False)]
    neighbors = {1: ([(2, 0.9)], []), 2: ([(1, 0.9)], [])}
    rows_a = training_rows(films, neighbors.get, this_year=2026)
    flipped = [DiaryFilm(meta(1), 1.0, False), DiaryFilm(meta(2), 1.5, False)]
    rows_b = training_rows(flipped, neighbors.get, this_year=2026)
    # film 1's own label changed but its own feature row must be identical
    assert rows_a[0][0] == rows_b[0][0] or all(
        (x != x and y != y) or x == y for x, y in zip(rows_a[0][0], rows_b[0][0])
    )
    assert rows_a[0][1:] == (1, 1.5) and rows_b[0][1:] == (0, 1.0)
```

- [ ] **Step 2: Run tests and see them fail**

Run: `uv run pytest tests/test_reco_features.py -v`
Expected: FAIL (module missing).

- [ ] **Step 3: Implement `features.py`**

Structure:
- `Profile.from_films`: label each film with `labels.diary_label`; positives are `target == 1`, negatives `target == 0`; `weights = build_weights(films)` (taste weights, `−2.5` offset); `genres`: mean of `_w` (taste) per genre name from `meta.genres`.
- Affinity helper:
```python
def _affinity(neighbors, ids):
    hits = [(i, s) for i, s in neighbors if i in ids]
    if not hits:
        return float("nan"), float("nan")
    scores = [s for _, s in hits]
    return max(scores), sum(scores) / len(scores)
```
Crowd/content columns from `neighbors` tuple; missing `neighbors is None` → eight NaNs.
- People/tag features from `taste` helpers: `director_fit = max(w.directors[p] for p in meta.directors if p in w.directors, default=0.0)`; `cast_fit = mean of top 3 cast weights`; `keyword_fit = mean of top 5 keyword weights`; `genre_mean = mean(profile.genres[g] for g in meta.genres if g in profile.genres, default=0.0)`; `decade_fit = w.decades.get(decade, 0.0)`; `age_years = this_year - release_year` or NaN without a date; `log_votes = math.log1p(meta.vote_count)`; `vote_average = meta.vote_average`.
- `training_rows`: for each film with a label, profile = `Profile.from_films([f for f in films if f is not film])`, features from `neighbors_of(meta.tmdb_id)`, return `(features, target, weight)`.

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_reco_features.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/tvhub/reco/features.py tests/test_reco_features.py
git commit -m "feat: leave-one-out ranker features (#192)"
```

---

### Task 4: LightGBM training, scorer, gate, and eval CLI output

**Files:**
- Modify: `pyproject.toml` (add `"lightgbm>=4.6"`), `Dockerfile` (install `libgomp1`), `uv.lock` (via `uv lock`)
- Create: `src/tvhub/reco/ranker.py`
- Modify: `src/tvhub/cli/reco.py` (`_eval` prints v2 and ranker)
- Test: `tests/test_reco_ranker.py`, `tests/test_cli_reco.py`

**Interfaces:**
- Produces:
  - `train(rows: Sequence[tuple[list[float], int, float]]) -> lightgbm.Booster`
  - `predict(booster, rows: Sequence[Sequence[float]]) -> list[float]`
  - `ranker_scorer(films, neighbors_of, *, this_year) -> Callable[[Sequence[FilmMeta]], dict[int, float]]` (train on `films`, score candidates)
  - `gate(new: Metrics, v2: Metrics, active: Metrics | None) -> tuple[bool, str]`
  - `evaluate_ranker(conn, history, catalog) -> tuple[Metrics, Metrics]` (ranker, v2)

- [ ] **Step 1: Write failing tests**

`tests/test_reco_ranker.py`:

```python
from tvhub.reco.evaluate import Metrics
from tvhub.reco.features import FEATURE_NAMES
from tvhub.reco.ranker import gate, predict, ranker_scorer, train
from tvhub.taste import DiaryFilm
from test_reco_evaluate import film, meta


def test_train_predict_learns_a_signal():
    rows = [([1.0, 0.0] + [0.0] * (len(FEATURE_NAMES) - 2), 1, 1.0) for _ in range(20)]
    rows += [([0.0, 1.0] + [0.0] * (len(FEATURE_NAMES) - 2), 0, 1.0) for _ in range(20)]
    booster = train(rows)
    p = predict(booster, [[1.0, 0.0] + [0.0] * (len(FEATURE_NAMES) - 2), [0.0, 1.0] + [0.0] * (len(FEATURE_NAMES) - 2)])
    assert p[0] > p[1]


def test_gate_requires_ndcg_up_and_hit_rate_not_down():
    v2 = Metrics(0.487, 0.298, 0.2, 0.1, 100)
    assert gate(Metrics(0.487, 0.310, 0.2, 0.1, 100), v2, None)[0]
    assert not gate(Metrics(0.480, 0.310, 0.2, 0.1, 100), v2, None)[0]
    assert not gate(Metrics(0.500, 0.298, 0.2, 0.1, 100), v2, None)[0]
    active = Metrics(0.500, 0.320, 0.2, 0.1, 100)
    assert not gate(Metrics(0.490, 0.330, 0.2, 0.1, 100), v2, active)[0]


def test_ranker_scorer_returns_probabilities_in_0_1():
    history = [film(1, 5.0, kw=7), film(2, 1.0, kw=8), film(3, 5.0, kw=7), film(4, 1.0, kw=8)]
    scorer = ranker_scorer(history, lambda _i: None, this_year=2026)
    scores = scorer([meta(50, kw=7), meta(51, kw=8)])
    assert set(scores) == {50, 51} and all(0.0 <= v <= 1.0 for v in scores.values())
```

`tests/test_cli_reco.py`: add a test that `tvhub reco eval` output contains a line `ranker` alongside `v2 baseline` using the existing fixture setup pattern in that file (reuse its database fixture; assert on stdout substrings only).

- [ ] **Step 2: Run tests and see them fail**

Run: `uv run pytest tests/test_reco_ranker.py -v`
Expected: FAIL (module missing).

- [ ] **Step 3: Implement**

`pyproject.toml`: add `"lightgbm>=4.6"` to `dependencies`. `Dockerfile`: after the base image add
```dockerfile
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 && rm -rf /var/lib/apt/lists/*
```
Run `uv lock`.

`ranker.py`:
```python
import lightgbm as lgb
import numpy as np

from ..library import FilmMeta
from ..taste import DiaryFilm
from .evaluate import Metrics, v2_scorer
from .features import film_features, training_rows, Profile


PARAMS = {"objective": "binary", "n_estimators": 50, "max_depth": 4, "seed": 0, "verbose": -1,
          "num_leaves": 15, "min_child_samples": 5}


def train(rows):
    X = np.array([r[0] for r in rows], dtype=np.float64)
    y = np.array([r[1] for r in rows], dtype=np.int64)
    w = np.array([r[2] for r in rows], dtype=np.float64)
    return lgb.LGBMClassifier(**PARAMS).fit(X, y, sample_weight=w)


def predict(booster, rows) -> list[float]:
    return [float(p) for p in booster.predict_proba(np.array(rows, dtype=np.float64))[:, 1]]


def ranker_scorer(films, neighbors_of, *, this_year: int):
    rows = training_rows(films, neighbors_of, this_year=this_year)
    booster = train(rows)
    profile = Profile.from_films(films)

    def score(candidates):
        feats = [film_features(m, profile, neighbors_of(m.tmdb_id), this_year=this_year) for m in candidates]
        probs = predict(booster, feats)
        return {m.tmdb_id: p for m, p in zip(candidates, probs)}

    return score


def gate(new: Metrics, v2: Metrics, active: Metrics | None) -> tuple[bool, str]:
    if new.ndcg <= v2.ndcg:
        return False, f"NDCG {new.ndcg:.3f} <= v2 {v2.ndcg:.3f}"
    if new.hit_rate < v2.hit_rate:
        return False, f"hit rate {new.hit_rate:.3f} < v2 {v2.hit_rate:.3f}"
    if active is not None and new.hit_rate < active.hit_rate:
        return False, f"hit rate {new.hit_rate:.3f} < active {active.hit_rate:.3f}"
    return True, "pass"
```

`cli/reco.py::_eval`: after the v2 printout, if `art.active_version(conn)` is set, wrap neighbours from DB and run `evaluate(history, catalog, lambda tr: ranker_scorer(tr, neighbors_of, this_year=date.today().year))`, printing:
```python
print(f"ranker — {m2.positives} held-out hits")
print(f"  hit rate@{K}   {m2.hit_rate:.3f}")
print(f"  NDCG@{K}       {m2.ndcg:.3f}")
```

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_reco_ranker.py tests/test_cli_reco.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add pyproject.toml uv.lock Dockerfile src/tvhub/reco/ranker.py src/tvhub/cli/reco.py tests/test_reco_ranker.py tests/test_cli_reco.py
git commit -m "feat: LightGBM ranker, evaluation and promotion gate (#192)"
```

---

### Task 5: Weekly job trains and gates the model

**Files:**
- Modify: `src/tvhub/reco/build.py`
- Test: `tests/test_reco_build.py`

**Interfaces:**
- Produces: `build(...) -> BuildReport` with added field `model: bool` (whether a model is active for the new version); builds neighbours, then trains/evaluates/gates the ranker, writing `art.put_model(conn, version, booster.model_to_string(), metrics, now)` on pass.

- [ ] **Step 1: Write failing test**

In `tests/test_reco_build.py`, add a fixture test that inserts a small diary with ratings and neighbours, calls `build`, and asserts a model row exists for the active version and `report.model is True`; plus a test that when `train_ranker` raises, the build still returns with `report.model is False` and no `ranker_model` row.

- [ ] **Step 2: Run test and see it fail**

Run: `uv run pytest tests/test_reco_build.py -k model -v`
Expected: FAIL.

- [ ] **Step 3: Implement**

In `build.py` after `art.apply(...)`:
- Load history (`evaluate.load_history(conn)`), catalog (`artifacts.crowd_catalog` → metas), `neighbors_of = lambda i: (lambda r: (art.unpack_neighbors(r[0]), art.unpack_neighbors(r[1])) if r else None)(conn.execute("SELECT crowd, content FROM film_neighbor WHERE tmdb_id = ?", (i,)).fetchone())`.
- Compute v2 metrics and ranker metrics with `ranker_scorer` over the harness folds (use `evaluate.evaluate`), plus the active model's stored metrics (from `art.active_model(conn)` before the new version, if any — read before `art.apply` or from the previous version row).
- Run `ranker.gate`; on pass train the final model on `load_training(conn)` with `neighbors_of`, and call `art.put_model(conn, version, model_text, metrics_dict, now)`. On fail or exception, log a warning and leave no model row. Return `BuildReport(..., model=passed)`.

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_reco_build.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/tvhub/reco/build.py tests/test_reco_build.py
git commit -m "feat: weekly job trains and gates the ranker (#192)"
```

---

### Task 6: Service scoring with the model, DeepSeek reasons only

**Files:**
- Modify: `src/tvhub/recommend.py`
- Modify: `src/tvhub/library.py` (`ItemRow` and insert for `ranker_fit`)
- Test: `tests/test_recommend.py`, `tests/test_recommend_api.py`, `tests/test_library.py`

**Interfaces:**
- Consumes: `artifacts.active_model`, `ranker`/`features` APIs.
- Produces: `RecommendationService._ranker()` returning a callable scoring `Sequence[FilmMeta] -> dict[int, float]` (probabilities) or `None` when no model is active; when `None` the existing `normalized_fits` path runs unchanged.

- [ ] **Step 1: Write failing tests**

- `test_recommend.py`: with a stored model (insert via `art.put_model` with a tiny trained booster), a refill’s candidate `code_score` equals `round(100 * P)` and the saved `recommendation_item.ranker_fit` equals it; with no model, existing behaviour and `ranker_fit is None`.
- `test_recommend.py`: a DeepSeek ranking response with different ordering changes only `reason`, never `score`; a DeepSeek failure still yields ranked cards with code reasons and the degraded note.
- `test_recommend_api.py`: item JSON from `latest()` includes `ranker_fit` (rows are serialized with `dict(r)` from `SELECT *`).
- Update existing tests that assert `score == 0.5*code + 0.5*llm` or `director_boost` adds to score: their behaviour is intentionally removed; replace assertions with `score == round(code_score, 1)` and no `+fav` contribution.

- [ ] **Step 2: Run and see failures**

Run: `uv run pytest tests/test_recommend.py tests/test_recommend_api.py -v`
Expected: FAIL.

- [ ] **Step 3: Implement**

- `library.ItemRow` gains `ranker_fit: float | None`; insert column list/placeholder count 18 → 19; `_surface` sets it to `row["code_score"]` when a model is active on that run (store a flag in `_last_stats` or pass through), else `None`. SQLite schema already has the column from Task 1.
- `recommend.py`: in refill, replace `normalized_fits` with:
  ```python
  scorer = self._ranker()
  if scorer is not None:
      fits = {
          c.tmdb_id: round(100.0 * scorer([c.meta])[c.tmdb_id], 1)
          for c in candidates.values()
      }
  else:
      fits = normalized_fits([c.meta for c in candidates.values()], weights)
  ```
  where `_ranker()` loads `art.active_model(conn)`, builds `lgb.Booster(model_str=row["model"])` cached by version, returns a scorer computing features for candidates from `Profile.from_films(diary)` and `art.neighbors`.
- `Candidate`: `code_score` drops `boost`; `score` returns `code_score` (no blend). `final_score` in `_surface` returns `round(row["code_score"], 1)`.
- `_rank_pool`: call DeepSeek once per set (`_reasons` using the existing `_rank` request but `ranker` reasons only; store returned reason per `tmdb_id`, `llm_rank_score=None`). Remove `rank_score` blending; `rank_score` may stay only if unused → delete. `degraded` when DeepSeek fails or returns no entries.
- `_pool_row`: `taste_score` = fit, `director_boost=None`.
- DeepSeek `_rank` prompt: keep the JSON shape (`ranking` with `reason`), but the system/user text asks for a one-sentence reason per candidate, not an ordering; drop order use.

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_recommend.py tests/test_recommend_api.py tests/test_library.py tests/test_deepseek.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/tvhub/recommend.py src/tvhub/library.py tests/test_recommend.py tests/test_recommend_api.py tests/test_library.py
git commit -m "feat: cards scored by learned ranker, DeepSeek writes reasons (#192)"
```

---

### Task 7: Card UI shows "fit NN%"

**Files:**
- Modify: `frontend/src/lib/api.ts` (`RecommendationItem.ranker_fit: number | null`)
- Modify: `frontend/src/lib/filmCard.ts` (`scoreLine`)
- Test: `frontend/src/lib/filmCard.test.ts`

**Interfaces:**
- Consumes: `RecommendationItem.ranker_fit`.
- Produces: `scoreLine` renders `fit NN%` for ranker-scored cards; v2 cards render unchanged.

- [ ] **Step 1: Write failing test** in `frontend/src/lib/filmCard.test.ts`:

```ts
it('shows fit NN% for ranker-scored cards', () => {
  expect(scoreLine({ ...base, score: 83, ranker_fit: 82.6, taste_score: 82.6, director_boost: null, llm_rank_score: null }))
    .toBe('83 · fit 83% · ★7.8');
});
```
(Extend the existing `base` fixture with `ranker_fit: null`.)

- [ ] **Step 2: Run test and see it fail**

Run: `cd frontend && npm test -- filmCard`
Expected: FAIL.

- [ ] **Step 3: Implement**

`api.ts`: add `ranker_fit: number | null;` to `RecommendationItem`.
`filmCard.ts`:
```ts
if (i.ranker_fit !== null) {
  return [`${Math.round(i.score)}`, `fit ${Math.round(i.ranker_fit)}%`, ...(i.vote_average !== null ? [`★${i.vote_average.toFixed(1)}`] : [])].join(SEP);
}
```

- [ ] **Step 4: Run checks**

Run: `cd frontend && npm test && npm run check`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add frontend/src/lib/api.ts frontend/src/lib/filmCard.ts frontend/src/lib/filmCard.test.ts
git commit -m "feat: show fit NN% on ranker-scored cards (#192)"
```

---

### Task 8: Re-baseline v2, acceptance run, and PR

**Files:**
- Modify: `docs/superpowers/specs/2026-12-27-reco-engine-v3-design.md` (baseline numbers) and the #192 spec if numbers change
- No code.

- [ ] **Step 1:** `uv run pytest` on touched modules: `tests/test_reco_features.py tests/test_reco_ranker.py tests/test_reco_build.py tests/test_reco_labels.py tests/test_taste.py tests/test_recommend.py tests/test_recommend_api.py tests/test_cli_reco.py tests/test_migration.py tests/test_reco_artifacts.py`.
- [ ] **Step 2:** On the live/sandbox DB with an active version, run `uv run tvhub reco eval` and record v2 (re-baselined after the `−2.5` offset) and ranker hit rate@10, NDCG@10, deep cuts.
- [ ] **Step 3:** Run the weekly job locally against the live DB (or sandbox) to train and gate; confirm `ranker_model` row and metrics.
- [ ] **Step 4:** Start the app and verify on the phone over USB that a refill shows "fit NN%" on cards (via `pwsh frontend/scripts/emulator.ps1`).
- [ ] **Step 5:** Update baseline numbers in the v3 spec, commit, open PR with before/after numbers and close #192.
