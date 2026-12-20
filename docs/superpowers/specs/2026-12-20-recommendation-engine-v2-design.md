# Recommendation engine v2 — design

Date: 2026-12-20
Issue: #94 (requirements), lessons comment on #94 (2026-12-20)
Status: draft, awaiting review

## 1. Delivery slices

#94 ships as four independent plans/PRs, in this order:

| Slice | Scope | Depends on |
|---|---|---|
| **1. Slots and scoring** | New / Gem / Classic slots, TMDB keyword discover, scoring in code (taste fit + favourite directors) blended 50/50 with DeepSeek's in-slot rank, DeepSeek picks by ID, degraded batch without DeepSeek, drop stats, badges + score line, and the persistence/polling lessons | — |
| 2. Taste summary — **done (reduced)** | Shipped as a hand-written summary drafted from the diary, hardcoded in the prompt (commit 1a94719). DeepSeek generation and the CLI view/edit/regenerate are dropped for now | 1 |
| 3. Feedback that teaches | Reason chips after Not interested, fading genre penalty, Classic cutoff tightening, "Looks weak" handling (redesign: no rating floor exists, see §3), abandoned / "Bad film" strong penalty, "want it" as positive taste input | 1 |
| 4. Fantasia line-ups — **done (replaced)** | Replaced by a hand-curated local playlist "Fantasia picks" (125 deep cuts from the official `fantasiafest` Letterboxd line-ups, 1996–98 and 2018–26). Films on playlists named in `recommend.want_playlists` count like "Want it" answers: +1 taste input, recommendable, labelled "From <playlist>". No scraping, no yearly import | 1 |

This document details slice 1 (§2–§10) and slice 3 (§11). Slice 4 was replaced by a curated playlist (see the table).

## 2. Lessons from the 2026-12-20 refresh failures (all apply to slice 1)

| # | Lesson | Slice-1 rule |
|---|---|---|
| L1 | 805 excluded titles; the prompt showed only the first 300 alphabetically, so DeepSeek proposed excluded films (7/15 discarded) | Exclusion happens **in code only**. Prompts carry no exclusion list; candidates are filtered before the ranking call, proposals after resolution. |
| L2 | DeepSeek copied `Title (year)` into titles and every pick failed matching | The ranking call returns **candidate IDs**, never titles. Free text survives only in the Gem/Classic proposal call, and those titles are resolved through TMDB search (title + year ±1), keeping the `(year)` strip. |
| L3 | Many picks dropped as "not on subscribed services" or unresolved on JustWatch | Each slot's shortlist sent to DeepSeek is **3× the slot size**; availability is checked down the ranked list until the slot is full. |
| L4 | Excluded picks dropped silently; "no recommendations could be resolved" had no breakdown | Every drop is counted by reason (`excluded`, `unresolved`, `unavailable`, `below_floor`, `duplicate`) and stored in `recommendation_batch.stats` (JSON) and logged once per batch. A failed batch's error names the counts. |
| L5 | Popularity bias visible (Superman, Hunger Games, Pitch Perfect…) | Fame is measured with TMDB `vote_count`; Classic is capped at its slot size, Gem requires `vote_count < fame_votes`. The JustWatch "popular" catalog is **no longer a candidate source** (it is availability-only, #94). |
| L6 | One transaction for a whole batch (~90 Turso round trips) was rolled back as idle | Persist writes items and exclusions with `executemany`, in one short transaction at the end (≈5 round trips). |
| L7 | A failed batch left "shown" exclusions behind | Exclusions are written in the same final transaction as the items, so only an `ok` batch writes them. |
| L8 | `latest()` writes on every poll (stale-batch check) | `latest()` reads only; the stale check runs inside it only when a `running` batch exists, and in `start_refresh`. |

## 3. Slots

| Slot | Default size | Rule (TMDB data) |
|---|---|---|
| **New** | 4 | `release_date` within the last `new_window_years` (2); `vote_count ≥ new_min_votes` (50) |
| **Gem** | 8 | older than the window; `gem_min_votes` (150) `≤ vote_count < fame_votes` (5000) |
| **Classic** | 3 | older than the window; `vote_count ≥ fame_votes` |

- **No rating floor.** TMDB's average rating is never used to filter or rank: the user loves a lot of bad movies, so "quality" comes only from the user's own diary through taste fit (§5). This deliberately departs from #94's "quality floor" requirement (user decision, 2026-12-20).
- The only floor is a minimum vote count, which keeps out near-unknown entries that JustWatch cannot match. A candidate below it is dropped (`below_floor`).
- TMDB discover queries sort by `popularity.desc`, never by `vote_average`.
- A slot that cannot fill takes the next best candidates from the other slots (by final score), so the batch reaches `batch_size` when enough candidates exist. A leftover keeps its own badge.
- Sizes, `fame_votes`, floors and the window are `[recommend]` config keys; `batch_size` becomes the sum of slot sizes. `llm_share` and `surprise_share` are removed (replaced by slots).

## 4. Candidate sources

| Source | Feeds | Notes |
|---|---|---|
| TMDB recommendations of seed films (existing `build_pool` seeds: 4.5★+ diary films) | all slots | kept |
| TMDB discover by favourite people (directors ×2, cast ×1 from seeds, plus configured favourite directors) | all slots | min votes lowered to `new_min_votes` for the New window query |
| **TMDB keyword discover** (new) | all slots | top 15 keywords by weighted frequency across 4★+ diary films; `discover/movie?with_keywords=<id>&sort_by=popularity.desc&vote_count.gte=<gem_min_votes>`, plus one recent-window query per keyword for New |
| DeepSeek proposals (call 1) | Gem, Classic only | ~20 titles; resolved through TMDB search, classified by the slot rules |

JustWatch is called only on the ranked shortlist, to check availability (L3, L5).

## 5. Scoring

For each candidate, using cached TMDB metadata (§6):

- **Taste fit** (0–100): diary-derived weights. For each diary film with metadata, `w = (rating − 3.0) + 0.5·liked` (unrated liked films count as `w = 1.0`). Each feature (director, top-5 cast, keyword, decade) accumulates the mean `w` of films containing it. A candidate's raw fit = 0.4·max director weight + 0.2·mean of its top-3 cast weights + 0.3·mean of its top-5 keyword weights + 0.1·decade weight (missing parts count 0). Raw fit is min–max normalized across the candidate set to 0–100.
- **Favourite director boost**: +15 when a director is in `favourite_directors` (config; default Tarantino, Scorsese, Lynch, Carpenter, Joel Coen, Ethan Coen, De Palma, Lana Wachowski, Lilly Wachowski, Paul Thomas Anderson), applied after normalization, clamped to 100.
- **Code score** = taste fit + boost (clamped).
- **DeepSeek rank score**: call 2 ranks each slot's shortlist; rank `r` of `n` maps to `100·(1 − (r−1)/(n−1))` (100 when n = 1). Candidates DeepSeek omits get 0.
- **Final score** = 0.5·code score + 0.5·rank score, rounded to 0.1. Without DeepSeek (degraded), final = code score.
- Saved per item: `slot`, `taste_score`, `director_boost`, `llm_rank_score`, `score`, `vote_count`. TMDB's `vote_average` is cached in `tmdb_meta` (§6) for display only.

## 6. TMDB metadata cache

New table `tmdb_meta` keyed by `tmdb_id`: `directors` (JSON `[[id,name]]`), `cast` (top 5), `keywords` (JSON `[[id,name]]`), `genres`, `release_date`, `vote_average`, `vote_count`, `fetched_at`. `Tmdb.details` gains `append_to_response=keywords` and returns `keywords`, `release_date`, `vote_average`, `vote_count`. Rows older than 30 days are refetched. Diary films are filled lazily (only missing or stale rows) during a refresh, with concurrent TMDB calls (8 workers).

## 7. Pipeline

1. Exclusions (in code, L1).
2. Diary weights from `tmdb_meta` (fill missing).
3. Candidates: seeds, people, keywords (§4); fetch metadata for each; drop excluded; classify slot; drop below floor.
4. DeepSeek call 1 (proposals for Gem/Classic): taste profile in, `{"proposals":[{"title","year","reason"}]}` out. Resolve via TMDB search, then metadata, exclusion, slot, floor as in step 3. Failure → degraded mode with note.
5. Code score for all candidates; shortlist top `3 × slot size` per slot.
6. DeepSeek call 2 (rank): per slot, list `id. Title (year) — director — keywords`; reply `{"ranking":{"new":[{"id":int,"reason":str}],"gem":[...],"classic":[...]}}`. Unknown IDs are ignored. Failure → degraded mode with note; reasons fall back to a code-built line ("Directed by X · keywords a, b").
7. Final score; walk each slot by final score, check JustWatch availability on subscribed services, until the slot is full; then fill short slots from leftovers.
8. If zero picks → batch `failed` with the drop counts in the error. Else persist (L6, L7) with stats.

## 8. Data model changes (schema version 2)

- `recommendation_item` gains `slot TEXT CHECK (slot IN ('new','gem','classic'))`, `taste_score REAL`, `director_boost REAL`, `llm_rank_score REAL`, `vote_average REAL`, `vote_count INTEGER`. `source` keeps its CHECK; v2 writes `tmdb`, `llm` or `both` (proposal also present in TMDB sources).
- `recommendation_batch` gains `stats TEXT` (JSON drop counts and per-slot fill).
- New table `tmdb_meta` (§6).
- Migration: `migrate_v2` adds the columns with `ALTER TABLE … ADD COLUMN` when `schema_version < 2`, then sets version 2. Old items have NULL slot and render without a badge.

## 9. API and UI

- `GET /api/recommendations` items gain `slot`, `taste_score`, `director_boost`, `llm_rank_score`, `vote_average`, `vote_count`; the batch gains `stats`.
- Recommended tab: one list sorted by score; each card shows a `New` / `Gem` / `Classic` badge (rendered as the card tag) and a score line: `87 · taste 74 · AI 100 · ★7.8`. The AI part is DeepSeek's in-slot rank score (0–100); it is omitted in degraded batches; `+fav` appears when the director boost applied.

## 10. Testing (slice 1)

- Unit: slot classification at each boundary; taste-fit weights and normalization; boost; final blend and degraded path; shortlist size; fill of short slots from leftovers; drop counting; ranking parse ignoring unknown IDs; proposal `(year)` strip and TMDB resolution.
- Persistence: one `executemany` transaction; failed batch writes no exclusions; `latest()` issues no write without a running batch.
- Migration: v1 database upgraded in place keeps old items.
- API: new fields present.
- Real run (acceptance, #94 "Done when"): a refresh on the real database gives about 4/8/3 with badges and score lines; a forced DeepSeek failure still gives a batch with a note.

## 11. Slice 3: Feedback that teaches

Scope: reason chips after **Not interested**, a fading genre penalty for **Not my genre**, abandoned films as a strong negative, **Want it** films as positive input and candidates. Out of scope: Classic-cutoff tightening on "Already know it", any learning from "Looks weak", #29's "Bad film" answer (it reuses the abandoned path once #29 ships).

### 11.1 Answers and their effect

| Answer | Stored as | Effect on later batches |
|---|---|---|
| Not interested, no reason | `dismissed` | Excluded for good (unchanged) |
| Already know it | `dismissed`, reason `known` | Excluded for good |
| Not my genre | `dismissed`, reason `genre` | Excluded for good, plus a genre penalty fading over 60 days (§11.2) |
| Not in the mood | switched to `not_seen` | Same as Maybe later: 30-day cooldown |
| Looks weak | `dismissed`, reason `weak` | Excluded for good; stored for later metrics only |
| Abandoned (seen sessions, diary tag `abandoned`) | unchanged | Taste weight **−3**, regardless of its rating |
| Want it (seen sessions) | unchanged | Taste weight **+1**; no longer excluded; when picked, its reason starts with "On your Want list" |

### 11.2 Genre penalty

- Source: `recommendation_item` rows with feedback `dismissed`, reason `genre`, and a feedback date in the last 60 days. Genres come from the film's cached TMDB metadata (`tmdb_meta.genres`).
- Each answer spreads one point evenly over that film's genres (Comedy + Romance gives 0.5 each).
- Each point fades linearly: full on day 0, zero on day 60. Answers stack.
- A candidate's penalty is `min(40, 20 × Σ current penalty of its genres)` points, subtracted from the code score (taste fit) before the shortlist, so it shapes what DeepSeek ranks.
- Saved per item as `genre_penalty` and shown in the score line (e.g. `−12 genre`).

### 11.3 Taste weights

- `taste._w`: abandoned films weigh −3 whatever their rating; the rule rating − 3 (+0.5 if liked) is unchanged otherwise.
- Want-it films join the diary films used for weights, at +1 (like an unrated liked film), using their cached TMDB metadata.
- `excluded_keys` stops excluding Want-it films. A Want-it film already in the diary or marked seen stays excluded through those rules.

### 11.4 API and app

- `POST /api/recommendations/{id}/reason` with `{"reason": "known" | "genre" | "mood" | "weak"}`. Accepted only when the item's feedback is `dismissed`, otherwise 409. `mood` sets feedback to `not_seen` and the exclusion to the 30-day cooldown; the others store the reason. A later call replaces the reason.
- The existing feedback endpoint is unchanged.
- Recommended tab: **Not interested** still removes the card at once. A strip then shows at the top for about 6 seconds: *Why? Already know it · Not my genre · Not in the mood · Looks weak*. Tapping sends the reason; ignoring it leaves the film dismissed without a reason.

### 11.5 Data model (schema version 5)

- `recommendation_item.feedback_reason TEXT CHECK (feedback_reason IN ('known', 'genre', 'weak'))`, nullable (`reason` already holds DeepSeek's text).
- `recommendation_item.genre_penalty REAL`, nullable (null on items from earlier batches).
- `director_boost` stays as a column (always 0 since commit 1a94719) so old batches keep their score parts.

### 11.6 Testing

- Unit: fading at day 0 / 30 / 60; split across genres; stacking and the −40 cap; abandoned −3 even when rated; Want-it not excluded and labelled; penalty applied before the shortlist.
- API: each reason; `mood` moves the item to Maybe later; reason on a non-dismissed item gives 409; a second reason replaces the first.
- Migration: v4 database upgraded in place keeps existing items.
- Runtime: the strip in the Android emulator (`emulator.ps1 -Apk` with a local build); a real refresh after a "Not my genre" shows the penalty in the score line.
