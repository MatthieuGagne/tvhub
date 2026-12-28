# Recommendation engine v3 — design

## Goal

Better recommendations, in priority order:

1. **Hit rate** — more of each set are films the user rates ≥ 3★.
2. **Discovery** — more deep cuts.
3. **Freshness** — the pool never runs dry or repeats.

Plus three user-facing features: **"If you liked"** on every film page, a **mood prompt** that steers the
feed, and similarity for **brand-new films** opened from search.

## Context

Engine v2 (`src/tvhub/recommend.py`, `pools.py`, `taste.py`, `slots.py`) gathers ~780 TMDB candidates from
the same seeds each refill, scores them with a fixed hand-weighted taste formula averaged 50/50 with a
DeepSeek rank, and slots them by vote count. Observed problems: the pool exhausted itself (refill 23,
2026-12-26), weights never learn from feedback, `director_boost` is always 0, DeepSeek "AI 0" drags weak
fits into the score, no diversity control.

Constraints: single user; Cloud Run service (CPU only); Turso free plan (10 M rows written/month); $0
budget beyond the existing DeepSeek spend; MovieLens may only be used offline (never loaded at request
time) and its raw ratings are never stored.

## Architecture

Approach A: offline-learned ranker over multi-source retrieval.

```mermaid
flowchart TB
  subgraph Weekly[Cloud Run Job, weekly]
    ML[MovieLens 32M] --> EASE[EASE similarity]
    TM[TMDB metadata] --> EMB[Content embeddings]
    DI[Diary + feedback] --> GBM[Train LightGBM ranker]
    EASE --> ART[(Artifacts in Turso)]
    EMB --> ART
    GBM --> ART
  end
  subgraph Service[Cloud Run service]
    ART --> RET[Retrieval]
    RET --> RANK[Ranker + MMR + quotas]
    RANK --> POOL[Pools: normal / mood]
    ART --> LIKE[If you liked]
    MOOD[Mood parser] --> RET
  end
```

## 1. Weekly job

`tvhub-model`, a Cloud Run Job (2 vCPU, 8 GiB) triggered weekly by Cloud Scheduler.

1. Download `ml-32m.zip` to ephemeral disk each run; nothing raw is persisted.
2. Keep films with ≥ 50 ratings (~15–20 k); map to TMDB via `links.csv`.
3. EASE item-item model; λ tuned once with the evaluation harness. Top 50 crowd neighbours per film.
4. Embed "title · overview · genres · keywords · director" with `bge-small-en-v1.5` (ONNX via
   `fastembed`, 384 dims) for the kept catalog plus every film tvhub has metadata for. TMDB overviews are
   cached; only films new since the last run cost API calls. Top 50 content neighbours by cosine.
5. Train the ranker (section 3) and run the evaluation gate (section 6).
6. Write everything under a new `model_version`, then atomically switch the active pointer.

The previous version's rows are deleted after the switch.

### Storage (Turso)

One row per film, packed blobs: ~25 k films × 2 tables × 4 runs ≈ 200 k rows written per month (2 % of the
free 10 M):

| Table | Columns |
|---|---|
| `film_neighbor` | `tmdb_id`, `version`, `crowd` BLOB (50 × id+score), `content` BLOB (50 × id+score) |
| `film_embedding` | `tmdb_id`, `version`, `vector` BLOB (384 × float16) |
| `ranker_model` | `version`, `model` (LightGBM text), `metrics` JSON, `created_at` |
| `model_version` | active version pointer |

Only derived scores are stored, never MovieLens ratings.

### On-demand embedding (service)

A film with no stored embedding (new release, obscure, first opened from search) is embedded in the service
on first request with the same ONNX model, compared against all stored vectors (~20 MB held in memory),
and its content neighbours are saved so it happens once. For films absent from MovieLens, TMDB
`/recommendations` fills the crowd column. The service moves to 1 GiB memory. The same embedder serves mood
vibe matching (section 5).

## 2. Retrieval

Candidates per refill (~2–5 k before filters, ~500–1.5 k after):

- Crowd and content neighbours of the user's positive films (section 3), **rotating** which positives seed
  each refill so successive refills cover different parts of the catalog.
- Existing TMDB sources (seed recommendations, people, keywords, loved films) with deeper pages.
- ~40 DeepSeek proposals from the taste profile.
- Want list and want playlists, always.

Existing exclusions (diary, seen, shown, dismissed, Maybe later cooldown) and the JustWatch availability
filter stay. JustWatch budget counts network lookups only (shipped in `00d7db4`).

## 3. Ranking

### Labels

| Source | Label | Weight |
|---|---|---|
| Diary 4.5–5★ or liked | positive | 1.5 |
| Diary 3–4★ | positive | 1.0 |
| Diary 2.5★ | negative | 0.5 |
| Diary ≤ 2★ or abandoned | negative | 1.0 |
| Card marked Seen with rating | by rating, as above | |
| Card dismissed "weak fit" | negative | 1.0 |
| Dismissed "already known", Maybe later, no feedback | ignored | |

Target: P(rating ≥ 3★). The taste formula's per-film weight moves from `rating − 3` to `rating − 2.5`.

### Features

Computed leave-one-out against the diary with the film removed:

- Crowd affinity: max and mean EASE similarity to positive films; same to negative films.
- Content affinity: same, using embeddings.
- People: director and cast affinity (from `taste.py`).
- Keyword fit; per-genre mean rating.
- Era: decade preference; age in years.
- Popularity: log vote count; TMDB vote average.
- Source flags: crowd, content, TMDB, DeepSeek, loved-film.

### Model

LightGBM binary, ~50 trees, depth ≤ 4, retrained weekly in the job. Trained on everything before the last
90 days, validated on the last 90 days.

### Re-ranking a set of 10 from the pool of 30

1. Score = model probability.
2. MMR: greedy pick penalised by max similarity to already-picked films, λ = 0.7 (tuned with the harness).
3. Quotas: ≥ 3 films under 2,000 votes (deep cuts); ≥ 2 films from the last 2 years. These replace the
   New/Gem/Classic vote slots.

### DeepSeek

Proposes candidates, writes one reason per card (one call per set, fed the card's top features), and parses
moods. It no longer contributes to the score.

### Removed

`director_boost`, the Gem/Classic vote-floor slots, the 50/50 DeepSeek score blend. Card stats show
"fit NN%" (model probability) instead of "AI".

## 4. "If you liked" (film page)

New endpoint `GET /api/films/{id}/similar`, rendered in `FilmPanel.svelte`, loaded after the page.

| Film | Block 1 (always) | Block 2 (unseen only) |
|---|---|---|
| Seen | "If you liked this, you could also watch…" | — |
| Not seen | "If you like this, you could also watch…" | "You'd like this because you loved…" |

- Block 1: 8 neighbours (crowd ∪ content), excluding seen and dismissed films, ordered by ranker score,
  with services badges; tap opens that film's page.
- Block 2: up to 3 diary films rated ≥ 4★ with the highest similarity to this film.
- Block 1 is hidden when fewer than 3 neighbours remain after exclusions; block 2 when no ≥ 4★ diary film
  appears among the film's neighbours.

## 5. Mood prompt

- UI: "Set a mood" field on Recommended with a **Keep / Just one set** toggle (default Keep). Active mood
  shows as a chip ("Mood: horror like *Land of the Dead* ✕"); tapping it shows the parsed constraints.
  One mood at a time; a new mood replaces the old.
- API: `POST /api/recommendations/mood {prompt, once}`; `DELETE /api/recommendations/mood`.
- Parse: DeepSeek turns the prompt into `{anchors[], genres[], keywords[], era, runtime, country,
  popularity, vibe}`.
- Retrieval: anchors seed crowd/content neighbours; genres, keywords and era drive TMDB discover; DeepSeek
  proposals use the prompt instead of the profile.
- Hard filters: era, genre and similar constraints are strict; normal exclusions and availability apply.
- Ranking: the same ranker scores by taste; a mood-fit score (embedding similarity to anchors and vibe) is
  blended in; MMR and quotas apply.
- Pools: a separate mood pool; clearing switches back to the normal pool without rebuilding it. A one-set
  mood clears itself once its set is fully answered. Setting a mood returns unanswered cards to the pool,
  as Refresh does.
- Thin results: loosen the weakest constraint first (vibe → keywords → era range ±5 years), and the chip
  names what was loosened.
- Feedback under a mood counts toward taste as usual; the mood itself is not stored as a preference.

## 6. Evaluation

`uv run tvhub reco eval`, also run by the weekly job.

- Holdout: seeded 5-fold over rated diary films; each held-out hit is ranked among 100 sampled unseen
  films from the MovieLens catalog (films with crowd neighbours in the active version, ~15.8k with
  metadata). MovieLens 32M is a frozen dataset, so the sample pool does not drift as `tmdb_meta` grows;
  sampling from `tmdb_meta` made the baseline jump when the first build added ~17k films. Not a recent-days holdout: diary dates are not viewing dates (Letterboxd imports and
  seen sessions log 10–84 films on a single day; only 7 hits in the last 90 days came from ordinary days).
- Metrics: hit rate@10 and NDCG@10 (≥ 3★ is a hit); share of hits under 2,000 votes and catalog coverage;
  overlap between consecutive refills (mean Jaccard of each refill's gathered candidates, exclusions
  included, logged in `recommendation_refill`).
- Baseline: the v2 engine is measured first; every child PR reports before/after.
- Gate: a new model goes live only if hit rate does not drop and NDCG improves; otherwise the previous
  version stays active.

### Baseline (v2, 2026-12-28, MovieLens catalog)

```
v2 baseline — 550 held-out hits (5-fold, 100 sampled unseen films each)
  hit rate@10   0.487
  NDCG@10       0.298
  deep cuts     0.243
  coverage      0.156
  pool overlap  0.958 (last 2 refills)
```

Reference scorers on the same split:

| Scorer | hit rate@10 | NDCG@10 | deep cuts |
|---|---|---|---|
| Fixed arbitrary order | 0.100 | 0.043 | 0.345 |
| Most votes first | 0.449 | 0.253 | 0.000 |
| v2 taste fit | 0.487 | 0.298 | 0.243 |

The 2026-12-27 baseline (hit rate 0.366) sampled from `tmdb_meta` and is not comparable. v2 beats
"most votes first" by a small margin; its edge is deep cuts. Pool overlap of 0.958 means consecutive
refills gather almost the same candidates, the staleness #190 targets. v2 ranks by rating
(median rank out of 101, before the 2026-12-27 seen session): 5★ 4, 4.5★ 11.5, 4★ 25.5, 3.5★ 29, 3★ 63,
but 2–2.5★ films land at 25–32 (Rocky V ranks 1st). A 15-film seen-session spot check agreed: v2 placed the
films seen at a median rank of 5, but its two top picks were 3.5★ (Rocky II, Titanic) and the 4.5★ Creed came
11th.

### Re-baseline (2026-12-28, after #192 taste offset −2.5 and sampled negatives)

On the current live diary (550–565 held-out hits, seeded 5-fold, 100 sampled unseen films):

| Scorer | hit rate@10 | NDCG@10 | deep cuts |
|---|---|---|---|
| v2 taste fit (re-baselined) | 0.522 | 0.316 | 0.230 |
| Learned ranker (#192, 3 sampled negatives per labelled film, final seed 7) | 0.749 | 0.468 | — |

Pool overlap dropped to 0.642 (last 8 refills) after #190; the old 0.958 figure above predates it.
The original baseline table is kept for history; the gate uses the re-baselined v2 numbers from the same
run as the candidate model.

## 7. Failure handling

| Failure | Behaviour |
|---|---|
| Weekly job fails | Previous version stays active; error logged |
| No model version yet | v2 behaviour |
| Embedding model fails to load | Skip on-demand neighbours; stored neighbours still served |
| DeepSeek unavailable | No proposals or reasons (degraded note); ranking unaffected |
| Mood parse fails | Error on the chip; current feed untouched |
| Mood too narrow | Loosening, shown on the chip |
| Pool still runs dry | Error names the drop counts; API never returns 500 |

## 8. Cost

All within free tiers: Cloud Run Job (~6 % CPU, ~13 % memory allowance), service at 1 GiB, one Cloud
Scheduler job, Turso ~40 MB and ~200 k rows written/month. Artifact Registry stays under 0.5 GB only if the
deploy step deletes superseded images. DeepSeek adds one short call per mood.

## 9. Testing

- Unit: blob packing; labels and leave-one-out features; MMR and quotas; mood loosening order; model
  swap gate; `/similar` exclusions.
- Job: a ~50-film MovieLens-shaped fixture runs the full job in seconds in CI.
- Runtime: each child verified on the phone over USB.

## 10. Epic breakdown

| # | Child | Depends on |
|---|---|---|
| 1 | Evaluation harness and v2 baseline | — |
| 2 | Weekly job, neighbour and embedding artifacts, on-demand embedding | — |
| 3 | Retrieval rewrite (neighbours, rotating seeds, deeper TMDB) | 2 |
| 4 | "If you liked" on the film page | 2 |
| 5 | Learned ranker replaces the taste formula | 1, 2 |
| 6 | MMR diversity and quotas | 5 |
| 7 | Mood prompt | 3, 5 |
| 8 | Feedback labels and v2 cleanup | 5 |

Order: 1 ∥ 2 → 4, 3 → 5 → 6, 7, 8. Children 1, 2 and 4 do not change the feed.
