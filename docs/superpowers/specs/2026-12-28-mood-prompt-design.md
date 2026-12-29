# Mood prompt — design (#194)

Part of epic #187; refines §5 of `2026-12-27-reco-engine-v3-design.md`. Depends on #190 (neighbours) and
#192 (learned ranker), both merged.

## Goal

"Set a mood" on Recommended ("horror like *Land of the Dead*", "classic 50s movies"). DeepSeek parses the
prompt; candidates come from the parse; the taste ranker still ranks them. The mood shows as a chip until
cleared, or for one set only. Too-narrow moods loosen and say so on the chip.

**Done when:** both example prompts produce sets that match the prompt and the user's taste; clearing returns
to the normal feed instantly.

## 1. State and API

### Storage (schema v20 → v21)

- `recommendation_mood` — at most one row: `prompt`, `once`, `parsed_json`, `loosened_json` (list of labels),
  `status` (`parsing` | `filling` | `ok` | `error`), `error`, `created_at`.
- `recommendation_pool.pool` — `normal` | `mood`, existing rows default `normal`.
- `recommendation_batch.mood` — nullable prompt the batch was surfaced under.

### API

- `POST /api/recommendations/mood {prompt, once}`: delete any active mood row and the `mood` pool; return
  unanswered cards to the normal pool (as Refresh does); insert the row with `status=parsing`; start the
  background task; respond `202` with the mood state.
- `DELETE /api/recommendations/mood`: delete the row and the `mood` pool; surface the next set from the
  normal pool. No external calls, so it returns immediately.
- `GET /api/recommendations` gains `mood: {prompt, once, parsed, loosened, status, error} | null`. While the
  mood status is `parsing` or `filling`, the response status is `running`, so the existing frontend poll
  covers it.
- Just one set: when every item of a mood batch has feedback, the feedback handler clears the mood; the next
  read serves the normal pool.
- A cleared or replaced mood is gone; re-setting the same prompt runs a fresh refill.

## 2. Parse, retrieval, ranking, loosening

### Parse — new module `src/tvhub/reco/mood.py`

`parse(client, prompt) -> MoodQuery`: one `DeepSeekClient.complete_json` call returning
`anchors[]` (titles), `genres[]`, `keywords[]`, `era {from, to}`, optional `runtime`, `country`,
`popularity`, and `vibe` (a short phrase).

- Anchors resolve through TMDB search, reusing the `tmdb_miss` cache; unresolved anchors are dropped.
- Genres map to TMDB genre ids; unknown names are dropped. Keywords resolve to TMDB keyword ids.
- Validated into a dataclass. Malformed output, or a parse with no anchors, genres, keywords, era or vibe,
  sets `status=error` ("couldn't understand that mood").

### Retrieval — `_refill(mode="mood")`

- Anchors replace rotated taste seeds for crowd/content neighbours and TMDB `/recommendations`.
- Genres, keywords, era, runtime and country become TMDB discover parameters (3 pages; sorted by vote count
  when `popularity` is `classic`).
- `_propose` is fed the prompt and the parse instead of the taste profile.
- Profile seeds, loved films and diary keywords do not contribute.

### Hard filters

Checked against `tmdb_meta`: at least one parsed genre (a multi-genre parse means any of them, #239); year
within era; runtime and country when given; when keywords were parsed, at least one keyword must match.
Genres and keywords also steer TMDB discover, ORed (`|`); every discover variant carries the country and
runtime. Country and language words go to `country`, never `keywords`. Normal exclusions
and availability (JustWatch budget) apply.

### Ranking

`score = 0.7 × fit + 0.3 × mood_fit`

- `fit`: learned ranker, 0–100 (v2 fallback when no ranker is active).
- `mood_fit`: 100 × mean of (max cosine of the film to any anchor, cosine of the film to the vibe text), using
  the existing `FastEmbedder`; terms without input are omitted; 0 when there are no anchors and no vibe.
- `sets.select` (MMR, quotas) applies unchanged. `_rank` writes reasons with the mood added to its context.
- Weights are constants, tuned on the two example prompts during live acceptance.

### Loosening

When fewer films survive the filters than one set needs, relax the next constraint and re-filter the same
candidates (no refetch), in order:

1. vibe — dropped from mood-fit;
2. keywords — the keyword-match requirement is dropped;
3. era — widened by ±5 years.

Each step appends a label to `loosened` (e.g. "widened to 1945–64"). If nothing survives after all three,
`status=error` ("nothing available for that mood") and the normal feed is untouched.

### Feedback

Feedback under a mood counts toward taste as usual; the mood itself is not stored as a preference.

## 3. Frontend

`frontend/src/lib/Recommended.svelte`, `frontend/src/lib/api.ts`:

- Row above the cards: "Set a mood" button opens an inline field with a Keep / Just one set toggle (default
  Keep). Submit calls `api.setMood(prompt, once)` and reuses `waitUntilDone`.
- Chip: `Mood: <prompt> ✕`, with "· finding films…" while building, the error text on failure, and the
  loosened labels when present. Tapping expands the parsed constraints (anchors, genres, era, vibe).
- ✕ calls `api.clearMood()` and renders the response immediately.
- `RecommendationsResponse.mood` type; `recommendedCache` is cleared on set and clear.

## 4. Errors

| Case | Behaviour |
|---|---|
| DeepSeek unavailable or parse malformed/empty | Mood `error` on the chip; feed untouched |
| No candidates survive after loosening | Mood `error` on the chip; feed untouched |
| Mood replaced mid-refill | The old task finds its row gone and discards its results |

## 5. Testing

- Unit (pytest, DeepSeek and TMDB stubbed): parse validation (malformed, empty); hard filters; loosening order
  and labels; score blend; Just one set clears after full feedback; clear serves the normal pool without
  external calls; replacing a mood mid-refill discards stale results.
- API: POST, DELETE, and GET mood state; parse error leaves the feed untouched.
- Frontend: `npm run check`.
- Live acceptance: deploy, run `pwsh frontend/scripts/emulator.ps1`, set both example prompts, confirm each set
  matches its prompt with sensible fit; ✕ restores the normal feed instantly; Just one set clears after the
  set is answered.
