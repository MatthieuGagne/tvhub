# Letterboxd Export Import Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One-time import of a Letterboxd export ZIP into playlists and the diary, with playlists viewable/playable and a read-only diary screen.

**Architecture:** A pure `importer` module parses the ZIP and resolves film slugs; `library` writes the resulting plan in one transaction with a lock row; `Hub` exposes import/playlists/diary; FastAPI routes upload and read them; Svelte adds Playlists and Diary views over existing lookup/play.

**Tech Stack:** Python 3.13, FastAPI, SQLite, httpx, pytest; Svelte 5, TypeScript, Vite.

**Spec:** `docs/superpowers/specs/2026-12-16-letterboxd-import-design.md`

## Global Constraints

- One-time import: after `import_run` row exists, any further import returns 409; no sync back.
- All-or-nothing transaction; lock row written last.
- Film stubs use `fetched_at = "1970-01-01T00:00:00+00:00"`; existing film rows are never overwritten by import.
- Playlist order: Watchlist first, then list files sorted by name; entries in Position order; first duplicate wins.
- Ignore `deleted/`, `orphaned/`, `likes/`, `comments.csv`.
- No network in tests (inject slug resolver).

---

### Task 1: Data model (playlist, playlist_entry, import_run)

**Files:**
- Modify: `src/tvhub/db.py`
- Test: `tests/test_db.py`

- [ ] Add the three tables from the spec to `SCHEMA`.
- [ ] Test: connect creates `playlist`, `playlist_entry`, `import_run`; second `import_run` insert with id=1 fails.

### Task 2: Importer module

**Files:**
- Create: `src/tvhub/importer.py`
- Create: `tests/test_importer.py`

**Interfaces:**
- `ExportFormatError(ValueError)`, `ExportNetworkError(Exception)`
- `FilmStub(slug, title, year)`, `PlaylistPlan(name, description, source_url, slugs)`, `DiaryPlan(slug, watched_date, rating, liked, rewatch, review_text, tags, letterboxd_url)`, `ImportPlan(films, playlists, diary)`
- `slug_from_location(location: str) -> str | None`
- `resolve_slug(uri: str) -> str` (HTTP 302, no follow; boxd.it only; direct `/film/<slug>/` parsed directly)
- `parse_export(data: bytes, resolver: Callable[[str], str] = resolve_slug) -> ImportPlan`

- [ ] Tests: synthetic ZIP with profile, watchlist, two lists, diary, reviews, ratings, watched (incl. watched-only with rating, duplicate film in list, user-prefixed redirect); assert plan contents, merge, order, dedupe, ignored folders; bad ZIP / missing CSV / unresolvable URI raise typed errors.
- [ ] Implement minimal importer.

### Task 3: Library writes and queries

**Files:**
- Modify: `src/tvhub/library.py`
- Test: `tests/test_library.py`

**Interfaces:**
- `ensure_film(conn, slug, title, year) -> int` (insert stub `ON CONFLICT DO NOTHING`)
- `import_status(conn) -> sqlite3.Row | None`
- `write_import(conn, plan: ImportPlan, filename: str, now: str) -> None`
- `list_playlists(conn) -> list[sqlite3.Row]` (id, name, description, source, source_url, imported_at, remove_when_watched, film_count, poster_url of first positioned film with poster)
- `get_playlist(conn, playlist_id)`, `playlist_entries(conn, playlist_id)`, `list_diary(conn)`

- [ ] Tests: write_import writes playlists/entries/diary/lock; ensure_film keeps existing fetched film; ordering; rollback leaves nothing.

### Task 4: Hub + API

**Files:**
- Modify: `src/tvhub/core.py`, `src/tvhub/api.py`, `pyproject.toml` (add `python-multipart`)
- Test: `tests/test_api.py`

**Interfaces:**
- `Hub.__init__(..., slug_resolver: Callable[[str], str] | None = None)`
- `Hub.import_status() -> dict`, `Hub.import_export(data: bytes, filename: str) -> dict`, `Hub.playlists() -> list[dict]`, `Hub.playlist(playlist_id: int) -> dict`, `Hub.diary() -> list[dict]`
- Routes: `GET /api/import/status`, `POST /api/import` (multipart `file`), `GET /api/playlists`, `GET /api/playlists/{id}`, `GET /api/diary`
- Errors: `ExportNetworkError` → 502 `letterboxd_error`; `ExportFormatError`/bad ZIP → 400 `bad_request`; already imported → 409 `conflict`; unknown playlist → 404.

- [ ] Tests via TestClient with stub resolver: upload succeeds, status flips, second upload 409, bad ZIP 400 leaves status unimported, network resolver failure 502 leaves status unimported, playlists/diary shapes.

### Task 5: Frontend Playlists and Diary views

**Files:**
- Modify: `frontend/src/lib/api.ts`, `frontend/src/App.svelte`
- Create: `frontend/src/lib/Playlists.svelte`, `frontend/src/lib/Diary.svelte`

- [ ] api.ts: types `PlaylistSummary`, `PlaylistDetail`, `DiaryEntry`, `ImportStatus`; `upload` helper; methods `importStatus`, `importExport`, `playlists`, `playlist`, `diary`; error messages for new codes.
- [ ] App.svelte: nav tabs Playlists / Diary / Lookup (default Playlists); `onplay(slug)` switches to Lookup and runs lookup; existing lookup/prompt/log UI kept.
- [ ] Playlists.svelte: import file input while not imported; playlist list; playlist detail with back button and tappable films calling `onplay`.
- [ ] Diary.svelte: read-only newest-first list.
- [ ] Verify `npm run check` and `npm run build`.

### Task 6: Final verification

- [ ] Run full pytest from worktree with worktree source on `PYTHONPATH`.
- [ ] `npm run check && npm run build`.
- [ ] Import the real export ZIP against a temp DB using a stub-free run of `parse_export` (network slug resolution) to confirm the real file parses and all URIs resolve.
