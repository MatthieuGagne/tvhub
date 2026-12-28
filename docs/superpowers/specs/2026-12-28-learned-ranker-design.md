# Learned ranker (#192) — design

Part of #187; refines section 3 of `2026-12-27-reco-engine-v3-design.md`. Where the two differ, this file wins.

## Goal

A LightGBM model predicts P(I'd rate a film ≥ 3★) and replaces the hand-set taste formula and the DeepSeek
rank in the card score. DeepSeek still proposes candidates and writes card reasons. Cards show "fit NN%".

Done when `tvhub reco eval` shows the ranker beating v2 on NDCG@10 with hit rate@10 no lower, and a refill on
the phone shows "fit NN%".

## Changes from the epic spec

- **Validation uses the harness's seeded 5 folds**, not "the last 90 days": diary dates are not viewing dates
  (epic §6), so a date split holds almost nothing and would not be comparable with the v2 baseline.
- **No source flags.** Every label comes from the diary or card feedback; diary films were never retrieved,
  and the harness's sampled films have no source, so the flag cannot be learned or evaluated. #195 can add
  them once feedback labels accumulate.
- **Gate compares against both v2 and the active model** (section 3).

## 1. Features — `reco/features.py`

A `Profile` is built from a diary slice: positive and negative films (by `labels.is_positive`, abandoned =
negative) and the taste `Weights` from `taste.py`. `features(meta, profile, neighbours)` returns a fixed-order
vector:

| Group | Features |
|---|---|
| Crowd | max and mean similarity of the film's crowd neighbours that are positives; same for negatives |
| Content | the same four, from content neighbours |
| People | director affinity, cast affinity (`taste.py` weights) |
| Content tags | keyword fit, genre mean rating |
| Era | decade preference, age in years |
| Popularity | log(1 + vote count), TMDB vote average |

Neighbours come from the active version (`artifacts.neighbors`). A film without stored neighbours gets NaN
for the eight crowd/content features, which LightGBM treats as missing.

**Leave-one-out:** a training row for film *f* is computed against the profile with *f* removed, so a film's
own label never reaches its features.

## 2. Labels — `reco/labels.py`

| Source | Label | Weight |
|---|---|---|
| Diary 4.5–5★ or liked | 1 | 1.5 |
| Diary 3–4★ | 1 | 1.0 |
| Diary 2.5★ | 0 | 0.5 |
| Diary ≤ 2★ or abandoned | 0 | 1.0 |
| Card marked Seen | 1 | 1.0 (seen_session_answer stores no rating) |
| Card dismissed "weak fit" | 0 | 1.0 |
| Sampled unseen catalog film (not in diary or feedback) | 0 | 1.0, 3 per labelled film, seed 0 |
| Dismissed "already known", Maybe later, no feedback | not used | |

Sampled unseen catalog films give the classifier negatives, because diary labels are ~98% positive and without
them the model is nearly constant. A film appearing in the diary and in card feedback is labelled by the diary. The taste weight per film
moves from `rating − 3` to `rating − 2.5`; v2 is re-baselined in the same PR so before/after numbers compare
like with like.

## 3. Model and gate — `reco/ranker.py`

- `train(rows) -> lightgbm.Booster`: binary objective, 50 trees, max depth 4, fixed seed, sample weights from
  section 2.
- `ranker_scorer(train_films)` matches the harness's `Scorer` signature: it builds the profile from the
  fold's training films, trains on them, and scores candidates by probability. `tvhub reco eval` reports v2
  and the ranker side by side on the same folds.
- The weekly `build` runs the evaluation, then applies the gate:
  1. ranker NDCG@10 > v2 NDCG@10, **and**
  2. ranker hit rate@10 ≥ v2 hit rate@10, **and**
  3. ranker hit rate@10 ≥ the active model's recorded hit rate (skipped when there is none).
- On pass: train the final model on all labels, write `ranker_model` (`version`, model text, metrics JSON,
  `created_at`) under the new version. On fail: write no model row; the active model stays and the job logs
  the metrics and which condition failed. Neighbour artifacts are still promoted; the gate only governs the
  model.

## 4. Serving — `recommend.py`

- The service loads the active model with `lightgbm.Booster(model_str=...)`, cached per version.
- Card score = round(100 × P). Removed: the 50/50 blend in `score` / `final_score`, `llm_rank_score` as a
  score input, `director_boost`.
- DeepSeek proposes candidates and writes one reason per card for the set, given each card's strongest
  features. Its failure leaves ranking untouched (degraded note, as today).
- No model version: v2 scoring unchanged.
- MMR, quotas, and the Gem/Classic slot changes belong to #193; slot fill stays as it is here.
- Dependencies: `lightgbm` in `pyproject.toml`; `libgomp1` in the `Dockerfile`.

## 5. Card UI

The stats line shows "fit NN%" in place of "AI NN" for model-scored cards. Cards scored by v2 keep their
current display.

## 6. Failure handling

| Failure | Behaviour |
|---|---|
| Gate fails | Previous model stays active; metrics logged |
| Training raises | Same as gate fail; neighbour build unaffected |
| Model text fails to load in the service | v2 scoring; error logged once per version |
| No model yet | v2 scoring |

## 7. Testing

- Unit: leave-one-out (changing a film's own rating does not change its features); label mapping and
  weights; gate accept and each reject condition; missing neighbours give NaN; scorer falls back to v2 with no
  model.
- Job: the existing MovieLens-shaped fixture trains and gates in seconds.
- Acceptance: `uv run tvhub reco eval` numbers for v2 and the ranker in the PR; refill verified on the phone
  over USB shows "fit NN%".
