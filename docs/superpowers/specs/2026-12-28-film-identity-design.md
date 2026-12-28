# Film identity in one module (#209)

## Problem
Code that finds or creates a film and attaches its external ids is copied across `core.resolve_ref`, `Hub.answer_seen`, `playback._resolve`, `lbsync._slug`, `backfill.backfill_tmdb` and `core.film`. The paths react differently when an id is already taken:

- `_fill_refs` logs a warning and skips the id.
- `set_film_slug` returns a bool.
- `set_film_tmdb_id` has no guard, so a race raises `IntegrityError`.
- `set_justwatch_match` can overwrite a non-empty `justwatch_id` on the same row, and `film()` then shows an id it never saved.

## Rule
- **Reuse:** a lookup returns the row that shares any supplied external id. Ids are checked in priority order: `tmdb_id`, then `letterboxd_slug`, then `justwatch_id`.
- **Attach:** an id is written only when the row's column is empty and no other row owns that value. It never overwrites and never steals. Each refusal is returned to the caller, which decides what to do.

## Module `src/tvhub/identity.py`
- `Conflict(column: str, value, owner_id: int | None)`: `owner_id` is the film that already owns the value. It is `None` when this row already holds a different value.
- `attach(conn, film_id, *, tmdb_id=None, letterboxd_slug=None, justwatch_id=None) -> list[Conflict]`: applies the attach rule. An id the row already holds with the same value is a no-op, not a conflict. Each write is a guarded `UPDATE`, so a concurrent writer causes a `Conflict` instead of an `IntegrityError`.
- `find_or_create(conn, *, title, year, tmdb_id=None, letterboxd_slug=None, justwatch_id=None, poster_url=None) -> int`: looks up by priority order and on a match calls `attach` with the remaining ids. Each `Conflict` is logged as a warning, which is today's behaviour. With no match it inserts a stub row (`fetched_at = STUB_FETCHED_AT`); if the insert loses a race it looks up again. Moved here from `library.find_or_create_film`.
- `resolve_tmdb(conn, tmdb, tmdb_id, *, now, title=None, year=None, justwatch_id=None) -> int`: returns the row for `tmdb_id` if one exists. Otherwise it calls `tmdb.details`:
  - `TmdbNotFound`: always raised.
  - Any other `TmdbError`: raised when `title` is `None`; otherwise a stub row is created from the hints.
  - Success: `find_or_create` (passing `justwatch_id` as a hint), then `library.update_film_details`.

TMDB is passed in as an argument; tests use `tests/stub_tmdb.py`.

## Callers
| Caller | Change |
|---|---|
| `core.resolve_ref` | The `tmdb:` branch calls `identity.resolve_tmdb`. Numeric refs and the rejection of other refs stay the same. |
| `Hub.answer_seen` | Calls `resolve_tmdb` with no hints (it has no candidate title or year) and reads the title back, so its behaviour is unchanged: a TMDB outage still raises. |
| `core.film` | Saves the JustWatch match through `attach`. If there is a conflict, the returned `justwatch_id` stays what the database holds. |
| `lbsync._slug` | `attach(letterboxd_slug=...)`; a conflict raises `NotOnLetterboxd("... already linked to another tvhub film")`. |
| `backfill.backfill_tmdb` | Keeps the dry-run `claimed` check. When applying, it calls `attach(tmdb_id=...)` and records a conflict in `result.conflicts` with the `owner_id`. |
| `playback._resolve` | `identity.find_or_create`. |
| `recommend.link_resolved_film` / `_film_for` | Out of scope until #187. They keep calling the moved `find_or_create`, and `set_justwatch_match` is replaced by `attach`. |

Removed from `library`: `find_or_create_film`, `_fill_refs`, `set_film_slug`, `set_film_tmdb_id`, `set_justwatch_match`. Every caller migrates, including test fixtures; there are no aliases.

## Tests
New `tests/test_identity.py` runs the real paths with `StubTmdb`:
- `resolve_ref` with a hint whose JustWatch id belongs to another row: the TMDB row is returned, the id stays with its owner, and a warning is logged.
- `resolve_ref` falls back to the hints during an outage; `answer_seen` still raises when TMDB is down.
- `lbsync` with a slug already on another film: the entry fails and nothing is posted (the existing test is kept).
- `backfill` apply where the TMDB id was taken after the dry run: the conflict is reported and no `IntegrityError` is raised.
- `film()` when the JustWatch match is owned by another film: the database and the returned dict agree, and nothing is overwritten.
- A row holding a different `justwatch_id` is not overwritten.

The direct `find_or_create_film` conflict tests in `tests/test_lookup.py` move to this file and go through these paths.

## Out of scope
The reco v3 files (#187), and any schema change. The three `UNIQUE` columns stay as they are.
