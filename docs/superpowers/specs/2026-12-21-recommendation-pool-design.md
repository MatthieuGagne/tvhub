# Recommendation pool — design

Date: 2026-12-21
Issue: #126
Status: draft, awaiting review

## 1. Goal

Replace the one-shot 15-card refresh with a persistent `recommendation_pool`
of availability-verified candidates that surfaces 10-card chunks as the user
reacts to them. The queue never runs dry, refreshes stop draining the
candidate pool, and third-party calls (JustWatch / TMDB) are bounded and
cached.

## 2. Root cause (from issue #126 notes)

The 30-day `shown` burn plus the 10×-per-seat availability cap drained the
candidate pool: nothing survives one refresh, and there is no pre-verified
reservoir. ~35% of candidates resolve to a subscribed service, so a fixed
15-card batch starves. On top, there is no JustWatch/TMDB cache or rate
limit (19 refreshes × up to 150 JustWatch searches; 844 films missing
`justwatch_id` → 2 calls per film open).

## 3. Model

Three flows replace `_run()`'s generate-then-persist:

1. **Refill** — widen `pools.gather` (more TMDB pages per seed, people,
   keywords, LLM proposals *including recent films for the `new` slot*);
   availability-check in `code_score` order, capped at **100 JustWatch
   lookups per refill** (30/50/20 per seat for 3/5/2); hard-filter to
   subscribed services; dedupe against pool + active exclusions; score;
   **DeepSeek-rank here** (per slot) and store `reason` + `llm_rank_score`
   in the pool; bank to a target of **30**.
2. **Surface** — pick the top-10 from the pool (slots 3/5/2, spillover by
   final score), re-filter against *active* exclusions at surface time,
   write `recommendation_item` rows + 14-day `shown` exclusions, and remove
   those 10 rows from the pool. Pure DB + read: **zero JustWatch calls,
   zero DeepSeek calls** (ranking already happened at refill).
3. **Drain → surface** — `GET /api/recommendations` returns the current
   chunk; when the chunk is fully consumed, the next `GET` surfaces the
   next chunk automatically (no client action). If fewer than 10 eligible
   films remain, open a running batch and refill first.

The "batch" row now represents one surfaced **chunk** (10 items), not a
whole refresh. `recommendation_batch.status` (`running`/`ok`/`failed`)
is reused for refill-in-progress and failed-gather states.

### Pool is a staging reservoir

A film enters the pool only when it is gathered, scored, and confirmed
available on a subscribed service. Surfacing *pops* it from the pool and
writes a `shown` exclusion (14-day TTL). It can re-enter later only through
a future refill, once its `shown` exclusion has expired (R5). `seen` /
`dismissed` films are never re-added (permanent exclusions).

## 4. Data model (schema version 7)

New tables:

```sql
CREATE TABLE recommendation_pool (
  film_id         INTEGER PRIMARY KEY,
  tmdb_id         INTEGER,
  title           TEXT NOT NULL,
  year            INTEGER,
  slot            TEXT NOT NULL CHECK (slot IN ('new','gem','classic')),
  source          TEXT NOT NULL CHECK (source IN ('llm','tmdb','both')),
  taste_score     REAL,
  director_boost  REAL,
  genre_penalty   REAL,
  code_score      REAL NOT NULL,
  llm_rank_score  REAL,
  reason          TEXT,
  available       TEXT,          -- comma-joined subscribed service names
  gathered_at     TEXT NOT NULL
);

CREATE TABLE film_offer (        -- JustWatch offer cache, 7-day TTL
  justwatch_id    TEXT PRIMARY KEY,
  offers          TEXT NOT NULL, -- JSON [{service_id, service_name, target_url}]
  fetched_at      TEXT NOT NULL
);

CREATE TABLE tmdb_miss (         -- negative TMDB cache, <=1-day TTL
  key             TEXT PRIMARY KEY,  -- e.g. 'search:<title>:<year>'
  fetched_at      TEXT NOT NULL
);
```

- `recommendation_batch.stats` and `recommendation_item` are unchanged;
  `shown` exclusion TTL moves from `cooldown_days` (30) to a new
  `shown_ttl_days` (14).
- Migration `migrate_v7` creates the three tables (no `ALTER` of existing
  columns needed); `SCHEMA` mirrors them for fresh DBs. It also cleans up the
  v6 one-shot model so the pool starts fresh: deletes old
  `recommendation_item` and `recommendation_batch` rows (a stale 15-card batch
  would otherwise surface as a "chunk") and transient `shown` exclusions
  (re-issued at 14 days on surface). User intent survives in `seen`/`dismissed`
  (permanent) and `not_seen` (30-day) exclusions, `seen_film`, and `diary_entry`.

## 5. Config (`[recommend]`)

| Key | Old | New |
|---|---|---|
| `slot_new` / `slot_gem` / `slot_classic` | 4 / 8 / 3 | 3 / 5 / 2 |
| `cooldown_days` (shown TTL) | 30 | 14 (rename to `shown_ttl_days`) |
| `pool_target` | — | 30 |
| `pool_floor` | — | 10 (== chunk size) |
| `chunk_size` | — | 10 |
| `refill_budget` | — | 100 (JustWatch lookups per refill) |
| `pool_max_age_days` | — | 60 (R10: drop older rows) |
| `jw_rate_rps`, `tmdb_rate_rps` | — | rate-limiter bounds |

## 6. Refill

Extends `_run()`'s candidate machinery but writes to the pool instead of a
batch:

- Widen `pools.gather` sources: more recommendations pages per seed,
  people discover, keyword discover, and LLM proposals that now also cover
  the `new` slot (recent films).
- Availability-check candidates in `code_score` order, stopping at
  `refill_budget` lookups split 30/50/20 across slots; only films with ≥1
  subscribed service are banked.
- Dedupe against existing pool rows and active exclusions.
- After ~30 are banked (or budget exhausted), run one DeepSeek ranking
  **per slot**; store `llm_rank_score` + `reason` (fallback code reason on
  degraded mode) on the pool rows.
- Drop pool rows older than `pool_max_age_days` (60).

## 7. Surfacing

- Filter pool rows against active exclusions (seen/dismissed/active
  shown/active not_seen) *at surface time* — an exclusion added after
  gather must not surface.
- Pick top-10 by final score = `0.5·code_score + 0.5·llm_rank_score`
  (== `code_score` in degraded mode), slot quotas 3/5/2 with spillover.
- Persist in one short transaction (L6/L7 pattern): items, `shown`
  exclusions (14-day), pool-row deletes, batch `ok`. If the pool can't
  yield 10, do not surface — refill instead.

## 8. GET /api/recommendations and drain

- `latest()` gains `queue_size` = pool row count (R7).
- When the current chunk is drained (no un-feedbacked items):
  - pool ≥ `pool_floor` → surface the next chunk synchronously and return
    it (DB-only, fast; guarded/idempotent under the existing transaction
    lock so concurrent GETs surface once);
  - pool < `pool_floor` → start a refill (running state) and return the
    running status; the frontend already renders "Building…" and polls.
- A failed refill reuses the existing `failed` status + `last_error`
  message.
- Manual refresh (`POST /api/recommendations/refresh`) = refill + surface
  a fresh 10 immediately; undrained cards of the previous chunk return to
  the pool (their `shown` exclusions cleared, rows re-banked) rather than
  being stranded (R6).

## 9. Feedback race fix (R8)

- `set_recommendation_feedback` preserves `feedback_reason` when the new
  status equals the current one, and clears it only on a real change:

  ```sql
  UPDATE recommendation_item
     SET feedback = :s, feedback_at = :at,
         feedback_reason = CASE WHEN feedback = :s
                                THEN feedback_reason ELSE NULL END
   WHERE id = :id;
  ```

- `set_reason` becomes a single guarded write (no read-then-write window):

  ```sql
  UPDATE recommendation_item SET feedback_reason = :r
   WHERE id = :id AND feedback = 'dismissed';
  ```

  Caller checks `rowcount` to raise 409 when the item is no longer
  dismissed.

## 10. Third-party call hygiene (R9)

- A shared per-host **token-bucket rate limiter** injected into the
  JustWatch, TMDB, and TOU.TV clients (configurable `*_rate_rps`).
- `film_offer` cache (7-day TTL) backs `film` detail offers and refill
  availability.
- TMDB positive results stay in `tmdb_meta` (30-day); new `tmdb_miss`
  cache stores negative search/proposal lookups for ≤1 day.
- Chunk surfacing makes zero JustWatch calls; DeepSeek is not cached.

## 11. Acceptance criteria (from #126)

- [ ] Drained batch auto-surfaces the next 10 — no refresh.
- [ ] A chunk never surfaces with fewer than 10.
- [ ] Every surfaced card was available on a subscribed service at gather.
- [ ] A 30-film consume cycle costs ≤100 JustWatch lookups, zero on surface.
- [ ] Reason survives a concurrent refresh persist (regression test).
- [ ] `shown` re-entry after 14 days; seen/dismissed never reappear.
- [ ] Queue count visible in UI.
- [ ] Manual refresh returns undrained cards to the pool.
- [ ] TMDB misses ≤1 day; positive results 30 days.
- [ ] Rate limiter bounds third-party rates.

## 12. Out of scope

Scheduler/cron; availability re-verification at surface time; "not on your
services" cards; caching DeepSeek/Letterboxd/Roku. Genre-penalty tuning
stays in #120.
