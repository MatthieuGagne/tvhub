# One Watchlist (#110) — design

## Goal

A single tvhub playlist, `Watchlist`, is the general "to watch" list. The tvhub DB is
the golden source; the Letterboxd watchlist mirrors it.

## Current state

- Playlists: `Watchlist` (id 1, `letterboxd`, 0 entries), `À voir` (id 2, `letterboxd`,
  119 entries, 2 already watched), `From seen sessions` (id 6, `local`, 2 entries).
- Seen-session `want` answers append to `WANT_PLAYLIST = "From seen sessions"`
  (`src/tvhub/seen_session.py`).
- `playlist.remove_when_watched` exists in the schema and is unused.
- Letterboxd writes cover the diary only (`src/tvhub/lbsync.py`). The live Letterboxd
  watchlist of the signed-in user is empty (checked 2026-12-20 with `lbd live watchlist`).
- Schema is at version 1; there is no sequential migration loop yet.

## 1. Migration to schema v2

Runs once, inside `init_schema`, when the stored version is 1:

1. Find the playlist named `Watchlist`; create it if missing.
2. Append to it, after its existing entries, the entries of `À voir` in `position`
   order, then the entries of `From seen sessions` in `position` order. A film already
   in `Watchlist` is skipped (first occurrence wins). Positions are renumbered
   contiguously.
3. Skip films that are watched: present in `diary_entry` (not `deleted`), in
   `seen_film`, or with a `seen_session_answer` of `seen`.
4. Delete `À voir` and `From seen sessions` and their entries.
5. Set `Watchlist` to `source = 'local'`, `source_url = NULL`,
   `remove_when_watched = 1`.
6. Write schema version 2.

`init_schema` gains a sequential version loop (v0 → v1 → v2) so later migrations follow
the same path. Re-running on a v2 database changes nothing. A fresh database gets the
v2 schema and an empty `Watchlist` playlist with `remove_when_watched = 1`.

## 2. Seen sessions

`WANT_PLAYLIST` becomes `Watchlist`. Candidate exclusion keeps working through it.

## 3. Remove when watched

When a film becomes watched, it is removed from every playlist with
`remove_when_watched = 1`. A film becomes watched when:

- a diary entry is created for it (app or Letterboxd origin), or
- a seen-session answer of `seen` is recorded for it.

`vague`, `abandoned`, `not_seen` and `want` do not count. Removal is a normal playlist
removal, so the mirror below propagates it to Letterboxd.

## 4. Mirror to Letterboxd

Part of the existing Letterboxd sync (`LetterboxdSync`), so it runs only where
`letterboxd_sync` is enabled (the PC), after the diary drain.

1. Read the live watchlist: `lbd live watchlist --format json` (all pages) → set of
   Letterboxd slugs. If the read fails, the mirror stops and pushes nothing.
2. Desired set: slugs of the films in `Watchlist`. A film without `letterboxd_slug` gets
   one through the existing TMDB → slug lookup, saved on the film. If the lookup fails,
   the film stays in tvhub and is reported as unsynced.
3. Push `lbd web watchlist add <slug>` for desired − live, and
   `lbd web watchlist remove <slug>` for live − desired.
4. Each call is independent: a failure is recorded in the sync result and the next sync
   retries it, because the difference is recomputed every time. No queue table.

The `Letterboxd` wrapper gains `watchlist()`, `watchlist_add(slug)` and
`watchlist_remove(slug)`; the sync result and `letterboxd status` report added,
removed and failed counts.

Consequence: films added to the watchlist directly on Letterboxd are removed at the
next sync. Films to watch are added through tvhub only.

## Out of scope

- Search, filter and sort inside playlists (#84).
- Playlist create, rename and delete UI (#3).
- Visible sync status on the PC (#32).

## Testing

pytest, with a fake `lbd` runner for anything touching Letterboxd:

- Migration: merge order, deduplication, watched films skipped, old playlists deleted,
  `Watchlist` flags set, idempotent re-run, fresh database shape matches a migrated one.
- Seen session: `want` adds to `Watchlist`; `seen` removes from it.
- Diary: creating an entry removes the film from `Watchlist`; playlists without
  `remove_when_watched` are untouched.
- Mirror: adds missing films, removes extra ones, a failed read pushes nothing, one
  failed call does not stop the others, a film without a slug gets looked up or is
  reported unsynced.
