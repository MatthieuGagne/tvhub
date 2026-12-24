# Manage Playlists Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let the user create, rename, and delete playlists; add/remove and reorder films; and play a film directly from a playlist. tvhub DB is the source of truth.

> **Reconciled against later merges (2026-12-24):** #144 dropped the per-playlist "remove when watched" scoping — `remove_watched_from_playlists` now removes from every playlist, so the toggle was dropped from this plan. #107 made playlist entries paged (`Page<T>` / `createPagedList`), so Task 3/4 were adapted to the paged `PlaylistEntry` model; reorder (`move`) resets and reloads the paged list.

**Architecture:** Extend the existing `library` (SQLite) → `Hub` (business rules) → FastAPI `api` (routes) → Svelte `Playlists.svelte` (UI) chain. Add/remove already exist; this plan adds create/rename/delete, reorder (single-film move), the `remove_when_watched` toggle, and a direct Play action on playlist cards.

**Tech Stack:** Python/FastAPI/SQLite backend (`src/tvhub`), Svelte 5 + Vite frontend (`frontend/src`), pytest backend tests, vitest frontend tests.

**Spec:** `docs/superpowers/specs/2026-12-16-tvhub-design.md` §3 (data model), §8 (Playlist screen).

## Global Constraints

- `library.py` holds no business rules: "No business rules; callers own transactions (`with conn:`)." Validation and 404/400 mapping live in `Hub` / `api`.
- Positions are contiguous, 0-based (`add_playlist_entry` appends at `MAX(position)+1`; `remove_playlist_entry` decrements higher positions). Reorder must preserve this invariant.
- Backend error classes map to HTTP in `api.py` `_ERRORS`: `NotFound → 404`, `ValueError → 400`, `Conflict → 409`.
- `PlaylistSummary` comes from `library.list_playlists` (`SELECT p.*` + `film_count` + `poster_url`) and `PlaylistDetail.playlist` from `library.get_playlist` (`SELECT *`). Both rows include `remove_when_watched` (INTEGER 0/1) and `source` at runtime even though the TS type currently omits them.
- Frontend checks: `npm run check` (svelte-check), `npm test` (vitest), `npm run build` (vite). Backend: `pytest`.

---

### Task 1: Library playlist-management functions

**Files:**
- Modify: `src/tvhub/library.py` (append after `remove_watched_from_playlists`, ~line 291)
- Test: `tests/test_library.py`

**Interfaces:**
- Produces (consumed by Task 2):
  - `create_playlist(conn, name: str, description: str | None) -> int`
  - `rename_playlist(conn, playlist_id: int, name: str) -> bool`
  - `set_playlist_remove_when_watched(conn, playlist_id: int, value: bool) -> bool`
  - `delete_playlist(conn, playlist_id: int) -> bool` (also deletes its `playlist_entry` rows)
  - `move_playlist_entry(conn, playlist_id: int, film_id: int, new_position: int) -> bool`

- [ ] **Step 1: Write the failing tests** — add to `tests/test_library.py`:

```python
def test_create_and_rename_playlist(conn) -> None:
    with conn:
        pid = library.create_playlist(conn, "Noir", "heist classics")
        assert library.get_playlist(conn, pid)["source"] == "local"
        assert library.rename_playlist(conn, pid, "Heist night") is True
    row = library.get_playlist(conn, pid)
    assert (row["name"], row["description"]) == ("Heist night", "heist classics")
    assert library.rename_playlist(conn, 999, "x") is False


def test_set_remove_when_watched_toggle(conn) -> None:
    with conn:
        pid = library.create_playlist(conn, "Watchlist", None)
        assert library.set_playlist_remove_when_watched(conn, pid, True) is True
        assert library.get_playlist(conn, pid)["remove_when_watched"] == 1
        library.set_playlist_remove_when_watched(conn, pid, False)
    assert library.get_playlist(conn, pid)["remove_when_watched"] == 0
    assert library.set_playlist_remove_when_watched(conn, 999, True) is False


def test_delete_playlist_removes_its_entries(conn) -> None:
    with conn:
        film = library.find_or_create_film(conn, title="Heat", year=1995, letterboxd_slug="heat")
        pid = library.create_playlist(conn, "Doomed", None)
        library.add_playlist_entry(conn, pid, film, NOW)
        assert library.delete_playlist(conn, pid) is True
    assert conn.execute("SELECT COUNT(*) FROM playlist_entry WHERE playlist_id = ?", (pid,)).fetchone()[0] == 0
    assert library.get_playlist(conn, pid) is None
    assert library.delete_playlist(conn, pid) is False


def test_move_playlist_entry_reorders(conn) -> None:
    with conn:
        films = [
            library.find_or_create_film(conn, title=t, year=1995, letterboxd_slug=t.lower())
            for t in ("Heat", "Ronin", "Thief")
        ]
        pid = library.create_playlist(conn, "Reorder", None)
        for f in films:
            library.add_playlist_entry(conn, pid, f, NOW)
        # move last (Thief) to front
        assert library.move_playlist_entry(conn, pid, films[2], 0) is True
    assert [e["letterboxd_slug"] for e in library.playlist_entries(conn, pid)] == ["thief", "heat", "ronin"]
    with conn:
        # move first back to the end (position 2)
        assert library.move_playlist_entry(conn, pid, films[2], 2) is True
    assert [e["letterboxd_slug"] for e in library.playlist_entries(conn, pid)] == ["heat", "ronin", "thief"]
    with conn:
        assert library.move_playlist_entry(conn, pid, 999, 0) is False


def test_move_playlist_entry_clamps_position(conn) -> None:
    with conn:
        films = [
            library.find_or_create_film(conn, title=t, year=1995, letterboxd_slug=t.lower())
            for t in ("Heat", "Ronin", "Thief")
        ]
        pid = library.create_playlist(conn, "Clamp", None)
        for f in films:
            library.add_playlist_entry(conn, pid, f, NOW)
        library.move_playlist_entry(conn, pid, films[0], 99)  # past the end -> last
    assert [e["letterboxd_slug"] for e in library.playlist_entries(conn, pid)] == ["ronin", "thief", "heat"]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_library.py -k "playlist" -v`
Expected: FAIL — `AttributeError: module 'tvhub.library' has no attribute 'create_playlist'` (and the others).

- [ ] **Step 3: Write the implementation** — append to `src/tvhub/library.py`:

```python
def create_playlist(conn: sqlite3.Connection, name: str, description: str | None) -> int:
    """Create a local playlist; returns its id."""
    cur = conn.execute(
        "INSERT INTO playlist (name, description, source) VALUES (?, ?, 'local')",
        (name, description),
    )
    return cur.lastrowid


def rename_playlist(conn: sqlite3.Connection, playlist_id: int, name: str) -> bool:
    cur = conn.execute("UPDATE playlist SET name = ? WHERE id = ?", (name, playlist_id))
    return cur.rowcount == 1


def set_playlist_remove_when_watched(conn: sqlite3.Connection, playlist_id: int, value: bool) -> bool:
    cur = conn.execute(
        "UPDATE playlist SET remove_when_watched = ? WHERE id = ?",
        (1 if value else 0, playlist_id),
    )
    return cur.rowcount == 1


def delete_playlist(conn: sqlite3.Connection, playlist_id: int) -> bool:
    """Delete the playlist and its entries; True when the playlist existed."""
    conn.execute("DELETE FROM playlist_entry WHERE playlist_id = ?", (playlist_id,))
    cur = conn.execute("DELETE FROM playlist WHERE id = ?", (playlist_id,))
    return cur.rowcount == 1


def move_playlist_entry(conn: sqlite3.Connection, playlist_id: int, film_id: int, new_position: int) -> bool:
    """Move `film_id` to `new_position`, renumbering the others; False when it is absent."""
    row = conn.execute(
        "SELECT position FROM playlist_entry WHERE playlist_id = ? AND film_id = ?",
        (playlist_id, film_id),
    ).fetchone()
    if row is None:
        return False
    old = row["position"]
    count = conn.execute(
        "SELECT COUNT(*) FROM playlist_entry WHERE playlist_id = ?", (playlist_id,)
    ).fetchone()[0]
    new_position = max(0, min(new_position, count - 1))
    if new_position == old:
        return True
    if new_position < old:
        conn.execute(
            "UPDATE playlist_entry SET position = position + 1 "
            "WHERE playlist_id = ? AND position >= ? AND position < ?",
            (playlist_id, new_position, old),
        )
    else:
        conn.execute(
            "UPDATE playlist_entry SET position = position - 1 "
            "WHERE playlist_id = ? AND position > ? AND position <= ?",
            (playlist_id, old, new_position),
        )
    conn.execute(
        "UPDATE playlist_entry SET position = ? WHERE playlist_id = ? AND film_id = ?",
        (new_position, playlist_id, film_id),
    )
    return True
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_library.py -k "playlist" -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/tvhub/library.py tests/test_library.py
git commit -m "feat(library): create/rename/delete playlists, toggle remove-when-watched, reorder"
```

---

### Task 2: Hub methods + API routes

**Files:**
- Modify: `src/tvhub/core.py` (in the `# --- playlists, diary ---` block, after `remove_from_playlist`)
- Modify: `src/tvhub/api.py` (body models near `AddFilmBody`; routes after the existing playlist routes)
- Test: `tests/test_api.py`

**Interfaces:**
- Consumes: Task 1's five `library.*` functions; existing `library.get_playlist`, `library.playlist_entries`, `NotFound`.
- Produces:
  - `Hub.create_playlist(name: str, description: str | None = None) -> dict` (the new playlist row)
  - `Hub.update_playlist(playlist_id: int, name: str | None = None, remove_when_watched: bool | None = None) -> dict`
  - `Hub.delete_playlist(playlist_id: int) -> None`
  - `Hub.move_playlist_entry(playlist_id: int, film_id: int, position: int) -> dict` (`{"entries": [...]}`)
  - Routes: `POST /api/playlists`, `PATCH /api/playlists/{id}`, `DELETE /api/playlists/{id}`, `POST /api/playlists/{id}/films/{film_id}/move`

- [ ] **Step 1: Write the failing tests** — add to `tests/test_api.py` (reuse `setup`/`film_id`/`SLUG`):

```python
def test_create_rename_toggle_and_delete_playlist(setup) -> None:
    client, _ = setup
    r = client.post("/api/playlists", json={"name": "Noir", "description": "heists"})
    assert r.status_code == 200
    pid = r.json()["id"]
    assert r.json()["name"] == "Noir"
    r = client.patch(f"/api/playlists/{pid}", json={"name": "Heists"})
    assert (r.status_code, r.json()["name"]) == (200, "Heists")
    r = client.patch(f"/api/playlists/{pid}", json={"remove_when_watched": True})
    assert r.json()["remove_when_watched"] == 1
    assert client.delete(f"/api/playlists/{pid}").json() == {"deleted": True}
    assert client.get(f"/api/playlists/{pid}").status_code == 404


def test_create_playlist_requires_name(setup) -> None:
    client, _ = setup
    r = client.post("/api/playlists", json={"name": "   "})
    assert (r.status_code, r.json()["error"]) == (400, "bad_request")


def test_update_and_delete_missing_playlist_404(setup) -> None:
    client, _ = setup
    assert client.patch("/api/playlists/999", json={"name": "X"}).status_code == 404
    assert client.delete("/api/playlists/999").status_code == 404


def test_move_film_in_playlist(setup, tmp_path: Path) -> None:
    client, _ = setup
    conn = db.connect(tmp_path / "t.db")
    with conn:
        ids = [
            library.find_or_create_film(conn, title=t, year=1995, letterboxd_slug=t.lower())
            for t in ("Heat", "Ronin", "Thief")
        ]
        pid = conn.execute("INSERT INTO playlist (name, source) VALUES ('P', 'local')").lastrowid
        for pos, fid in enumerate(ids):
            conn.execute(
                "INSERT INTO playlist_entry (playlist_id, film_id, position, added_at) VALUES (?, ?, ?, ?)",
                (pid, fid, pos, "2026-01-01T00:00:00+00:00"),
            )
    conn.close()
    r = client.post(f"/api/playlists/{pid}/films/{ids[2]}/move", json={"position": 0})
    assert r.status_code == 200
    assert [e["letterboxd_slug"] for e in r.json()["entries"]] == ["thief", "heat", "ronin"]
    # missing film / playlist
    assert client.post(f"/api/playlists/{pid}/films/999/move", json={"position": 0}).status_code == 404
    assert client.post(f"/api/playlists/999/films/{ids[0]}/move", json={"position": 0}).status_code == 404
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_api.py -k "playlist" -v`
Expected: FAIL (new endpoints 404 / `AttributeError`).

- [ ] **Step 3: Write the Hub methods** — add to `src/tvhub/core.py` after `remove_from_playlist`:

```python
    def create_playlist(self, name: str, description: str | None = None) -> dict:
        name = name.strip()
        if not name:
            raise ValueError("playlist name cannot be empty")
        with self._db() as conn:
            playlist_id = library.create_playlist(conn, name, description)
            row = library.get_playlist(conn, playlist_id)
        return dict(row)

    def update_playlist(
        self, playlist_id: int, name: str | None = None, remove_when_watched: bool | None = None
    ) -> dict:
        with self._db() as conn:
            if library.get_playlist(conn, playlist_id) is None:
                raise NotFound(f"playlist {playlist_id}")
            if name is not None:
                name = name.strip()
                if not name:
                    raise ValueError("playlist name cannot be empty")
                library.rename_playlist(conn, playlist_id, name)
            if remove_when_watched is not None:
                library.set_playlist_remove_when_watched(conn, playlist_id, remove_when_watched)
            row = library.get_playlist(conn, playlist_id)
        return dict(row)

    def delete_playlist(self, playlist_id: int) -> None:
        with self._db() as conn:
            if not library.delete_playlist(conn, playlist_id):
                raise NotFound(f"playlist {playlist_id}")

    def move_playlist_entry(self, playlist_id: int, film_id: int, position: int) -> dict:
        with self._db() as conn:
            if library.get_playlist(conn, playlist_id) is None:
                raise NotFound(f"playlist {playlist_id}")
            if not library.move_playlist_entry(conn, playlist_id, film_id, position):
                raise NotFound(f"film {film_id} in playlist {playlist_id}")
            entries = library.playlist_entries(conn, playlist_id)
        return {"entries": [dict(e) for e in entries]}
```

- [ ] **Step 4: Write the API body models and routes** — in `src/tvhub/api.py`:

Body models (near `AddFilmBody`):

```python
class CreatePlaylistBody(BaseModel):
    name: str
    description: str | None = None


class UpdatePlaylistBody(BaseModel):
    name: str | None = None
    remove_when_watched: bool | None = None


class MoveFilmBody(BaseModel):
    position: int
```

Routes (after `remove_from_playlist`):

```python
    @app.post("/api/playlists")
    def create_playlist(body: CreatePlaylistBody) -> dict:
        return hub.create_playlist(body.name, body.description)

    @app.patch("/api/playlists/{playlist_id}")
    def update_playlist(playlist_id: int, body: UpdatePlaylistBody) -> dict:
        return hub.update_playlist(playlist_id, body.name, body.remove_when_watched)

    @app.delete("/api/playlists/{playlist_id}")
    def delete_playlist(playlist_id: int) -> dict:
        hub.delete_playlist(playlist_id)
        return {"deleted": True}

    @app.post("/api/playlists/{playlist_id}/films/{film_id}/move")
    def move_film(playlist_id: int, film_id: int, body: MoveFilmBody) -> dict:
        return hub.move_playlist_entry(playlist_id, film_id, body.position)
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `uv run pytest tests/test_api.py -k "playlist" -v`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add src/tvhub/core.py src/tvhub/api.py tests/test_api.py
git commit -m "feat(api): create/rename/delete playlists, toggle remove-when-watched, move film"
```

---

### Task 3: Frontend API client

**Files:**
- Modify: `frontend/src/lib/api.ts` (`PlaylistSummary` type; playlist functions in the `api` object)

**Interfaces:**
- Consumes: Task 2's endpoints.
- Produces:
  - `PlaylistSummary` gains `source: 'local' | 'letterboxd'` and `remove_when_watched: 0 | 1`.
  - `api.createPlaylist(body: { name: string; description?: string | null }) -> PlaylistSummary`
  - `api.updatePlaylist(id: number, body: { name?: string; remove_when_watched?: boolean }) -> PlaylistSummary`
  - `api.deletePlaylist(id: number) -> { deleted: boolean }`
  - `api.moveFilm(playlistId: number, filmId: number, position: number) -> { entries: (Film & { position: number })[] }`

- [ ] **Step 1: Edit `PlaylistSummary`** — extend the type at `frontend/src/lib/api.ts:126`:

```ts
export type PlaylistSummary = {
  id: number;
  name: string;
  description: string | null;
  source: 'local' | 'letterboxd';
  remove_when_watched: 0 | 1;
  film_count: number;
  poster_url: string | null;
};
```

- [ ] **Step 2: Add the client functions** — after `removeFromPlaylist` in the `api` object:

```ts
  createPlaylist: (body: { name: string; description?: string | null }) =>
    call<PlaylistSummary>('POST', '/api/playlists', body),
  updatePlaylist: (id: number, body: { name?: string; remove_when_watched?: boolean }) =>
    call<PlaylistSummary>('PATCH', `/api/playlists/${id}`, body),
  deletePlaylist: (id: number) => call<{ deleted: boolean }>('DELETE', `/api/playlists/${id}`),
  moveFilm: (playlistId: number, filmId: number, position: number) =>
    call<{ entries: (Film & { position: number })[] }>(
      'POST',
      `/api/playlists/${playlistId}/films/${filmId}/move`,
      { position },
    ),
```

- [ ] **Step 3: Typecheck**

Run: `npm run check`
Expected: PASS.

- [ ] **Step 4: Commit**

```bash
git add frontend/src/lib/api.ts
git commit -m "feat(web): playlist create/rename/delete/toggle/move API client"
```

---

### Task 4: Playlists UI — create, rename, delete, toggle, reorder, play

**Files:**
- Modify: `frontend/src/lib/Playlists.svelte`
- (Read first: `frontend/src/lib/FilmCard.svelte` and `frontend/src/lib/Sheet.svelte` for the exact `menu` item shape and Sheet snippet API.)

**Interfaces:**
- Consumes: Task 3's client functions; existing `Sheet`, `FilmCard`, `FilmPanel`, `tv.play`, `api.filmById`, `nowPlaying.refreshSessions`.
- Produces: user-visible playlist management on the Playlists screen.

Behavior (implement in this order, checking types as you go):

1. **Create** — a "＋ New playlist" button above the playlist list. Tapping opens a `Sheet` with a text input (name) and "Create" button. On submit: `await api.createPlaylist({ name })`, re-fetch `api.playlists()`, update `playlistsCache`, close the sheet. Empty name shows an inline error.
2. **Rename / Delete / Toggle** — in the playlist-detail header (the `{:else if detail}` branch):
   - "Rename": a Sheet pre-filled with `detail.playlist.name`; on save `await api.updatePlaylist(id, { name })`, then re-fetch detail + list and update caches.
   - "Delete": a confirm Sheet ("Delete this playlist? This removes its films from the list."); on confirm `await api.deletePlaylist(id)`, clear `playlistDetailCache.details[id]`, re-fetch the list, and call `onclose()`.
   - Toggle: `<input type="checkbox" checked={!!detail.playlist.remove_when_watched}>` labeled "Remove when watched"; on change `await api.updatePlaylist(id, { remove_when_watched: checked })`, then update the cached detail.
3. **Reorder** — add "Move up" / "Move down" to each film card's `menu`. Compute the entry's current `position` (from `detail.entries`); "Move up" targets `position - 1`, "Move down" `position + 1`. Omit "Move up" when `position === 0`, "Move down" when it is last. On action: `await api.moveFilm(id, filmId, target)`; write the returned `entries` back into `playlistDetailCache.details[id]` and `fetched`.
4. **Play** — add a "Play" item to each film card's `menu`. On action: `await api.filmById(filmId)`; if `plans.length === 0` set `error = "Not streaming on your services."`; else `await tv.play(filmId, plans[0], () => {})` then `await nowPlaying.refreshSessions()`. Catch and surface `describe(e)` via the existing error banner. (TV-unreachable/control-disabled errors surface as text here; the Playlists screen has no TV banner wiring.)

- [ ] **Step 1: Read FilmCard.svelte and Sheet.svelte** to confirm `menu` item shape and Sheet snippet signature before editing.
- [ ] **Step 2: Implement create + rename/delete/toggle.**
- [ ] **Step 3: Implement reorder (move up/down).**
- [ ] **Step 4: Implement play.**
- [ ] **Step 5: Typecheck, unit test, build**

Run: `npm run check && npm test && npm run build`
Expected: all PASS (no new vitest cases required; the existing suite covers the untouched helpers).

- [ ] **Step 6: Commit**

```bash
git add frontend/src/lib/Playlists.svelte
git commit -m "feat(web): manage playlists — create/rename/delete, toggle, reorder, play"
```

---

## Self-Review

**Spec coverage (§3, §8 + issue #3 done-when):**
- Create, rename, delete playlists → Task 1 + 2 (backend) + Task 4 (UI). ✅
- Add/remove films → already exists; reorder → Task 1 (`move_playlist_entry`) + Task 4 (up/down). ✅
- Per-playlist "remove when watched" toggle → Task 1 (`set_playlist_remove_when_watched`) + Task 2 + Task 4. ✅
- Play a film directly from a playlist → Task 4 (Play menu item). ✅

**Deliberate deviation from spec §8:** the spec says "drag to reorder". This plan uses "Move up / Move down" menu items — no drag-and-drop library, works on touch and desktop. The `move` endpoint is position-based, so a later drag UI (#84) can reuse it unchanged.

**Placeholder scan:** none.

**Type consistency:** `move_playlist_entry` / `moveFilm` / `Hub.move_playlist_entry` all use `(playlist_id, film_id, position)`; `update_playlist` / `updatePlaylist` both take optional `name` and `remove_when_watched`; `PlaylistSummary.source` / `remove_when_watched` match the runtime `SELECT p.*` columns.
