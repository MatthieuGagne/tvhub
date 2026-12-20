---
name: seen-session
description: Use when the user wants a "seen session" or to rate films they've seen (optionally around a theme like a genre, decade, or person) — picks 15 varied unseen candidates, asks for seen/abandoned/vague/not seen/want answers and ratings, reviews and likes, and records them via `tvhub films`.
---

# Seen session

## Overview
Run a "seen session" with the user: pick 15 varied films they have not logged or answered yet, present them in three `ask` forms of 5, record each answer with `tvhub films answer`, and then run the Letterboxd sync so the seen and abandoned diary entries are copied over.

## Rules
- Run every command from the repo root (`C:/Code/tvhub`) with `uv run tvhub ...`.
- Never read the database, `config.toml`, credentials or tokens.
- Never run `lbd` directly.
- The user's liked flag is `--liked`.
- Seen/abandoned entries are dated today and need `uv run tvhub letterboxd sync` to reach Letterboxd; there is no automatic sync for CLI writes.

## Steps

### 1. Get candidates
Map an optional theme from the request to a flag:
- genre → `--genre "<name>"` (e.g. `--genre Horror`)
- decade → `--decade <start year>` (e.g. `--decade 1980` for the 1980s)
- person → `--person "<name>"`
- no theme → no filter flags

```bash
uv run tvhub films seen-candidates [--genre G] [--decade YYYY] [--person NAME] --limit 50
```
The command prints a JSON array of `{tmdb_id, title, year, director, genres}`. If a genre is unknown it prints `error: ...` listing the valid genres — correct it or ask the user. If an `error:` says no person was found on TMDB, or the command prints an empty `[]`, tell the user and ask for another theme or run without one. If the request names a theme that does not map to one of the three flags, tell the user which filters exist.

### 2. Pick 15 varied films
Choose 15 films from the JSON, balancing decades, genres and directors (do not just take the first 15). Keep their `tmdb_id`, title, year and director.

### 3. Ask in three forms of 5
Run three `ask` calls, 5 films each. The `ask` tool renders ONE HTML `<form>`; use no `<script>`, `<style>` or buttons.

Per film, inside a `<fieldset>` whose `<legend>` is `Title (year) — director`:
- Radio group `name="answer_<tmdb_id>"` with the six values `seen`, `abandoned`, `vague`, `not_seen`, `want`, `skip`; `skip` is `checked` by default. (An automatic "Other" free-text option is added — if the user uses it, treat the text as a review note or re-ask that film.)
- Rating `<select name="rating_<tmdb_id>">` with an empty option plus `0.5`, `1`, `1.5`, `2`, `2.5`, `3`, `3.5`, `4`, `4.5`, `5` (step 0.5). Required for `seen`.
- Review `<textarea name="review_<tmdb_id>"></textarea>`.
- A lone `<input type="checkbox" name="liked_<tmdb_id>">` (liked).

Compact example form for one film:
```html
<form>
  <fieldset>
    <legend>Jaws (1975) — Steven Spielberg</legend>
    <label><input type="radio" name="answer_578" value="seen"> Seen</label>
    <label><input type="radio" name="answer_578" value="abandoned"> Seen, stopped / hated it</label>
    <label><input type="radio" name="answer_578" value="vague"> Seen, don't remember well</label>
    <label><input type="radio" name="answer_578" value="not_seen"> Not seen</label>
    <label><input type="radio" name="answer_578" value="want"> Not seen, want it</label>
    <label><input type="radio" name="answer_578" value="skip" checked> Skip</label>
    Rating:
    <select name="rating_578">
      <option value=""></option>
      <option value="0.5">0.5</option>
      <option value="1">1</option>
      <option value="1.5">1.5</option>
      <option value="2">2</option>
      <option value="2.5">2.5</option>
      <option value="3">3</option>
      <option value="3.5">3.5</option>
      <option value="4">4</option>
      <option value="4.5">4.5</option>
      <option value="5">5</option>
    </select>
    Review: <textarea name="review_578"></textarea>
    <label><input type="checkbox" name="liked_578"> Liked</label>
  </fieldset>
</form>
```

### 4. Record each answer
The form returns JSON `{name: value}`, e.g. `{"answer_578": "seen", "rating_578": "4", "review_578": "Great", "liked_578": "true"}`. For each film:
- `skip` (Skip) → make no call.
- `seen` (Seen) → `uv run tvhub films answer <tmdb_id> seen --rating <R> [--review "<TEXT>"] [--liked]`. A rating is required: if `rating_<tmdb_id>` is empty, re-ask that film (a small `ask` form or follow-up question) before recording.
- `abandoned` (Seen, stopped / hated it) → `uv run tvhub films answer <tmdb_id> abandoned [--rating <R>] [--review "<TEXT>"] [--liked]` (rating optional).
- `vague` (Seen, don't remember well) → `uv run tvhub films answer <tmdb_id> vague`.
- `not_seen` (Not seen) → `uv run tvhub films answer <tmdb_id> not_seen`.
- `want` (Not seen, want it) → `uv run tvhub films answer <tmdb_id> want` (added to a playlist).
- If the answer came back via "Other" text, treat it as a review note (attach to that film's selected answer) or re-ask the film.

Ratings must be 0.5–5.0 in steps of 0.5. Pass `--review` only when non-empty, `--liked` only when the checkbox was checked. Each command prints a JSON object; on an error, report it and retry that film once with corrected input.

### 4b. Sync to Letterboxd
`tvhub films answer` only leaves seen/abandoned diary entries pending; the sync does not run automatically for CLI writes. After recording each form's answers (and once more before the summary if anything was recorded since the last sync), run:
```bash
uv run tvhub letterboxd sync
```
It prints a line like `copied N, failed M`. Report the result to the user, including any failures (do not hide them). This is tvhub's own sync command — still never run `lbd` directly.

### 5. Summarise
After all three forms, end with a single summary line in this form:

`8 seen (avg 4.1), 3 want, 2 not seen, 2 skipped`

`seen` is the count of `seen` answers and the average of their ratings (one decimal place). Include `abandoned` and `vague` counts if any were recorded, in the same style (e.g. `1 abandoned, 1 vague`). Mention the Letterboxd sync result (copied/failed counts) from step 4b.
