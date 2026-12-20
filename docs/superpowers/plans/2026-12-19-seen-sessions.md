# Seen sessions (#93) Implementation Plan

> **For agentic workers:** Use subagent-driven-development or executing-plans to implement this plan task by task. Steps use checkbox (`- [ ]`) syntax.

**Goal:** An omp project skill, `seen-session`, that rates already-seen films 15 at a time through two new `tvhub films` CLI commands, so famous seen films stop being recommended and the diary gets the low ratings it lacks.

**Architecture:** The CLI does all data work: `seen-candidates` builds a candidate list from the existing TMDB pool code (or a themed TMDB discover) minus everything already known, and `answer` writes one answer (diary entry dated today, seen mark, or session record, plus the "From seen sessions" playlist). Diary entries keep a required date and go through the existing `lbd log --date` sync. The skill only calls the CLI and shows `ask` forms.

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
2. **Seen answers are dated today.** Checked live 2026-12-19: Letterboxd rejects a log entry with neither a review nor a diary date (HTTP 400 "Log entries must have a review or a diary date, or both"). The user accepted today's date, so there are no undated entries, no schema change and no new sync path. A dated entry with no rating (abandoned) is accepted.

## File map

| File | Change |
|---|---|
| `src/tvhub/db.py` | New `seen_session_answer` table in `SCHEMA` |
| `src/tvhub/library.py` | `seen_session_*` helpers; `local_playlist_id(name)`; `excluded_keys` also excludes session answers |
| `src/tvhub/tmdb.py` | `discover(...)`, `search_person(name)`, `GENRES` map; `TmdbMovie.genre_ids` |
| `src/tvhub/seen_session.py` (new) | `candidates(...)` and `answer(...)`: the logic behind the two commands |
| `src/tvhub/cli/films.py` | `seen-candidates`, `answer` subcommands (JSON out) |
| `.omp/skills/seen-session/SKILL.md` (new) | The skill |
| `tests/stub_tmdb.py`, `tests/test_seen_session.py` (new), `tests/test_tmdb.py` | Tests |

---

### Task 1: Session answers and the "From seen sessions" playlist

**Files:** `db.py` (`SCHEMA`), `library.py`, new `seen_session.py` (`answer`), tests `test_seen_session.py`.

**Interfaces — Produces:**
- Table `seen_session_answer (film_id INTEGER PRIMARY KEY REFERENCES film(id), status TEXT NOT NULL CHECK (status IN ('seen', 'abandoned', 'vague', 'not_seen', 'want')), answered_at TEXT NOT NULL)` (in `SCHEMA`, so existing databases get it on connect).
- `library.record_session_answer(conn, film_id, status, now)` (upsert), `library.local_playlist_id(conn, name) -> int` (find a `source = 'local'` playlist by name or create it).
- `seen_session.answer(conn, tmdb, tmdb_id, status, *, rating=None, review=None, liked=False, now) -> dict` with `status` in `seen | abandoned | vague | not_seen | want`; returns `{"film_id", "title", "status", "diary_entry_id" | None}`.

- [ ] **Failing tests** (`test_seen_session.py`, `StubTmdb` with a film 101 "Casino"), one per answer:
  - `seen` with rating 4.5, review, liked → one diary entry dated `now`'s date, `lb_sync_state = 'pending'`, origin `app`; answer recorded.
  - `abandoned` without rating → diary entry dated today with tags `abandoned`, rating NULL.
  - `seen` without a rating → rejected (`ValueError`), nothing written.
  - `vague` → `seen_film` row (source `session`), no diary entry.
  - `not_seen` → only the answer row.
  - `want` → answer row + entry in a local playlist "From seen sessions"; a second `want` reuses the same playlist.
  - The film row gets title, year and poster from `tmdb.details` (find-or-create by TMDB id, as `core.resolve_ref("tmdb:…")` does).
- [ ] **Implement** in `library.py` and `seen_session.py`; the diary entry uses `LogRequest(watched_date=now.date(), ...)` and `library.add_diary_entry(..., origin="app")`.
- [ ] **Run** `uv run pytest -q tests/test_seen_session.py`.
- [ ] **Commit** `feat(seen-session): record answers (#93)`.

### Task 2: Candidates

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

### Task 3: CLI commands

**Files:** `cli/films.py`, tests `test_seen_session.py` (CLI via `tvhub.cli.main([...])` with a temp config).

- `tvhub films seen-candidates [--genre G] [--decade YYYY] [--person NAME] [--limit 50]` → JSON array on stdout.
- `tvhub films answer TMDB_ID {seen,abandoned,vague,not_seen,want} [--rating R] [--review TEXT] [--like]` → JSON object on stdout. Errors (unknown status, seen without rating, unknown genre) print `error: …` and exit 1 through the existing `EXPECTED_ERRORS` path.
- [ ] Failing test: `main(["--config", cfg, "films", "answer", "101", "want"])` prints JSON naming the playlist; `seen-candidates --limit 2` prints a 2-item JSON array.
- [ ] Implement, run, commit `feat(cli): films seen-candidates and answer (#93)`.

### Task 4: The skill

**Files:** `.omp/skills/seen-session/SKILL.md`.

Content: trigger ("seen session", "rate films I've seen", optional theme); steps:
1. Map an optional theme to `--genre/--decade/--person`; run `tvhub films seen-candidates ...` (`uv run tvhub ...` from the repo root).
2. Pick 15 varied films (decades, genres, directors) from the JSON.
3. Three `ask` forms of 5 films; per film a radio group with the six answers, a rating `<select>` (0.5–5), a review `<textarea>`, a Liked checkbox.
4. After each form, run `tvhub films answer` per answered film (Skip → nothing; Seen requires a rating: re-ask that film if missing).
5. End with the summary line (`8 seen (avg 4.1), 3 want, 2 not seen, 2 skipped`).
Rules: never read the database, config or credentials; never run `lbd` directly.

- [ ] Commit `feat(skill): seen-session (#93)`.

### Task 5: Real session (acceptance)

- [ ] Run the skill once in omp on the local database (the user answers the forms).
- [ ] Check: answers in the app's Diary (dated today), wanted films in "From seen sessions", and after `tvhub letterboxd sync` the films on Letterboxd (user checks their Letterboxd profile, including the abandoned-without-rating case).
- [ ] Run `seen-candidates` again: none of the answered films come back.
- [ ] Update `docs/backlog.md` (remove #93), open the PR.
