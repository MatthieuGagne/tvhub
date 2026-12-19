# Seen sessions (#93) Implementation Plan

> **For agentic workers:** Use subagent-driven-development or executing-plans to implement this plan task by task. Steps use checkbox (`- [ ]`) syntax.

**Goal:** An omp project skill, `seen-session`, that rates already-seen films 15 at a time through two new `tvhub films` CLI commands, so famous seen films stop being recommended and the diary gets the low ratings it lacks.

**Architecture:** The CLI does all data work: `seen-candidates` builds a candidate list from the existing TMDB pool code (or a themed TMDB discover) minus everything already known, and `answer` writes one answer (undated diary entry, seen mark, or session record, plus the "From seen sessions" playlist). Diary entries may now have no watch date; Letterboxd sync sends those with `lbd watched` (no `--date`). The skill only calls the CLI and shows `ask` forms.

**Tech Stack:** Python 3 / argparse / sqlite (libsql replica), TMDB v3 API, `lbd` (letterboxd-cli), omp skill (`.omp/skills/seen-session/SKILL.md`).

**Spec:** GitHub issue #93.

## Global Constraints

- The skill never reads the database or credentials; everything goes through `tvhub films ...`.
- Six answers: Seen · Seen, stopped / hated it · Seen, don't remember well · Not seen · Not seen, want it · Skip.
- Forms: 3 `ask` forms of 5 films; answers saved after each form.
- Playlist name: **From seen sessions** (local, created on first use).
- Abandoned entries carry the tag `abandoned`.
- A film answered in one session never shows up in a later one (Skip excepted).

## Decisions (confirm before executing)

1. **Theme as flags, not free text.** `--genre horror --decade 1980 --person "David Lynch"` instead of `--theme "80s horror"`. The skill turns the user's theme into flags. Free text would need a parser for genres, decades and names; flags map 1:1 to TMDB `discover`.
2. **Undated diary entries sort last** in the Diary (SQLite sorts NULL dates after dated ones with `DESC`). No UI change beyond rendering without a date, which already works (`metaLine` drops nulls).
3. **`lbd watched` without `--date`:** checked in the letterboxd-cli source (`cli.py` `build_log_entry_payload`): without a date no `diaryDetails` is sent, so no diary entry dated today is created; rating, review, like and tags are sent. Not verifiable without a live call: whether Letterboxd marks a film watched when the payload has no rating, review or like (an abandoned film answered without a rating). The real session in Task 6 checks it.

## File map

| File | Change |
|---|---|
| `src/tvhub/db.py` | Schema v2: `diary_entry.watched_date` nullable (table rebuild), new `seen_session_answer` table |
| `src/tvhub/models.py` | `LogRequest.watched_date: date \| None` |
| `src/tvhub/library.py` | `add/update_diary_entry` accept no date; `seen_session_*` helpers; `local_playlist_id(name)`; `excluded_keys` also excludes session answers |
| `src/tvhub/letterboxd.py` | `Letterboxd.log` → `lbd watched` when undated |
| `src/tvhub/lbsync.py` | `request_from_row` passes a null date through |
| `src/tvhub/tmdb.py` | `discover(...)`, `search_person(name)`, `GENRES` map; `TmdbMovie.genre_ids` |
| `src/tvhub/seen_session.py` (new) | `candidates(...)` and `answer(...)`: the logic behind the two commands |
| `src/tvhub/cli/films.py` | `seen-candidates`, `answer` subcommands (JSON out) |
| `frontend/src/lib/api.ts` | `DiaryEntry.watched_date: string \| null` |
| `.omp/skills/seen-session/SKILL.md` (new) | The skill |
| `tests/stub_tmdb.py`, `tests/test_seen_session.py` (new), `tests/test_db.py`, `tests/test_migration.py`, `tests/test_letterboxd.py`, `tests/test_lbsync.py` | Tests |

---

### Task 1: Undated diary entries (schema v2 + Letterboxd sync)

**Files:** `db.py`, `models.py`, `library.py`, `lbsync.py`, `letterboxd.py`, `frontend/src/lib/api.ts`; tests `test_migration.py`, `test_letterboxd.py`, `test_lbsync.py`, `test_db.py`.

**Interfaces — Produces:** `LogRequest(watched_date: date | None, ...)`; `library.add_diary_entry(conn, film_id, req, origin)` storing NULL when undated; `Letterboxd.log(slug, req)` building `["watched", url, ...]` (no `--date`) when `req.watched_date is None`.

- [ ] **Failing tests:**
  - `test_letterboxd.py`: `Letterboxd.log("the-thing", LogRequest(watched_date=None, rating=4.0, tags=("abandoned",), liked=True))` runs `["watched", film_url("the-thing"), "--rating", "4", "--tags", "abandoned", "--like"]`; the dated case keeps `["log", url, "--date", ...]` unchanged.
  - `test_lbsync.py`: an undated pending entry syncs through `lbd watched` and ends `synced`.
  - `test_migration.py`: a v1 database (diary with rows, a `play_session` row referencing a diary entry) migrates to v2: same diary ids and values, `watched_date` accepts NULL, `schema_version = 2`, `PRAGMA foreign_key_check` empty. Running `init_schema` twice is a no-op.
  - `test_db.py`: inserting a diary entry with `watched_date = NULL` succeeds on a fresh database.
- [ ] **Implement:**
  - `db.py`: `SCHEMA_VERSION = 2`; fresh `SCHEMA` has `watched_date TEXT` (nullable). `migrate_v2(conn)`: with `PRAGMA foreign_keys = OFF` (outside the transaction, as `migrate_v1` does), create `diary_entry_new` with the nullable column, `INSERT INTO diary_entry_new SELECT * FROM diary_entry`, drop, rename, recreate its indexes, `UPDATE schema_version SET version = 2`, then `PRAGMA foreign_key_check` (raise `MigrationError` on problems, like v1). `init_schema` calls it when `schema_version` is 1.
  - `models.py`: `watched_date: date | None`.
  - `library.add_diary_entry` / `update_diary_entry`: `req.watched_date.isoformat() if req.watched_date else None`.
  - `lbsync.request_from_row`: `date.fromisoformat(row["watched_date"]) if row["watched_date"] else None`.
  - `letterboxd.Letterboxd.log`: `args = ["watched", url] if req.watched_date is None else ["log", url, "--date", req.watched_date.isoformat()]`; rest unchanged (`--rewatch` only when dated: Letterboxd's rewatch flag lives in `diaryDetails`).
  - `api.ts`: `watched_date: string | null` on `DiaryEntry`; `npm run check` stays green.
- [ ] **Run** `uv run pytest -q tests/test_migration.py tests/test_db.py tests/test_letterboxd.py tests/test_lbsync.py` and `npm run check` (frontend). Then the whole Python suite once, since `LogRequest` is used widely.
- [ ] **Commit** `feat(diary): entries without a watch date, synced with lbd watched (#93)`.

### Task 2: Session answers and the "From seen sessions" playlist

**Files:** `db.py` (`SCHEMA`), `library.py`, new `seen_session.py` (`answer`), tests `test_seen_session.py`.

**Interfaces — Produces:**
- Table `seen_session_answer (film_id INTEGER PRIMARY KEY REFERENCES film(id), status TEXT NOT NULL CHECK (status IN ('seen', 'abandoned', 'vague', 'not_seen', 'want')), answered_at TEXT NOT NULL)` (in `SCHEMA`, so existing databases get it on connect).
- `library.record_session_answer(conn, film_id, status, now)` (upsert), `library.local_playlist_id(conn, name) -> int` (find a `source = 'local'` playlist by name or create it).
- `seen_session.answer(conn, tmdb, tmdb_id, status, *, rating=None, review=None, liked=False, now) -> dict` with `status` in `seen | abandoned | vague | not_seen | want`; returns `{"film_id", "title", "status", "diary_entry_id" | None}`.

- [ ] **Failing tests** (`test_seen_session.py`, `StubTmdb` with a film 101 "Casino"), one per answer:
  - `seen` with rating 4.5, review, liked → one undated diary entry, `lb_sync_state = 'pending'`, origin `app`; answer recorded.
  - `abandoned` without rating → undated diary entry with tags `abandoned`, rating NULL.
  - `seen` without a rating → rejected (`ValueError`), nothing written.
  - `vague` → `seen_film` row (source `session`), no diary entry.
  - `not_seen` → only the answer row.
  - `want` → answer row + entry in a local playlist "From seen sessions"; a second `want` reuses the same playlist.
  - The film row gets title, year and poster from `tmdb.details` (find-or-create by TMDB id, as `core.resolve_ref("tmdb:…")` does).
- [ ] **Implement** in `library.py` and `seen_session.py`; the diary entry uses `LogRequest(watched_date=None, ...)` and `library.add_diary_entry(..., origin="app")`.
- [ ] **Run** `uv run pytest -q tests/test_seen_session.py`.
- [ ] **Commit** `feat(seen-session): record answers (#93)`.

### Task 3: Candidates

**Files:** `tmdb.py`, `tests/stub_tmdb.py`, `library.py` (`excluded_keys`), `seen_session.py` (`candidates`), tests `test_seen_session.py`, `test_tmdb.py`.

**Interfaces — Produces:**
- `Tmdb.discover(*, genre_id=None, year_from=None, year_to=None, person_id=None, min_votes=1000, page=1) -> list[TmdbMovie]` (`/discover/movie`, `sort_by=vote_count.desc`), `Tmdb.search_person(name) -> int | None`, `GENRES: dict[str, int]` (TMDB's fixed movie genre list, lower-case names).
- `seen_session.candidates(conn, tmdb, *, genre=None, decade=None, person=None, limit=50, now) -> list[dict]`, each `{"tmdb_id", "title", "year", "director", "genres"}`.

- [ ] **Failing tests:**
  - Excludes films in the diary, in `seen_film`, with any session answer, and in the "From seen sessions" playlist; returns at most `limit`.
  - No theme → built from `pools.build_pool` with `library.seed_films`; with `genre="horror", decade=1980` → `tmdb.discover(genre_id=27, year_from=1980, year_to=1989, ...)`; with `person="David Lynch"` → `search_person` then `discover(person_id=...)`.
  - Unknown genre → `ValueError` listing the valid names.
  - `test_tmdb.py`: `discover` builds the expected query string.
- [ ] **Implement:** `library.excluded_keys` adds `UNION SELECT film_id FROM seen_session_answer` (also keeps answered films out of Recommended, which is the point of the issue). `candidates` fetches `tmdb.details` for the kept films to fill `director` and `genres`.
- [ ] **Run** `uv run pytest -q tests/test_seen_session.py tests/test_tmdb.py tests/test_recommend.py tests/test_pools.py`.
- [ ] **Commit** `feat(seen-session): candidate list (#93)`.

### Task 4: CLI commands

**Files:** `cli/films.py`, tests `test_seen_session.py` (CLI via `tvhub.cli.main([...])` with a temp config).

- `tvhub films seen-candidates [--genre G] [--decade YYYY] [--person NAME] [--limit 50]` → JSON array on stdout.
- `tvhub films answer TMDB_ID {seen,abandoned,vague,not_seen,want} [--rating R] [--review TEXT] [--like]` → JSON object on stdout. Errors (unknown status, seen without rating, unknown genre) print `error: …` and exit 1 through the existing `EXPECTED_ERRORS` path.
- [ ] Failing test: `main(["--config", cfg, "films", "answer", "101", "want"])` prints JSON naming the playlist; `seen-candidates --limit 2` prints a 2-item JSON array.
- [ ] Implement, run, commit `feat(cli): films seen-candidates and answer (#93)`.

### Task 5: The skill

**Files:** `.omp/skills/seen-session/SKILL.md`.

Content: trigger ("seen session", "rate films I've seen", optional theme); steps:
1. Map an optional theme to `--genre/--decade/--person`; run `tvhub films seen-candidates ...` (`uv run tvhub ...` from the repo root).
2. Pick 15 varied films (decades, genres, directors) from the JSON.
3. Three `ask` forms of 5 films; per film a radio group with the six answers, a rating `<select>` (0.5–5), a review `<textarea>`, a Liked checkbox.
4. After each form, run `tvhub films answer` per answered film (Skip → nothing; Seen requires a rating: re-ask that film if missing).
5. End with the summary line (`8 seen (avg 4.1), 3 want, 2 not seen, 2 skipped`).
Rules: never read the database, config or credentials; never run `lbd` directly.

- [ ] Commit `feat(skill): seen-session (#93)`.

### Task 6: Real session (acceptance)

- [ ] Run the skill once in omp on the local database (the user answers the forms).
- [ ] Check: answers in the app's Diary (undated, at the bottom), wanted films in "From seen sessions", and after `tvhub letterboxd sync` the films on Letterboxd **without** a diary date (user checks their Letterboxd profile; includes the abandoned-without-rating case from Decision 3).
- [ ] Run `seen-candidates` again: none of the answered films come back.
- [ ] Update `docs/backlog.md` (remove #93), open the PR.
