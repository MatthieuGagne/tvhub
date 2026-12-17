# Letterboxd export import — design

Date: 2026-12-16
Status: approved in brainstorming
Issue: #2 "One-time import from the Letterboxd export ZIP"
Parent spec: `docs/superpowers/specs/2026-12-16-tvhub-design.md` §3, §6

## Goal

One-time import of a Letterboxd export ZIP into tvhub. Lists and watchlist become
playlists; diary, reviews, ratings and watched history become `diary_entry` rows. The
import runs once: afterwards the tvhub DB is the sole source for playlists (no sync back,
no re-import). Playlists are viewable and playable from; editing playlists is issue #3.

## Scope

In:
- Upload the export ZIP and run the import once.
- `playlist` / `playlist_entry` tables (spec §3) and a one-time import lock.
- Lists → playlists, watchlist → "Watchlist" playlist.
- Diary + watched history → `diary_entry` (one table, rows carry whatever fields exist).
- Playlists screen (browse, open, tap a film to play it).
- Read-only Diary screen, newest first.

Out:
- Playlist editing (reorder, add/remove, notes, `remove_when_watched` toggle) — issue #3.
- Diary sync, pending/failed flags, log form changes — issue #11.
- Importing `deleted/`, `orphaned/`, `likes/`, `comments.csv`.

## Export facts (verified against the user's 2026-12-17 export)

- ZIP root: `profile.csv`, `watched.csv`, `ratings.csv`, `diary.csv`, `reviews.csv`,
  `watchlist.csv`; `lists/*.csv`; ignored folders `deleted/`, `orphaned/`, `likes/`.
- `lists/<name>.csv`: first line `Letterboxd list export v7`, a metadata header
  `Date,Name,Tags,URL,Description` + one row, blank line, then
  `Position,Name,Year,URL,Description` + film rows.
- Film rows carry `boxd.it` short URIs, not slugs. `boxd.it/<code>` answers 302 to
  `https://letterboxd.com/film/<slug>/` for films and
  `https://letterboxd.com/<user>/film/<slug>/` for diary entries.
- `lbd load <zip>` crashes on this export (`json.dumps` TypeError in `normalize_csv_row`),
  so tvhub does not use it for import.

## Decisions

- **Parse the ZIP in tvhub** with stdlib `zipfile` + `csv`. No dependency on `lbd load`.
- **Slug resolution:** one HTTP request per unique `boxd.it` URI (no redirect follow),
  slug extracted from `Location` with `/film/([a-z0-9-]+)/`; concurrent with a small
  thread pool. Unresolvable URI aborts the import.
- **Film rows are stubs** (slug, title, year; `fetched_at` sentinel) so the existing
  `film_detail` staleness path fetches poster/runtime/director/TMDB/JustWatch lazily on
  first open. Import does no `lbd` or JustWatch calls.
- **All-or-nothing:** the whole import is one SQLite transaction; the lock row is written
  last. Any failure rolls back and leaves the lock unset, so the user can retry.
- **Lazy play metadata:** playing from a playlist uses the existing flow — tap film →
  `GET /api/films?ref=<slug>` → current Play UI. No new play endpoint.

## Data model (`src/tvhub/db.py`)

```sql
CREATE TABLE IF NOT EXISTS playlist (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT,
    source TEXT NOT NULL CHECK (source IN ('local', 'letterboxd')),
    source_url TEXT,
    imported_at TEXT,
    remove_when_watched INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS playlist_entry (
    playlist_id INTEGER NOT NULL REFERENCES playlist(id),
    film_id INTEGER NOT NULL REFERENCES film(id),
    position INTEGER NOT NULL,
    added_at TEXT NOT NULL,
    note TEXT,
    PRIMARY KEY (playlist_id, film_id)
);
CREATE TABLE IF NOT EXISTS import_run (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    imported_at TEXT NOT NULL,
    filename TEXT
);
```

- `import_run` having a row is the one-time lock.
- Film stubs use `fetched_at = '1970-01-01T00:00:00+00:00'`, which `Hub._is_stale`
  treats as stale.

## Import rules

- **Diary entries:** one `diary_entry` per diary log row, keyed by its `letterboxd_url`.
  Fields: `watched_date` = *Watched Date* if present else *Date*; `rating` from the diary
  row; `review_text`, `tags`, `rewatch` merged from the matching `reviews.csv` row
  (matched by Letterboxd URI). `origin='letterboxd'`, `post_state='posted'`,
  `liked=0`.
- **Watched history:** every `watched.csv` film with no diary row for that film (matched
  by resolved slug) creates one `diary_entry`: `watched_date = Date`, `rating` from
  `ratings.csv` if present, no review, `origin='letterboxd'`, `post_state='posted'`.
- **Ratings:** used only to fill the rating of watched-only entries. Diary ratings come
  from the diary row.
- **Watchlist:** `watchlist.csv` rows (in file order) → playlist name `Watchlist`,
  `source='letterboxd'`, `source_url='https://letterboxd.com/<username>/watchlist/'`
  (username from `profile.csv`, `source_url` NULL if absent), created even when empty.
- **Lists:** each `lists/*.csv` → playlist with header Name, Description, URL as
  `source_url`; entries in `Position` order. Ordering of playlists: Watchlist first, then
  list files sorted by name.
- Duplicate films within one playlist keep the first occurrence.
- The ZIP is processed from the uploaded bytes; nothing is written to disk outside the DB.

## Core and API

- `importer.py`: pure parsing + slug resolution + row planning; returns an
  `ImportPlan` (films, playlists, entries, diary rows) or raises a typed error.
- `library.py`: `import_plan(conn, plan, now)` writes the plan and the lock in the
  caller's transaction; query helpers `list_playlists`, `get_playlist`,
  `playlist_entries`, `list_diary`, `import_status`.
- `Hub.import_export(data: bytes, filename: str) -> dict` (summary counts + playlists +
  diary count); raises `Conflict` when locked.
- Routes:
  - `GET /api/import/status` → `{imported, imported_at}`
  - `POST /api/import` (multipart `file`) → summary; 409 when already imported; 400 on
    malformed ZIP / missing files / bad CSV; 502 when Letterboxd is unreachable.
  - `GET /api/playlists` → list with id, name, description, film_count, poster_urls
  - `GET /api/playlists/{id}` → `{playlist, entries: [{position, film}]}`
  - `GET /api/diary` → entries newest first with film title/slug/poster
- Error mapping: malformed import input → 400 `bad_request`; already imported → 409
  `conflict`; slug resolution network failure → 502 `letterboxd_error`.

## UI

- Navigation switches among: **Playlists**, **Diary**, **Lookup** (existing screen).
- Playlists screen: import control (file input + button) only while
  `GET /api/import/status` reports not imported; otherwise the list of playlists with
  name and film count. Tapping a playlist opens its films (poster, title, year); tapping
  a film opens the existing film detail/play view.
- Diary screen: read-only list, newest first: date, title, year, rating, review excerpt.
- New components `lib/Playlists.svelte`, `lib/Diary.svelte` keep `App.svelte` small.

## Error handling

| Failure | Behavior |
|---|---|
| ZIP unreadable / missing required CSVs / bad CSV header | 400, message names the file; nothing written |
| Unresolvable `boxd.it` URI | 502 after abort; nothing written; lock stays unset |
| Letterboxd unreachable during slug resolution | 502; nothing written; lock stays unset |
| POST when already imported | 409 |
| Network/DB failure mid-write | transaction rollback; lock unset |

## Testing

- Unit (pytest) with synthetic ZIP fixtures: list header/film parsing; watchlist;
  diary + reviews + watched merge into a single table; watched-only rating pickup;
  slug extraction for both redirect shapes; duplicate film suppression; order preserved.
- Core/API: import writes rows and lock; status flips; second POST returns 409; failure
  rolls back and leaves lock unset; playlists and diary endpoints return expected shapes;
  stub resolver injected so no network in tests.
- Frontend: `npm run check` and build; manual use against the real export ZIP.
