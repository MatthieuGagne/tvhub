# tvhub — Recommended section and recommendation engine

Date: 2026-12-17
Status: approved in brainstorming; awaiting written-spec review

## 1. Purpose

Add a **Recommended** section to tvhub and an on-demand recommendation engine
that proposes films to watch on the TV.

- First version mixes two sources: an LLM (DeepSeek) that reasons from the
  user's ratings, diary and review text, and Letterboxd's `lbd recs` command as
  a novelty/surprise pool.
- The user rates what they have already seen; that feedback sharpens taste and
  cleans the "already seen" set.
- Refresh is **on demand only** (button in the UI, or manual CLI command). No
  scheduler, no cron, in this iteration.

Out of scope: background scheduling, multi-user support, embedding/online
learning, evaluation dashboards, automatic decisions about availability.

## 2. Evidence from the review session (2026-12-16 – 17)

Five rounds of proposals and ratings (89 distinct films shown, 37 seen and
rated; every rating logged to Letterboxd and the local DB):

| Source | Shown | Seen | Avg rating (seen) | Liked / seen |
|---|---|---|---|---|
| LLM-only | 33 | 17 (52%) | 4.27 | 8/17 |
| Letterboxd-only | 41 | 11 (27%) | 4.36 | 6/11 |
| Both | 3 | 0 | — | — |

Findings that drive the design:

1. Both sources predict well when the film has been seen (ratings 3.5–5.0,
   average ~4.3). The LLM's taste reasoning over review text is the strongest
   ranking signal; its bold/deep-cut picks landed well (5★, 5★, 4★).
2. The bottleneck is **"already seen"**, not taste: the user's Letterboxd
   history is incomplete, so the LLM proposes many films they have seen but
   never logged (52% seen rate; 75% in the blind first run). `lbd recs`'s
   live watched exclusion works better (27% seen rate) and improves as films
   are logged.
3. `lbd recs` "scores" are just rank positions; matched directors/cast were
   always empty. Its pool is ~75% non-feature noise (TV, anime series,
   concerts, specials) and its deeper pages are arbitrary. Its value is
   novelty/surprise, not ranking.
4. Overlap between the two sources is rare (3 films), so the agreement bonus
   is kept small until more evidence exists.
5. Films marked "not seen" are **not rejects** — the user considered many of
   them good recommendations. They go to a "Maybe later" bank rather than
   being discarded.
6. A wrong film can be logged if a title is resolved loosely (a bad slug once
   mapped to an unrelated film). Resolution must verify title and year.
7. LLM confidence is directionally meaningful (85–88 → mostly 4.5–5; 78–84 →
   3.5–4.5) but overconfident in absolute terms; it is a ranking weight, not
   a probability.

## 3. Architecture

```mermaid
flowchart LR
  UI[Recommended tab<br/>Svelte PWA] -->|GET /api/recommendations| H[Hub]
  UI -->|POST refresh / feedback| H
  H --> R[recommend module]
  R --> LB[letterboxd / lbd] --> LBD[(letterboxd.com)]
  R --> DS[deepseek client] --> API[(api.deepseek.com)]
  R --> JW[justwatch] --> JWD[(JustWatch)]
  R --> DB[(SQLite)]
```

- **Backend:** new `recommend` module plus a thin `deepseek` HTTP client.
  `Hub` exposes refresh/latest/feedback; `api` stays thin over `Hub`.
- **Frontend:** a new `Recommended` view in the Svelte app.
- **Job:** refresh runs as a FastAPI background task when started from the UI,
  or synchronously via `tvhub recommend refresh`. There is no scheduler.

### Module responsibilities

| Module | Responsibility | Depends on |
|---|---|---|
| `deepseek` | One JSON chat-completion call to the DeepSeek API: request building, timeout, JSON parsing, typed errors | HTTPS, `DEEPSEEK_API_KEY` |
| `recommend` | Taste profile, `lbd recs` candidate fetch, LLM propose + blend, film resolution/validation, filtering/scoring, batch persistence, feedback handling | `letterboxd`, `justwatch`, `deepseek`, `library`, DB |
| `library` | New DB helpers for batches, items, exclusions, seen films | DB |
| `core.Hub` | Orchestrates `recommend.refresh/latest/feedback`; resolves film details/offers for display | all modules |
| `api` | Three routes over `Hub` | `Hub` |

## 4. Configuration

Non-secret settings in `config.toml`; the API key comes from the environment
(`DEEPSEEK_API_KEY`) so the config still holds nothing secret.

```toml
[recommend]
model = "deepseek-chat"
batch_size = 15
lbd_pages = 6          # depth of the lbd recs pass
llm_share = 0.6        # target share of LLM-originated picks
surprise_share = 0.33  # share of bold/deep-cut picks requested
cooldown_days = 30     # re-show a "not seen" film only after this delay
```

Defaults apply when the block is absent. Missing `DEEPSEEK_API_KEY` disables
refresh with a clear error; the existing batch stays visible.

## 5. Data model (new tables)

| Table | Fields | Notes |
|---|---|---|
| `recommendation_batch` | `id`, `created_at`, `status` (`running`/`ok`/`failed`), `model`, `error` | Latest `ok` batch is what the UI serves. |
| `recommendation_item` | `id`, `batch_id`, `position`, `film_id` (nullable), `letterboxd_slug`, `title`, `year`, `poster_url`, `source` (`llm`/`letterboxd`/`both`), `score`, `lbd_score`, `llm_confidence`, `reason`, `feedback` (`null`/`seen`/`not_seen`/`dismissed`), `feedback_at` | Ranked picks with provenance and reasons. |
| `recommendation_exclusion` | `slug` PK, `title`, `year`, `kind` (`seen`/`not_seen`/`dismissed`/`shown`), `created_at`, `expires_at` | `seen`: permanent. `not_seen`: first-batch "maybe later" bank with cooldown. `dismissed`: permanent. `shown`: cooldown window for repeated appearance. |
| `seen_film` | `slug` PK, `title`, `year`, `source` (`letterboxd`/`app`/`feedback`), `added_at` | Union with local diary and live watched checks; makes "already seen" independent of Letterboxd completeness. |

Rules:

- A new refresh inserts its batch and items in one transaction. If any step
  fails, the batch is marked `failed` with an error and the previous `ok`
  batch remains the served one.
- `recommendation_item.feedback = 'seen'` with rating inserts/updates
  `seen_film` and posts a diary entry to Letterboxd through the existing log
  path (watched date defaults to today; rating/liked/review as given).
- `not_seen` and `dismissed` never post to Letterboxd. `not_seen` items are
  listed in the "Maybe later" bank and are not re-suggested until
  `cooldown_days` passes.
- Unresolved picks are dropped before the batch is stored.

## 6. Refresh pipeline

`recommend.refresh` performs, in order:

1. **Taste profile** — deterministic text built from local + live sources:
   rating distribution, top-rated and liked films, recent diary entries,
   review excerpts, and explicit user preferences (e.g. "likes to be
   surprised", "likes all genres"). No raw personal data beyond films is
   stored.
2. **Exclusions** — seen set = `seen_film` ∪ local `diary_entry` ∪
   `recommendation_exclusion` (`seen`, `dismissed`) ∪ active cooldown
   (`not_seen`, `shown` with `expires_at` in the future). Also includes the
   watched set from the live `lbd recs` output.
3. **Letterboxd pool** — run `lbd recs --pages <lbd_pages> --pool-size 500
   --limit 300 --format json`. Keep entries that are feature films (verified
   against Letterboxd/JustWatch type; TV series, miniseries, specials,
   concert films, live albums are dropped), not excluded, with rank and score
   preserved as `lbd_candidates`.
4. **LLM proposal (call 1)** — deepseek `POST /chat/completions` with
   `response_format: json_object`, temperature low. Input: taste profile +
   exclusion titles + instructions: propose ~15 feature films, movies only,
   not in exclusions, include bold/deep cuts (`surprise_share`), output JSON
   `{"proposals":[{"title","year","confidence":0-100,"reason"}]}`.
5. **LLM blend (call 2)** — input: taste profile + proposals + `lbd_candidates`
   (with lbd rank/score). Output JSON
   `{"picks":[{"title","year","score":0-100,"source":"letterboxd"|"llm"|"both","reason"}]}`
   of `batch_size` entries, respecting `llm_share` and `surprise_share`.
   Duplicates across sources are merged and labelled `both`.
6. **Resolution and validation** — for every pick, resolve via JustWatch
   search (`title`, `year`) → TMDB id → `letterboxd.slug_for_tmdb` →
   `letterboxd.film`; require normalized title equality (case/punctuation
   insensitive, with simple alias tolerance) and year within ±1, otherwise
   drop the pick. Attach poster and film id (`upsert_film`).
7. **Final filters and scoring** — re-apply exclusions (the LLM may name a
   film that is seen even if it was in the exclusion list), drop non-movies,
   drop picks with no playable offer on the user's subscribed services (the
   LLM is asked for extra picks to compensate; resolution runs in parallel),
   drop duplicates, then compute the displayed score:
   - `lbd_norm = 100 * (1 - (lbd_rank - 1) / (N - 1))` when an lbd rank exists;
   - `llm_conf` = model confidence (0–100), or 50 when the LLM did not score
     a film;
   - `score = 0.65 * llm_conf + 0.35 * lbd_norm + 5 * both_bonus`, clamped
     0–100; when only one signal exists it is used alone (renormalized).
   Quotas: at most `ceil(batch_size * llm_share)` LLM-originated picks and at
   least one bold pick, unless the pool has too few eligible films. The
   ranking is then trimmed to `batch_size` and ordered by score.
8. **Persist** — insert batch + items; mark each shown item in
   `recommendation_exclusion` (`kind='shown'`, `expires_at = now + cooldown_days`).

### Failure handling

| Failure | Behavior |
|---|---|
| Missing `DEEPSEEK_API_KEY` | Refresh fails fast with a specific message; previous batch stays. |
| DeepSeek timeout / HTTP error / invalid JSON | Mark batch `failed`; keep previous batch; surface message in UI. |
| `lbd recs` error | Mark batch `failed`; previous batch stays. (No partial degraded batch in v1.) |
| A pick fails resolution | Drop that pick; if fewer than `batch_size` remain, keep what resolved and show a note (not a failure). |
| Duplicate refresh requested | Second request returns 409/conflict while one is `running`; finished runs are idempotent. |

## 7. API

| Method | Path | Behavior |
|---|---|---|
| `GET` | `/api/recommendations` | Latest `ok` batch: metadata (`created_at`, `status` of any running refresh, `error` if last attempt failed) + items joined with local film data and current offers on subscribed services. Includes "Maybe later" items (`not_seen` within cooldown). |
| `POST` | `/api/recommendations/refresh` | Starts a background refresh; returns `{status: "running"}`; 409 if one is running. |
| `POST` | `/api/recommendations/{item_id}/feedback` | Body `{status: "seen"|"not_seen"|"dismissed", rating?, liked?, review?, watched_date?}`. `seen` posts the diary entry and marks `seen_film`; returns the updated item/log result. |

## 8. UI — Recommended tab

- New nav entry `Recommended` alongside Lookup / Playlists / Diary / TOU.TV.
- Header: "Generated <date>" + **Refresh** button; while running shows a
  spinner ("Building recommendations…") and keeps the previous list visible.
- Each card: poster, title (year), score, small source tag
  (`Letterboxd` / `AI` / `Both`), the one-line reason, streaming availability
  for subscribed services, and actions:
  - **Play** / open film → existing film detail + Play flow;
  - **Seen: rate it** → opens the existing LogForm for that film (no play
    session required), posts to Letterboxd + local diary, marks feedback
    `seen`;
  - **Not seen** → moves to Maybe later (no Letterboxd write);
  - **Not interested** → dismisses permanently.
- **Maybe later** section under the main list: films marked not seen within
  the cooldown, with Play / Seen actions.
- Empty states: no batch → explanation + Refresh; missing key → specific
  setup message; failed last refresh → error banner while keeping the last
  good list.

## 9. CLI

- `tvhub recommend refresh` — runs one refresh synchronously, prints the new
  batch summary (or the error).
- `tvhub recommend show` — prints the latest batch.
- No scheduler is installed; a later iteration may add one. Until then, the
  UI Refresh button and the CLI command are the only triggers.

## 10. Error handling summary

Reuse the existing typed-error → HTTP-status pattern (`_ERRORS` in `api.py`):
- `DeepSeekMissing` → 503 `deepseek_unavailable` (message names
  `DEEPSEEK_API_KEY`);
- `DeepSeekError` → 502 `deepseek_error`;
- `LbdError` family already mapped;
- `Conflict` → 409 for a concurrent refresh;
- `ValueError` → 400 for bad feedback bodies.

No silent swallowing; failed refreshes never overwrite a good batch.

## 11. Testing

- **Unit (pytest):**
  - exclusion/seen/cooldown filtering and dedupe;
  - title+year validation (including near-matches and the wrong-slug case);
  - score normalization, blend weights, quota and surprise enforcement;
  - batch persistence atomicity and "keep previous batch on failure".
- **Contract:** recorded DeepSeek JSON responses for propose/blend parsed into
  typed models; malformed or missing fields raise typed errors; fake
  `lbd recs` JSON fixtures (movie vs TV/concert noise).
- **API (test_api.py):** GET recommendations (empty, populated, running,
  failed), refresh conflict, feedback transitions with a fake LLM/lbd.
- **Frontend:** type-check and build; verified in phone and desktop browsers.
- **Real run:** one manual refresh against the user's account; confirm cards,
  reasons, streaming labels, Play flow, Seen→LogForm→Letterboxd/local DB
  write, Maybe later bank, and that refreshing with a missing key keeps the
  old batch.

## 12. Out of scope / later iterations

- Scheduled/background refresh (Task Scheduler, cron, server timer).
- Scoring using streaming availability beyond the hard availability filter
  (availability is a filter today, not a ranking weight).
- Multi-user accounts, online learning from ratings, embedding similarity.
- Recommendation history/analytics UI beyond the latest batch and the
  Maybe later bank.
