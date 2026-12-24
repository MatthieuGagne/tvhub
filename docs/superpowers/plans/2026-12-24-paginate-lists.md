# Paginate Long Lists Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Load the five unbounded lists in pages — playlist entries, the Diary, the TOU.TV catalog, film search (JustWatch), and YouTube search — with a uniform `{items, has_more, next, total}` envelope; scroll-triggered loading for local lists, a "More results" button for search.

**Architecture:** Offset/limit pagination for the three SQLite-backed lists (playlist entries, diary, TOU.TV) and each provider's native cursor for the two external searches (JustWatch `after`/`endCursor`, YouTube `pageToken`). One reusable `createPagedList` store on the frontend; the only per-list difference is the trigger (scroll sentinel vs. button).

**Tech Stack:** Python 3.12+ (FastAPI, httpx, pytest), Svelte 5 + TypeScript (Vitest, happy-dom).

**Spec:** `docs/superpowers/specs/2026-12-24-paginate-lists-design.md`

## Global Constraints

- Python 3.12+, type-checked; backend run via `uv run`, tests via `uv run pytest`.
- Frontend: `npm run check` (svelte-check) and `npm test` (vitest run).
- Envelope everywhere: `{ "items": [...], "has_more": bool, "next": "<token>" | null, "total": int | null }`. `next` is opaque: an offset string locally, a provider cursor for search. Local lists also return `total`; search returns `total: null`.
- Local lists paginate with `offset` (int) and `limit` (int, default 30, clamp 1–100); search with `cursor` (string) and `limit` (default 30, clamp 1–50).
- Backward-compat: `hub.search(query)` and the two client `search(query)` methods keep returning a plain list; the paged path is new methods (`*_paged`), so CLI, backfill, recommend, and existing tests keep working.
- Existing patterns are authoritative: `toutv.py`/`stub_toutv.py` for clients, `listCache.svelte.ts` for list retention, `Lookup.test.ts`/`YouTube.test.ts` for component tests.
- Error mapping convention: client errors are typed, mapped in `api._ERRORS` to a `502` with a snake_case code.

---

### Task 1: JustWatch `search_paged` (cursor via `after`/`endCursor`)

**Files:**
- Modify: `src/tvhub/justwatch.py`
- Test: `tests/test_justwatch.py`

**Interfaces:**
- Consumes: `_query` (existing), `_playable_offers` (existing), `SearchHit`/`StreamOffer` (existing).
- Produces: `JustWatch.search(query) -> list[tuple[SearchHit, tuple[StreamOffer, ...]]]` (unchanged, delegates); `JustWatch.search_paged(query, first=30, after=None) -> tuple[list[tuple[SearchHit, tuple[StreamOffer, ...]]], bool, str | None]`; `_SEARCH` gains `$first`/`$after` variables and a `pageInfo` selection.

- [ ] **Step 1: Write the failing tests** — append to `tests/test_justwatch.py`:

```python
def test_search_paged_returns_has_more_and_cursor() -> None:
    search = {"data": {"popularTitles": {
        "edges": [{"node": {"id": "tm1", "content": {"title": "Tootsie", "originalReleaseYear": 1982,
                                                     "posterUrl": None, "externalIds": {"tmdbId": "10661"}},
                          "offers": []}}],
        "pageInfo": {"hasNextPage": True, "endCursor": "CURSOR_XYZ"},
    }}}
    hits, has_more, cursor = make(FakeJustWatchApi([search])).search_paged("tootsie")
    assert has_more is True
    assert cursor == "CURSOR_XYZ"
    assert hits == [(SearchHit("Tootsie", 1982, None, 10661, "tm1"), ())]


def test_search_paged_sends_first_and_after() -> None:
    api = FakeJustWatchApi([{"data": {"popularTitles": {"edges": [], "pageInfo": {"hasNextPage": False, "endCursor": None}}}}])
    make(api).search_paged("x", first=50, after="CURSOR_ABC")
    assert api.requests[0]["variables"] == {"c": "CA", "l": "en", "q": "x", "first": 50, "after": "CURSOR_ABC"}


def test_search_paged_end_of_results() -> None:
    api = FakeJustWatchApi([{"data": {"popularTitles": {"edges": [], "pageInfo": {"hasNextPage": False, "endCursor": None}}}}])
    hits, has_more, cursor = make(api).search_paged("x")
    assert hits == [] and has_more is False and cursor is None
```

Also update the two existing assertions that pin the old query shape (they now see `first`/`after`):

- In `test_search_parses_charade_fixture`, change:

```python
    assert api.requests[0]["variables"] == {"c": "CA", "l": "en", "q": "charade"}
```

to:

```python
    assert api.requests[0]["variables"] == {"c": "CA", "l": "en", "q": "charade", "first": 10, "after": None}
```

- `test_find_id_by_tmdb` already checks a subset (`variables["q"]` and `variables["c"]`), so it passes unchanged.

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest tests/test_justwatch.py -q`
Expected: FAIL — `AttributeError: 'JustWatch' object has no attribute 'search_paged'` (and the two variable assertions fail).

- [ ] **Step 3: Change `_SEARCH` and add `search_paged`** — in `src/tvhub/justwatch.py`:

Replace the `_SEARCH` block with:

```python
_SEARCH = """
query($c: Country!, $l: Language!, $q: String!, $first: Int!, $after: String) {
  popularTitles(country: $c, first: $first, after: $after, filter: {searchQuery: $q, objectTypes: [MOVIE]}) {
    edges { node { id ... on Movie {
      content(country: $c, language: $l) { title originalReleaseYear posterUrl externalIds { tmdbId } }
      offers(country: $c, platform: WEB) {
        monetizationType standardWebURL package { clearName technicalName }
      }
    } } }
    pageInfo { hasNextPage endCursor }
  }
}"""
```

Change `find_id`'s query call to supply the new variables:

```python
        data = self._query(_SEARCH, {"c": self.country, "l": self.language, "q": title, "first": 10, "after": None})
```

Replace `search` with a delegate plus the new `search_paged` (the loop body is the existing code):

```python
    def search(self, query: str) -> list[tuple[SearchHit, tuple[StreamOffer, ...]]]:
        """Return each hit with its playable JustWatch offers (first page, first=10)."""
        hits, _, _ = self.search_paged(query, first=10)
        return hits

    def search_paged(
        self, query: str, first: int = 30, after: str | None = None
    ) -> tuple[list[tuple[SearchHit, tuple[StreamOffer, ...]]], bool, str | None]:
        """Return (hits, has_more, end_cursor) for one page of JustWatch results."""
        data = self._query(_SEARCH, {"c": self.country, "l": self.language, "q": query, "first": first, "after": after})
        titles = data.get("popularTitles") or {}
        nodes = [edge["node"] for edge in titles.get("edges", [])]
        hits: list[tuple[SearchHit, tuple[StreamOffer, ...]]] = []
        for node in nodes:
            content = node.get("content") or {}
            raw_tmdb = ((content.get("externalIds") or {}).get("tmdbId"))
            if raw_tmdb in (None, ""):
                continue
            try:
                tmdb_id = int(raw_tmdb)
            except (TypeError, ValueError):
                continue
            node_offers = tuple(_playable_offers(node.get("offers")))
            hits.append((
                SearchHit(
                    title=content.get("title") or "",
                    year=content.get("originalReleaseYear"),
                    poster_url=build_poster_url(content.get("posterUrl")),
                    tmdb_id=tmdb_id,
                    justwatch_id=node["id"],
                ),
                node_offers,
            ))
        page_info = titles.get("pageInfo") or {}
        return hits, bool(page_info.get("hasNextPage")), page_info.get("endCursor")
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_justwatch.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/tvhub/justwatch.py tests/test_justwatch.py
git commit -m "feat(justwatch): page search results via after/endCursor"
```

---

### Task 2: YouTube `search_paged` (cursor via `pageToken`)

**Files:**
- Modify: `src/tvhub/youtube.py`
- Modify: `tests/stub_youtube.py`
- Test: `tests/test_youtube.py`

**Interfaces:**
- Consumes: `_parse` (existing), `YOUTUBE_SEARCH_URL`, `YOUTUBE_MAX_RESULTS`.
- Produces: `YouTube.search(query) -> list[YouTubeVideo]` (unchanged, delegates); `YouTube.search_paged(query, page_token=None, max_results=YOUTUBE_MAX_RESULTS) -> tuple[list[YouTubeVideo], str | None]`; `StubYouTube.search_paged(query, page_token=None, max_results=YOUTUBE_MAX_RESULTS) -> tuple[list[YouTubeVideo], str | None]`.

- [ ] **Step 1: Write the failing tests** — append to `tests/test_youtube.py`:

```python
def test_search_paged_sends_page_token_and_returns_next() -> None:
    seen: dict = {}

    def handle(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        return httpx.Response(200, json={
            "items": [video("dQw4w9WgXcQ", "Rick Astley", "RickAstleyVEVO")],
            "nextPageToken": "NEXT_PAGE_TOKEN",
        })

    videos, next_token = make(handler=handle).search_paged("rick", page_token="PAGE_1", max_results=5)
    assert videos == [YouTubeVideo("dQw4w9WgXcQ", "Rick Astley", "RickAstleyVEVO", "")]
    assert next_token == "NEXT_PAGE_TOKEN"
    assert "pageToken=PAGE_1" in seen["url"]
    assert "maxResults=5" in seen["url"]


def test_search_paged_end_of_results() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"items": [video("a", "T", "C")]})

    videos, next_token = make(handler=handle).search_paged("x")
    assert videos == [YouTubeVideo("a", "T", "C", "")]
    assert next_token is None
```

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest tests/test_youtube.py -q`
Expected: FAIL — `AttributeError: 'YouTube' object has no attribute 'search_paged'`.

- [ ] **Step 3: Add `search_paged`** — in `src/tvhub/youtube.py`, replace the `search` method with:

```python
    def search(self, query: str) -> list[YouTubeVideo]:
        videos, _ = self.search_paged(query)
        return videos

    def search_paged(
        self, query: str, page_token: str | None = None, max_results: int = YOUTUBE_MAX_RESULTS
    ) -> tuple[list[YouTubeVideo], str | None]:
        if not self._api_key:
            raise YouTubeError("YOUTUBE_API_KEY is not set")
        params = {
            "part": "snippet",
            "type": "video",
            "q": query,
            "maxResults": str(max_results),
            "key": self._api_key,
        }
        if self._region_code:
            params["regionCode"] = self._region_code
        if self._relevance_language:
            params["relevanceLanguage"] = self._relevance_language
        if page_token:
            params["pageToken"] = page_token
        with httpx.Client(timeout=YOUTUBE_TIMEOUT_S, transport=self._transport) as client:
            try:
                resp = client.get(YOUTUBE_SEARCH_URL, params=params)
            except httpx.TransportError as e:
                raise YouTubeError(f"YouTube unreachable: {e}") from e
        if resp.status_code != 200:
            raise YouTubeError(f"YouTube HTTP {resp.status_code}{_error_reason(resp)}")
        try:
            body = resp.json()
        except ValueError as e:
            raise YouTubeError(f"YouTube returned invalid JSON: {e}") from e
        items = body.get("items")
        if not isinstance(items, list):
            raise YouTubeError("YouTube search data is malformed: items is not a list")
        return [_parse(item) for item in items], body.get("nextPageToken")
```

- [ ] **Step 4: Update the stub** — in `tests/stub_youtube.py`, add a `search_paged` method so Hub tests can drive paging (keep `search` delegating):

```python
    def search(self, query: str) -> list[YouTubeVideo]:
        videos, _ = self.search_paged(query)
        return videos

    def search_paged(self, query: str, page_token: str | None = None, max_results: int = 20) -> tuple[list[YouTubeVideo], str | None]:
        self.calls += 1
        if self.fail:
            raise YouTubeError("YouTube unreachable: no route")
        return list(self.videos), self.next_page_token
```

And add `next_page_token: str | None = None` to `StubYouTube.__init__`:

```python
    def __init__(self, videos: list[YouTubeVideo] | None = None, fail: bool = False, next_page_token: str | None = None) -> None:
        self.videos = list(videos if videos is not None else [])
        self.fail = fail
        self.next_page_token = next_page_token
        self.calls = 0
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `uv run pytest tests/test_youtube.py tests/test_youtube_hub.py -q`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add src/tvhub/youtube.py tests/stub_youtube.py tests/test_youtube.py
git commit -m "feat(youtube): page search results via pageToken"
```

---

### Task 3: Library paged queries (offset/limit + count)

**Files:**
- Modify: `src/tvhub/library.py`
- Test: `tests/test_library.py`

**Interfaces:**
- Consumes: existing `sqlite3.Connection` helpers.
- Produces: `playlist_entries(conn, playlist_id, offset=0, limit=None)`, `count_playlist_entries(conn, playlist_id) -> int`, `list_diary(conn, offset=0, limit=None)`, `count_diary(conn) -> int`, `list_toutv_titles(conn, kind, offset=0, limit=None)`, `count_toutv_titles(conn, kind) -> int`. All keep their current defaults behaving exactly as before (`limit=None` → all rows), so existing callers are unchanged.

- [ ] **Step 1: Write the failing tests** — append to `tests/test_library.py`. The file already has a `conn` fixture (`db.connect(tmp_path / "t.db")` + `library.sync_services`) and imports `date`, `LogRequest`, `TouTvTitle`, `NOW`, `LATER`. Add:

```python
def test_playlist_entries_pages(conn) -> None:
    with conn:
        ids = [library.find_or_create_film(conn, title=f"F{n}", year=2000 + n, letterboxd_slug=f"f{n}")
               for n in range(4)]
        pid = library.local_playlist_id(conn, "Page Test")
        for fid in ids:
            library.add_playlist_entry(conn, pid, fid, NOW)
    assert library.count_playlist_entries(conn, pid) == 4
    first = library.playlist_entries(conn, pid, offset=0, limit=2)
    second = library.playlist_entries(conn, pid, offset=2, limit=2)
    assert [e["letterboxd_slug"] for e in first] == ["f0", "f1"]
    assert [e["letterboxd_slug"] for e in second] == ["f2", "f3"]


def test_playlist_entries_no_limit_returns_all(conn) -> None:
    with conn:
        ids = [library.find_or_create_film(conn, title=f"F{n}", year=2000 + n, letterboxd_slug=f"f{n}")
               for n in range(3)]
        pid = library.local_playlist_id(conn, "All")
        for fid in ids:
            library.add_playlist_entry(conn, pid, fid, NOW)
    assert len(library.playlist_entries(conn, pid)) == 3


def test_diary_pages(conn) -> None:
    with conn:
        for n in range(5):
            fid = library.find_or_create_film(conn, title=f"Film {n}", year=2000 + n, letterboxd_slug=f"film-{n}")
            library.add_diary_entry(conn, fid, LogRequest(watched_date=date(2026, 12, 20 - n)), origin="app")
    assert library.count_diary(conn) == 5
    first = library.list_diary(conn, offset=0, limit=2)
    second = library.list_diary(conn, offset=2, limit=2)
    assert len(first) == 2 and len(second) == 2
    assert first[0]["id"] != second[0]["id"]


def test_toutv_titles_pages(conn) -> None:
    titles = [
        TouTvTitle("film", f"slug{n}", f"key{n}", f"Title {n}", "info", "tier") for n in range(6)
    ]
    with conn:
        library.replace_toutv_titles(conn, titles, NOW)
    assert library.count_toutv_titles(conn, "film") == 6
    page = library.list_toutv_titles(conn, "film", offset=0, limit=4)
    assert len(page) == 4
    assert library.list_toutv_titles(conn, "film", offset=4, limit=4)[0]["slug"] == "slug4"
```

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest tests/test_library.py -q`
Expected: FAIL — `TypeError: playlist_entries() got an unexpected keyword argument 'offset'`.

- [ ] **Step 3: Implement** — in `src/tvhub/library.py`, update the three list functions and add three count functions:

```python
def playlist_entries(conn: sqlite3.Connection, playlist_id: int, offset: int = 0, limit: int | None = None) -> list[sqlite3.Row]:
    sql = (
        "SELECT e.position, f.* FROM playlist_entry e JOIN film f ON f.id = e.film_id"
        " WHERE e.playlist_id = ? ORDER BY e.position, e.rowid"
    )
    args: list[object] = [playlist_id]
    if limit is not None:
        sql += " LIMIT ? OFFSET ?"
        args += [limit, offset]
    return conn.execute(sql, args).fetchall()


def count_playlist_entries(conn: sqlite3.Connection, playlist_id: int) -> int:
    return conn.execute("SELECT COUNT(*) FROM playlist_entry WHERE playlist_id = ?", (playlist_id,)).fetchone()[0]


def list_diary(conn: sqlite3.Connection, offset: int = 0, limit: int | None = None) -> list[sqlite3.Row]:
    sql = (
        "SELECT d.*, f.title, f.year, f.letterboxd_slug, f.poster_url"
        " FROM diary_entry d JOIN film f ON f.id = d.film_id"
        " WHERE d.lb_sync_state != 'deleted'"
        " ORDER BY d.watched_date DESC, d.id DESC"
    )
    args: list[object] = []
    if limit is not None:
        sql += " LIMIT ? OFFSET ?"
        args += [limit, offset]
    return conn.execute(sql, args).fetchall()


def count_diary(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COUNT(*) FROM diary_entry WHERE lb_sync_state != 'deleted'").fetchone()[0]


def list_toutv_titles(conn: sqlite3.Connection, kind: TouTvKind, offset: int = 0, limit: int | None = None) -> list[sqlite3.Row]:
    sql = f"SELECT {_TOUTV_COLUMNS} FROM toutv_title WHERE kind = ? ORDER BY rowid"
    args: list[object] = [kind]
    if limit is not None:
        sql += " LIMIT ? OFFSET ?"
        args += [limit, offset]
    return conn.execute(sql, args).fetchall()


def count_toutv_titles(conn: sqlite3.Connection, kind: TouTvKind) -> int:
    return conn.execute("SELECT COUNT(*) FROM toutv_title WHERE kind = ?", (kind,)).fetchone()[0]
```

- [ ] **Step 4: Run the full library suite to verify no regressions**

Run: `uv run pytest tests/test_library.py tests/test_db.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/tvhub/library.py tests/test_library.py
git commit -m "feat(library): offset/limit + count for playlist, diary, toutv lists"
```

---

### Task 4: Hub + API paging for the three local lists

**Files:**
- Modify: `src/tvhub/core.py`
- Modify: `src/tvhub/api.py`
- Modify: `tests/test_core.py` (update `hub.diary()` assertion)
- Modify: `tests/test_remote_mode.py` (update `hub.toutv_titles("film")[0]` indexing)
- Test: `tests/test_api.py`

**Interfaces:**
- Consumes: `library.playlist_entries`/`count_playlist_entries`, `list_diary`/`count_diary`, `list_toutv_titles`/`count_toutv_titles` (Task 3).
- Produces: `hub.playlist(playlist_id, offset=0, limit=None) -> {"playlist": {...}, "items": [...], "has_more": bool, "next": str | None, "total": int}`; `hub.diary(offset=0, limit=None)` and `hub.toutv_titles(kind="film", offset=0, limit=None)` returning the same envelope (minus `playlist`); module-level `_paged_local(items, offset, total) -> dict`.

- [ ] **Step 1: Write the failing tests** — append to `tests/test_api.py`. Add the needed imports at the top if missing (`from datetime import date`, `from tvhub import db, library`, `from tvhub.models import LogRequest, TouTvTitle`). `make_client(tmp_path, runner)` already exists (returns a `TestClient`). Seed the shared DB directly — the Hub opens a fresh connection per call, so rows added to `tmp_path / "t.db"` after startup are visible:

```python
def test_diary_pages(tmp_path: Path) -> None:
    client = make_client(tmp_path, runner)
    with db.connect(tmp_path / "t.db") as conn, conn:
        for n in range(5):
            fid = library.find_or_create_film(conn, title=f"Film {n}", year=2000 + n, letterboxd_slug=f"film-{n}")
            library.add_diary_entry(conn, fid, LogRequest(watched_date=date(2026, 12, 20 - n)), origin="app")
    r = client.get("/api/diary", params={"limit": 2})
    assert r.status_code == 200
    body = r.json()
    assert len(body["items"]) == 2
    assert body["total"] == 5
    assert body["has_more"] is True
    assert body["next"] == "2"
    r2 = client.get("/api/diary", params={"offset": body["next"], "limit": 2})
    assert r2.json()["items"][0]["id"] != body["items"][0]["id"]


def test_playlist_pages(tmp_path: Path) -> None:
    client = make_client(tmp_path, runner)
    with db.connect(tmp_path / "t.db") as conn, conn:
        ids = [library.find_or_create_film(conn, title=f"F{n}", year=2000 + n, letterboxd_slug=f"f{n}")
               for n in range(4)]
        pid = library.local_playlist_id(conn, "À voir")
        for fid in ids:
            library.add_playlist_entry(conn, pid, fid, NOW)
    r = client.get(f"/api/playlists/{pid}", params={"limit": 3})
    body = r.json()
    assert "playlist" in body and len(body["items"]) == 3
    assert body["total"] == 4
    assert body["has_more"] is True
    assert body["next"] == "3"


def test_toutv_titles_pages(tmp_path: Path) -> None:
    client = make_client(tmp_path, runner)
    titles = [TouTvTitle("film", f"slug{n}", f"key{n}", f"Title {n}", "info", "tier") for n in range(6)]
    with db.connect(tmp_path / "t.db") as conn, conn:
        library.replace_toutv_titles(conn, titles, NOW)
    r = client.get("/api/toutv/titles", params={"kind": "film", "limit": 4})
    body = r.json()
    assert len(body["items"]) == 4
    assert body["total"] == 6
    assert body["has_more"] is True
    assert body["next"] == "4"


def test_diary_limit_clamped(tmp_path: Path) -> None:
    client = make_client(tmp_path, runner)
    r = client.get("/api/diary", params={"limit": 999})
    assert r.status_code == 200
    assert len(r.json()["items"]) <= 100
```

- [ ] **Step 1b: Update the existing `/api/diary` list-returning assertions** — they now receive the envelope. In `tests/test_api.py`, change `client.get("/api/diary").json()[...]` / `== []` usages (currently at ~lines 582, 1053, 1062, 1065):

  - `next(d for d in client.get("/api/diary").json() if ...)` → `next(d for d in client.get("/api/diary").json()["items"] if ...)`
  - `client.get("/api/diary").json()[0]` → `client.get("/api/diary").json()["items"][0]`
  - `client.get("/api/diary").json() == []` → `client.get("/api/diary").json() == {"items": [], "has_more": False, "next": None, "total": 0}`

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest tests/test_api.py -q`
Expected: FAIL — responses still return bare lists (`{"items": ...}` assertions fail).

- [ ] **Step 3: Add `_paged_local` and rework the three Hub methods** — in `src/tvhub/core.py`, add near the top (after the imports):

```python
def _paged_local(items: list[dict], offset: int, total: int) -> dict:
    has_more = offset + len(items) < total
    return {
        "items": items,
        "total": total,
        "has_more": has_more,
        "next": str(offset + len(items)) if has_more else None,
    }
```

Replace the three methods:

```python
    def playlist(self, playlist_id: int, offset: int = 0, limit: int | None = None) -> dict:
        with self._db() as conn:
            row = library.get_playlist(conn, playlist_id)
            if row is None:
                raise NotFound(f"playlist {playlist_id}")
            entries = library.playlist_entries(conn, playlist_id, offset, limit)
            total = library.count_playlist_entries(conn, playlist_id)
        return {"playlist": dict(row), **_paged_local([dict(e) for e in entries], offset, total)}

    def diary(self, offset: int = 0, limit: int | None = None) -> dict:
        with self._db() as conn:
            rows = library.list_diary(conn, offset, limit)
            total = library.count_diary(conn)
        return _paged_local([dict(r) for r in rows], offset, total)

    def toutv_titles(self, kind: TouTvKind = "film", offset: int = 0, limit: int | None = None) -> dict:
        with self._db() as conn:
            total = library.count_toutv_titles(conn, kind)
            rows = library.list_toutv_titles(conn, kind, offset, limit) if total else []
        if total == 0:
            self._fetch_toutv_titles()
            with self._db() as conn:
                total = library.count_toutv_titles(conn, kind)
                rows = library.list_toutv_titles(conn, kind, offset, limit)
        return _paged_local([dict(r) for r in rows], offset, total)
```

- [ ] **Step 4: Update the API routes** — in `src/tvhub/api.py`, add a `_page_limit` helper and rewire the three routes:

```python
def _page_limit(limit: int | None, maximum: int) -> int:
    if limit is None:
        return 30
    return min(max(limit, 1), maximum)
```

```python
    @app.get("/api/playlists/{playlist_id}")
    def playlist(playlist_id: int, offset: int = 0, limit: int | None = None) -> dict:
        return hub.playlist(playlist_id, max(0, offset), _page_limit(limit, 100))

    @app.get("/api/diary")
    def diary(offset: int = 0, limit: int | None = None) -> dict:
        return hub.diary(max(0, offset), _page_limit(limit, 100))

    @app.get("/api/toutv/titles")
    def toutv_titles(kind: Literal["film", "serie"] = "film", offset: int = 0, limit: int | None = None) -> dict:
        return hub.toutv_titles(kind, max(0, offset), _page_limit(limit, 100))
```

- [ ] **Step 5: Update the two direct-caller tests** — the return type changed:

In `tests/test_core.py:591`, change:

```python
    assert len(hub.diary()) == 1
```

to:

```python
    assert len(hub.diary()["items"]) == 1
```

In `tests/test_remote_mode.py:111`, change:

```python
    title = hub.toutv_titles("film")[0]
```

to:

```python
    title = hub.toutv_titles("film")["items"][0]
```

- [ ] **Step 6: Run tests to verify they pass**

Run: `uv run pytest tests/test_api.py tests/test_core.py tests/test_remote_mode.py -q`
Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add src/tvhub/core.py src/tvhub/api.py tests/test_api.py tests/test_core.py tests/test_remote_mode.py
git commit -m "feat(api): page playlist, diary, and toutv lists (offset/limit)"
```

---

### Task 5: Hub + API paging for film search (JustWatch cursor)

**Files:**
- Modify: `src/tvhub/core.py`
- Modify: `src/tvhub/api.py`
- Modify: `tests/stub_justwatch.py`
- Test: `tests/test_api.py`

**Interfaces:**
- Consumes: `JustWatch.search_paged` (Task 1) — also `StubJustWatch` must expose a `search_paged` for API tests.
- Produces: `hub.search_paged(query, cursor=None, limit=30) -> {"items": [...], "has_more": bool, "next": str | None}`; private `hub._search(query, first, after) -> tuple[list[SearchHit], bool, str | None]`; `hub.search(query) -> list[SearchHit]` unchanged (delegates to `_search(first=10)`).

- [ ] **Step 1: Write the failing test** — append to `tests/test_api.py`:

```python
def test_search_pages_via_cursor(tmp_path: Path) -> None:
    hits = [SearchHit(f"Night {n}", 1982, None, 1000 + n, f"tm{n}") for n in range(10)]
    jw = StubJustWatch(search_results=hits, has_more=True, next_cursor="CURSOR_1")
    client = make_client(tmp_path, runner, jw)
    r = client.get("/api/search", params={"q": "night", "limit": 10})
    body = r.json()
    assert len(body["items"]) == 10
    assert body["has_more"] is True
    assert body["next"] == "CURSOR_1"
    assert body["total"] is None
    r2 = client.get("/api/search", params={"q": "night", "cursor": body["next"]})
    assert r2.json()["items"][0]["tmdb_id"] != body["items"][0]["tmdb_id"]
```

- [ ] **Step 1b: Update the existing `/api/search` envelope assertions** — `test_search_returns_results` (and any other test asserting `{"results": [...]}`) now receives the envelope. Change its assertion from:

```python
    assert r.json() == {"results": [ { ... } ]}
```

to:

```python
    assert r.json() == {"items": [ { ... } ], "has_more": False, "next": None, "total": None}
```

(Keep the inner hit dicts unchanged; only the wrapper keys change.) `SearchHit`, `StubJustWatch` and `make_client` are already imported in `test_api.py`.

- [ ] **Step 2: Run to verify it fails**

Run: `uv run pytest tests/test_api.py::test_search_pages_via_cursor -q`
Expected: FAIL — `hub.search_paged` missing / envelope missing.

- [ ] **Step 3: Refactor `search` into `_search` + `search_paged`** — in `src/tvhub/core.py`, split the existing `search` method body (the enrichment loop) into a private `_search`, and make `search` a delegate:

```python
    def search(self, query: str) -> list[SearchHit]:
        hits, _, _ = self._search(query, first=10, after=None)
        return hits

    def search_paged(self, query: str, cursor: str | None = None, limit: int = 30) -> dict:
        hits, has_more, end_cursor = self._search(query, first=limit, after=cursor)
        return {"items": [asdict(h) for h in hits], "has_more": has_more, "next": end_cursor}

    def _search(self, query: str, first: int, after: str | None) -> tuple[list[SearchHit], bool, str | None]:
        query = query.strip()
        if not query:
            raise ValueError("search query is empty")
        # ... the existing body from `search`, but the JustWatch call becomes:
        results, has_more, end_cursor = self.justwatch.search_paged(query, first=first, after=after)
        # ... (the rest of the enrichment loop is unchanged) ...
        return hits, has_more, end_cursor
```

The existing enrichment body (building `by_tmdb`/`by_title`, `tmdb_ids`/`stored`/`posters`, and the `for hit, offers in results` loop) moves verbatim into `_search`; the only line that changes is the JustWatch call.

- [ ] **Step 4: Update the API route** — in `src/tvhub/api.py`:

```python
    @app.get("/api/search")
    def search(q: str = "", cursor: str | None = None, limit: int | None = None) -> dict:
        return hub.search_paged(q, cursor, _page_limit(limit, 50))
```

- [ ] **Step 5: Update the stub** — in `tests/stub_justwatch.py`, add a `search_paged` that returns a cursor (keep `search` delegating so existing Hub tests still work):

```python
    def search(self, query: str) -> list[tuple[SearchHit, tuple[StreamOffer, ...]]]:
        hits, _, _ = self.search_paged(query)
        return hits

    def search_paged(self, query: str, first: int = 30, after: str | None = None) -> tuple[list[tuple[SearchHit, tuple[StreamOffer, ...]]], bool, str | None]:
        self.search_calls.append(query)
        return [(hit, ()) for hit in self.search_results], self.has_more, self.next_cursor
```

And extend `StubJustWatch.__init__` with `has_more: bool = False`, `next_cursor: str | None = None`.

- [ ] **Step 6: Run tests to verify they pass**

Run: `uv run pytest tests/test_api.py tests/test_core.py -q`
Expected: PASS (existing `hub.search("night")` list-returning tests still pass via the delegate).

- [ ] **Step 7: Commit**

```bash
git add src/tvhub/core.py src/tvhub/api.py tests/stub_justwatch.py tests/test_api.py
git commit -m "feat(api): page film search via JustWatch cursor"
```

---

### Task 6: Hub + API paging for YouTube search (pageToken)

**Files:**
- Modify: `src/tvhub/core.py`
- Modify: `src/tvhub/api.py`
- Test: `tests/test_youtube_hub.py`

**Interfaces:**
- Consumes: `YouTube.search_paged` (Task 2), `StubYouTube.search_paged` (Task 2).
- Produces: `hub.youtube_search(query, cursor=None, limit=30) -> {"items": [...], "has_more": bool, "next": str | None}`.

- [ ] **Step 1: Write the failing test** — append to `tests/test_youtube_hub.py`:

```python
def test_youtube_search_pages_via_cursor(tmp_path: Path) -> None:
    stub = StubYouTube([YouTubeVideo("dQw4w9WgXcQ", "Rick Astley", "RickAstleyVEVO", "")], next_page_token="PAGE_2")
    client, _ = make_client(tmp_path, stub)
    r = client.get("/api/youtube/search", params={"q": "rick"})
    body = r.json()
    assert body == {"items": [{"video_id": "dQw4w9WgXcQ", "title": "Rick Astley",
                                "channel": "RickAstleyVEVO", "thumbnail_url": ""}],
                    "has_more": True, "next": "PAGE_2"}
    r2 = client.get("/api/youtube/search", params={"q": "rick", "cursor": "PAGE_2"})
    assert r2.json()["has_more"] is False  # stub returns no next token on the second page
```

- [ ] **Step 2: Run to verify it fails**

Run: `uv run pytest tests/test_youtube_hub.py -q`
Expected: FAIL — response still `{"results": [...]}`.

- [ ] **Step 3: Rework `youtube_search`** — in `src/tvhub/core.py`:

```python
    def youtube_search(self, query: str, cursor: str | None = None, limit: int = 30) -> dict:
        query = query.strip()
        if not query:
            raise ValueError("search query is empty")
        videos, next_token = self.youtube.search_paged(query, page_token=cursor, max_results=limit)
        return {
            "items": [asdict(v) for v in videos],
            "has_more": next_token is not None,
            "next": next_token,
        }
```

- [ ] **Step 4: Update the API route** — in `src/tvhub/api.py`:

```python
    @app.get("/api/youtube/search")
    def youtube_search(q: str = "", cursor: str | None = None, limit: int | None = None) -> dict:
        return hub.youtube_search(q, cursor, _page_limit(limit, 50))
```

- [ ] **Step 5: Update the two existing expectations** — in `tests/test_youtube_hub.py`, `test_youtube_search_maps_hits` now receives the envelope. Change its assertion from:

```python
    assert r.json() == {"results": [ ... ]}
```

to:

```python
    assert r.json() == {"items": [ ... ], "has_more": False, "next": None}
```

(Keep the same list of dicts; only the wrapper keys change.)

- [ ] **Step 6: Run tests to verify they pass**

Run: `uv run pytest tests/test_youtube_hub.py -q`
Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add src/tvhub/core.py src/tvhub/api.py tests/test_youtube_hub.py
git commit -m "feat(api): page YouTube search via pageToken"
```

---

### Task 7: Frontend API types + paged functions

**Files:**
- Modify: `frontend/src/lib/api.ts`

**Interfaces:**
- Produces: `Page<T>`, `PlaylistEntry`, redefined `SearchResult = Page<SearchHit>`, redefined `PlaylistDetail = Page<PlaylistEntry> & { playlist: PlaylistSummary }`; `api.search(q, cursor?)`, `api.playlist(id, cursor?)`, `api.diary(cursor?)`, `api.toutvTitles(kind, cursor?)`, `api.youtubeSearch(q, cursor?)` all return paged envelopes.

- [ ] **Step 1: Add the `Page` type and redefine the two result types** — in `frontend/src/lib/api.ts`, near the other list types:

```ts
export type Page<T> = {
  items: T[];
  has_more: boolean;
  next: string | null;
  total: number | null;
};
export type PlaylistEntry = Film & { position: number };
```

Replace:

```ts
export type SearchResult = { results: SearchHit[] };
```

with:

```ts
export type SearchResult = Page<SearchHit>;
```

Replace:

```ts
export type PlaylistDetail = { playlist: PlaylistSummary; entries: (Film & { position: number })[] };
```

with:

```ts
export type PlaylistDetail = Page<PlaylistEntry> & { playlist: PlaylistSummary };
```

- [ ] **Step 2: Rewrite the five API functions** — replace their bodies:

```ts
  search: (q: string, cursor?: string | null) => {
    const p = new URLSearchParams({ q });
    if (cursor) p.set('cursor', cursor);
    return call<SearchResult>('GET', `/api/search?${p}`);
  },
```

```ts
  playlist: (id: number, cursor?: string | null) => {
    const p = new URLSearchParams();
    if (cursor) p.set('offset', cursor);
    const qs = p.toString();
    return call<PlaylistDetail>('GET', `/api/playlists/${id}${qs ? `?${qs}` : ''}`);
  },
```

```ts
  diary: (cursor?: string | null) => {
    const p = new URLSearchParams();
    if (cursor) p.set('offset', cursor);
    const qs = p.toString();
    return call<Page<DiaryEntry>>('GET', `/api/diary${qs ? `?${qs}` : ''}`);
  },
```

```ts
  toutvTitles: (kind: TouTvKind, cursor?: string | null) => {
    const p = new URLSearchParams({ kind });
    if (cursor) p.set('offset', cursor);
    return call<Page<TouTvTitle>>('GET', `/api/toutv/titles?${p}`);
  },
```

```ts
  youtubeSearch: (q: string, cursor?: string | null) => {
    const p = new URLSearchParams({ q });
    if (cursor) p.set('cursor', cursor);
    return call<Page<YouTubeVideo>>('GET', `/api/youtube/search?${p}`);
  },
```

- [ ] **Step 3: Type-check to surface all broken callers**

Run: `cd frontend && npm run check`
Expected: FAIL — every screen that reads `.results` / `.entries` / list-array return values is now a type error; these are fixed in Tasks 9–13. (Do not fix them here.)

- [ ] **Step 4: Commit**

```bash
git add frontend/src/lib/api.ts
git commit -m "feat(web): paged API types and functions"
```

---

### Task 8: `createPagedList` store

**Files:**
- Create: `frontend/src/lib/pagedList.svelte.ts`
- Test: `frontend/src/lib/pagedList.test.ts`

**Interfaces:**
- Consumes: `Page<T>` (Task 7), `describe` (from `./api`).
- Produces: `createPagedList<T>(fetchPage: (next: string | null) => Promise<Page<T>>, initial?: { items: T[]; next: string | null; hasMore: boolean; total: number | null } | null)` returning an object with getters `items`, `total`, `hasMore`, `loading`, `loadingMore`, `error` and methods `loadInitial()`, `loadMore()`, `reset()`.

- [ ] **Step 1: Write the failing test** — create `frontend/src/lib/pagedList.test.ts`:

```ts
import { describe, expect, it, vi } from 'vitest';
import { createPagedList } from './pagedList.svelte';
import type { Page } from './api';

const page = (items: number[], next: string | null, hasMore: boolean, total: number | null = null): Page<number> =>
  ({ items, next, has_more: hasMore, total });

describe('createPagedList', () => {
  it('loads the first page then appends until exhausted', async () => {
    const fetchPage = vi
      .fn()
      .mockResolvedValueOnce(page([1, 2], '2', true, 5))
      .mockResolvedValueOnce(page([3, 4], '4', true, 5))
      .mockResolvedValueOnce(page([5], null, false, 5));
    const list = createPagedList<number>((next) => fetchPage(next));

    await list.loadInitial();
    expect(list.items).toEqual([1, 2]);
    expect(list.hasMore).toBe(true);

    await list.loadMore();
    expect(list.items).toEqual([1, 2, 3, 4]);
    await list.loadMore();
    expect(list.items).toEqual([1, 2, 3, 4, 5]);
    expect(list.hasMore).toBe(false);

    expect(fetchPage).toHaveBeenNthCalledWith(2, '2');
    expect(fetchPage).toHaveBeenNthCalledWith(3, '4');
  });

  it('does not double-fetch while a page is in flight', async () => {
    let resolve!: (p: Page<number>) => void;
    const fetchPage = vi.fn(() => new Promise<Page<number>>((r) => (resolve = r)));
    const list = createPagedList<number>(fetchPage);
    await list.loadInitial();
    void list.loadMore();
    void list.loadMore();
    resolve(page([3], null, false, 3));
    await vi.waitFor(() => expect(fetchPage).toHaveBeenCalledTimes(2));
  });

  it('keeps loaded items and stays retryable after an error', async () => {
    const fetchPage = vi
      .fn()
      .mockResolvedValueOnce(page([1], '1', true, 2))
      .mockRejectedValueOnce(new Error('boom'));
    const list = createPagedList<number>(fetchPage);
    await list.loadInitial();
    await list.loadMore();
    expect(list.items).toEqual([1]);
    expect(list.error).toBeTruthy();
    expect(list.hasMore).toBe(true);
  });

  it('restores from an initial snapshot without refetching', async () => {
    const fetchPage = vi.fn();
    const list = createPagedList<number>(fetchPage, { items: [7, 8], next: '2', hasMore: true, total: 9 });
    await list.loadInitial();
    expect(list.items).toEqual([7, 8]);
    expect(fetchPage).not.toHaveBeenCalled();
  });
});
```

- [ ] **Step 2: Run to verify it fails**

Run: `cd frontend && npm test -- pagedList`
Expected: FAIL — module not found.

- [ ] **Step 3: Implement the store** — create `frontend/src/lib/pagedList.svelte.ts`:

```ts
import { describe, type Page } from './api';

export type PagedList<T> = {
  readonly items: T[] | null;
  readonly total: number | null;
  readonly hasMore: boolean;
  readonly loading: boolean;
  readonly loadingMore: boolean;
  readonly error: string | null;
  loadInitial(): Promise<void>;
  loadMore(): Promise<void>;
  reset(): void;
};

export function createPagedList<T>(
  fetchPage: (next: string | null) => Promise<Page<T>>,
  initial?: { items: T[]; next: string | null; hasMore: boolean; total: number | null } | null,
): PagedList<T> {
  let items = $state<T[] | null>(initial ? initial.items : null);
  let total = $state<number | null>(initial?.total ?? null);
  let next = $state<string | null>(initial?.next ?? null);
  let hasMore = $state(initial?.hasMore ?? false);
  let loading = $state(false);
  let loadingMore = $state(false);
  let error = $state<string | null>(null);

  async function loadInitial() {
    if (items !== null) return;
    loading = true;
    error = null;
    try {
      const page = await fetchPage(null);
      items = page.items;
      total = page.total;
      next = page.next;
      hasMore = page.has_more;
    } catch (e) {
      error = describe(e);
    } finally {
      loading = false;
    }
  }

  async function loadMore() {
    if (items === null || !hasMore || loadingMore) return;
    loadingMore = true;
    error = null;
    try {
      const page = await fetchPage(next);
      items = [...items, ...page.items];
      total = page.total;
      next = page.next;
      hasMore = page.has_more;
    } catch (e) {
      error = describe(e);
    } finally {
      loadingMore = false;
    }
  }

  function reset() {
    items = null;
    total = null;
    next = null;
    hasMore = false;
    loading = false;
    loadingMore = false;
    error = null;
  }

  return {
    get items() { return items; },
    get total() { return total; },
    get hasMore() { return hasMore; },
    get loading() { return loading; },
    get loadingMore() { return loadingMore; },
    get error() { return error; },
    loadInitial,
    loadMore,
    reset,
  };
}
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd frontend && npm test -- pagedList`
Expected: PASS (4 tests).

- [ ] **Step 5: Commit**

```bash
git add frontend/src/lib/pagedList.svelte.ts frontend/src/lib/pagedList.test.ts
git commit -m "feat(web): createPagedList store"
```

---

### Task 9: Scroll sentinel + Playlist detail paging

**Files:**
- Create: `frontend/src/lib/InfiniteSentinel.svelte`
- Modify: `frontend/src/lib/listCache.svelte.ts`
- Modify: `frontend/src/lib/Playlists.svelte`
- Test: `frontend/src/lib/Playlists.test.ts`

**Interfaces:**
- Consumes: `createPagedList` (Task 8), `Page`/`PlaylistEntry` (Task 7).
- Produces: `InfiniteSentinel` component (`onNearEnd: () => void`, `loading?: boolean`); `listCache.playlistEntries` per-id paged lists; a paged Playlists detail screen.

- [ ] **Step 1: Create the sentinel** — `frontend/src/lib/InfiniteSentinel.svelte`:

```svelte
<script lang="ts">
  import { onMount } from 'svelte';
  let { onNearEnd, loading = false }: { onNearEnd: () => void; loading?: boolean } = $props();
  let el = $state<HTMLElement | null>(null);

  onMount(() => {
    const target = el;
    if (!target) return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) onNearEnd();
      },
      { rootMargin: '300px' },
    );
    observer.observe(target);
    return () => observer.disconnect();
  });
</script>

<div bind:this={el} class="sentinel" role="status" aria-live="polite">
  {#if loading}<p class="muted">Loading…</p>{/if}
</div>
```

- [ ] **Step 2: Wire the paged lists into `listCache`** — in `frontend/src/lib/listCache.svelte.ts`, add paged singletons (and drop `playlistDetailCache.details` entries; keep `playlistDetailCache` for the summary if still useful, or remove it — the plan removes it in favor of per-id lists plus the summary already in `playlistsCache.items`):

```ts
import { api, type DiaryEntry, type PlaylistEntry, type TouTvTitle } from './api';
import { createPagedList } from './pagedList.svelte';

export const diaryList = createPagedList<DiaryEntry>((next) => api.diary(next));
export const toutvFilmList = createPagedList<TouTvTitle>((next) => api.toutvTitles('film', next));
export const toutvSerieList = createPagedList<TouTvTitle>((next) => api.toutvTitles('serie', next));

const playlistEntryPages = new Map<number, ReturnType<typeof createPagedList<PlaylistEntry>>>();

export function playlistEntriesList(id: number) {
  let list = playlistEntryPages.get(id);
  if (!list) {
    list = createPagedList<PlaylistEntry>((next) =>
      api.playlist(id, next).then((p) => ({ items: p.items, has_more: p.has_more, next: p.next, total: p.total })),
    );
    playlistEntryPages.set(id, list);
  }
  return list;
}
```

Extend `clearListCaches()`:

```ts
export function clearListCaches() {
  playlistsCache.items = null;
  diaryList.reset();
  diaryCache.status = null;
  toutvFilmList.reset();
  toutvSerieList.reset();
  for (const list of playlistEntryPages.values()) list.reset();
  playlistEntryPages.clear();
  recommendedCache.data = null;
}
```

(Remove the now-unused `playlistDetailCache` export and its `PlaylistDetail` import if nothing else uses it; keep `diaryCache.status` for the Letterboxd status.)

- [ ] **Step 3: Rewrite Playlists detail to use the paged list** — in `frontend/src/lib/Playlists.svelte`:

Replace the imports and detail logic. The `detail` derived becomes the paged list for the open `playlist` id; the summary comes from `playlistsCache.items`:

```ts
import { onMount, untrack } from 'svelte';
import { api, describe, type PlaylistSummary } from './api';
import FilmCard from './FilmCard.svelte';
import FilmPanel from './FilmPanel.svelte';
import type { PanelKind } from './filmCard';
import { filmOpenFromFilm, type FilmOpen, type FilmOrigin } from './filmOrigin';
import InfiniteSentinel from './InfiniteSentinel.svelte';
import { playlistEntriesList, playlistsCache } from './listCache.svelte';
```

The `$effect` that opened a playlist now drives the per-id list:

```ts
  let playlists = $state<PlaylistSummary[] | null>(playlistsCache.items);
  let error = $state<string | null>(null);
  let panel = $state<{ filmId: number; kind: PanelKind } | null>(null);

  const summary = $derived(
    playlist === null ? null : (playlistsCache.items ?? []).find((p) => p.id === playlist) ?? null,
  );
  const entries = $derived(playlist === null ? null : playlistEntriesList(playlist));

  $effect(() => {
    panel = null;
    if (playlist === null) return;
    error = null;
    void playlistEntriesList(playlist).loadInitial();
  });
```

The template's `detail.entries` becomes `entries.items`; add the sentinel after the `{#each}` when more pages remain:

```svelte
{:else if summary && entries}
  {@const playlistName = summary.name}
  <button onclick={onclose}>← Playlists</button>
  <div class="card">
    <h2>{playlistName}</h2>
    {#if summary.description}<p class="muted">{summary.description}</p>{/if}
    {#if entries.error}<p class="error">{entries.error}</p>{/if}
    {#if entries.items && entries.items.length === 0}
      <p class="muted">No films in this playlist.</p>
      <div class="row">
        <button onclick={onfind}>Find films</button>
        <button onclick={onrecommended}>Browse Recommended</button>
      </div>
    {:else if entries.items}
      {#each entries.items as entry (entry.id)}
        <FilmCard
          title={entry.title}
          year={entry.year}
          posterUrl={entry.poster_url}
          onclick={() => onopen(filmOpenFromFilm(entry), { kind: 'playlist', playlistId: playlist! })}
          menu={[{ label: 'Remove', action: () => void remove(entry.id) }]}
        >
          {#if panel?.filmId === entry.id}
            <FilmPanel kind={panel.kind} filmId={entry.id} title={entry.title}
              ondone={() => (panel = null)} onclose={() => (panel = null)} />
          {/if}
        </FilmCard>
      {/each}
      {#if entries.hasMore}
        <InfiniteSentinel onNearEnd={() => entries.loadMore()} loading={entries.loadingMore} />
      {/if}
    {:else}
      <p class="muted">Loading…</p>
    {/if}
  </div>
{/if}
```

> Keep the existing `FilmCard` props/menu exactly as they were before this change (do not drop the remove/panel wiring); the snippet above only shows the structural paging changes. `remove(filmId)` stays as-is but, after a successful remove, call `playlistEntriesList(id).reset()` then `playlistEntriesList(id).loadInitial()` instead of the old full `api.playlist(id)` refetch (removal shifts `position`, so the paged state must restart).

- [ ] **Step 4: Write the component test** — create `frontend/src/lib/Playlists.test.ts` (mock `IntersectionObserver` and `api.playlist`):

```ts
import { flushSync, mount, unmount } from 'svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { api, type PlaylistEntry } from './api';
import { playlistsCache } from './listCache.svelte';
import Playlists from './Playlists.svelte';

class MockIntersectionObserver {
  static instances: MockIntersectionObserver[] = [];
  cb: IntersectionObserverCallback;
  constructor(cb: IntersectionObserverCallback) { this.cb = cb; MockIntersectionObserver.instances.push(this); }
  observe() {}
  unobserve() {}
  disconnect() {}
  trigger(isIntersecting: boolean) {
    this.cb([{ isIntersecting } as IntersectionObserverEntry], this as unknown as IntersectionObserver);
  }
}

let destroy: (() => void) | null = null;
afterEach(() => { destroy?.(); destroy = null; vi.restoreAllMocks(); document.body.innerHTML = ''; });

const ENTRY = (id: number): PlaylistEntry => ({
  id, letterboxd_slug: '', title: `Film ${id}`, year: null, poster_url: null,
  runtime: null, director: null, tmdb_id: null, position: id,
});

describe('Playlists detail paging', () => {
  it('loads page 1 and appends the next page when the sentinel fires', async () => {
    vi.stubGlobal('IntersectionObserver', MockIntersectionObserver);
    playlistsCache.items = [{ id: 1, name: 'À voir', description: null, film_count: 3, poster_url: null }];
    const playlist = vi.spyOn(api, 'playlist')
      .mockResolvedValueOnce({ playlist: playlistsCache.items![0]!, items: [ENTRY(1), ENTRY(2)], has_more: true, next: '2', total: 3 })
      .mockResolvedValueOnce({ playlist: playlistsCache.items![0]!, items: [ENTRY(3)], has_more: false, next: null, total: 3 });

    const component = mount(Playlists, {
      target: document.body,
      props: { playlist: 1, onopen: () => {}, onplaylist: () => {}, onclose: () => {}, onfind: () => {}, onrecommended: () => {} },
    });
    destroy = () => unmount(component);
    flushSync();
    await vi.waitFor(() => expect(document.body.textContent).toContain('Film 1'));

    MockIntersectionObserver.instances[0].trigger(true);
    await vi.waitFor(() => expect(document.body.textContent).toContain('Film 3'));
    expect(playlist).toHaveBeenCalledTimes(2);
    expect(playlist).toHaveBeenNthCalledWith(2, 1, '2');
  });
});
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `cd frontend && npm test -- Playlists && npm run check`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add frontend/src/lib/InfiniteSentinel.svelte frontend/src/lib/listCache.svelte.ts frontend/src/lib/Playlists.svelte frontend/src/lib/Playlists.test.ts
git commit -m "feat(web): paged playlist detail with infinite scroll"
```

---

### Task 10: Diary paging

**Files:**
- Modify: `frontend/src/lib/Diary.svelte`
- Modify: `frontend/src/lib/listCache.svelte.ts` (drop `diaryCache.entries`; keep `diaryCache.status`)

**Interfaces:**
- Consumes: `diaryList` (Task 9), `api.diary` paged (Task 7), `InfiniteSentinel` (Task 9).
- Produces: a paged Diary screen.

- [ ] **Step 1: Rewire the component** — in `frontend/src/lib/Diary.svelte`, replace the local `entries`/`load` with the `diaryList` store:

```ts
import { diaryList, diaryCache } from './listCache.svelte';
import InfiniteSentinel from './InfiniteSentinel.svelte';

let status = $state<LetterboxdStatus | null>(diaryCache.status);
let error = $state<string | null>(null);
let busy = $state(false);
let panel = $state<{ entryId: number; kind: PanelKind } | null>(null);

const entries = diaryList;
```

`load()` becomes (status only — the list is the store):

```ts
  async function load() {
    void entries.loadInitial();
    try {
      status = await api.letterboxdStatus();
      diaryCache.status = status;
      error = null;
    } catch (e) {
      error = describe(e);
    }
  }

  onMount(() => {
    if (entries.items === null) void entries.loadInitial();
    if (diaryCache.status === null) void load();
  });
```

`panelDone()` resets the list (a log/rate may change ordering or drop the entry) then reloads status:

```ts
  async function panelDone() {
    panel = null;
    entries.reset();
    await load();
  }
```

The template's `{ #each entries as entry }` becomes `{ #each entries.items as entry }`, and `entries === null` / `entries.length === 0` checks become `entries.items === null` / `entries.items.length === 0`. Add the sentinel after the loop:

```svelte
  {#each entries.items as entry (entry.id)}
    <!-- unchanged FilmCard block -->
  {/each}
  {#if entries.hasMore}
    <InfiniteSentinel onNearEnd={() => entries.loadMore()} loading={entries.loadingMore} />
  {/if}
```

- [ ] **Step 2: Remove `diaryCache.entries`** — in `frontend/src/lib/listCache.svelte.ts`, delete the `entries` field (the store `diaryList` replaces it) and its reset in `clearListCaches`; keep `status`.

- [ ] **Step 3: Run the frontend checks**

Run: `cd frontend && npm run check && npm test -- Diary`
Expected: PASS.

- [ ] **Step 4: Commit**

```bash
git add frontend/src/lib/Diary.svelte frontend/src/lib/listCache.svelte.ts
git commit -m "feat(web): paged diary"
```

---

### Task 11: TOU.TV paging

**Files:**
- Modify: `frontend/src/lib/TouTv.svelte`

**Interfaces:**
- Consumes: `toutvFilmList` / `toutvSerieList` (Task 9), `api.toutvTitles` paged (Task 7), `InfiniteSentinel` (Task 9).
- Produces: a paged TOU.TV screen; the client-side search box still filters loaded pages only (server-side search is #89).

- [ ] **Step 1: Rewire the component** — in `frontend/src/lib/TouTv.svelte`, replace `byKind` with the two paged stores:

```ts
import InfiniteSentinel from './InfiniteSentinel.svelte';
import { toutvFilmList, toutvSerieList } from './listCache.svelte';

const listFor = (k: TouTvKind) => (k === 'film' ? toutvFilmList : toutvSerieList);
let current = $derived(listFor(kind));
```

The `filtered` derived filters the loaded items:

```ts
  let filtered = $derived(
    (current.items ?? []).filter(
      (title) => !query.trim() || normalize(title.title).includes(normalize(query.trim())),
    ),
  );
```

`load(k)` and `selectKind(k)` become:

```ts
  async function load(k: TouTvKind) {
    void listFor(k).loadInitial();
  }
  onMount(() => load('film'));

  function selectKind(k: TouTvKind) {
    kind = k;
    void load(k);
  }
```

`refresh()` keeps the full `api.toutvRefresh()` reload, then resets both paged stores so the next read re-fetches page 1:

```ts
  async function refresh() {
    error = null;
    query = '';
    busy = true;
    try {
      await api.toutvRefresh();
      toutvFilmList.reset();
      toutvSerieList.reset();
      void load(kind);
    } catch (e) {
      error = describe(e);
    } finally {
      busy = false;
    }
  }
```

The template's `byKind[kind] === null` check becomes `current.items === null`; the `{#each filtered}` stays; add the sentinel after it:

```svelte
  {#each filtered as title (title.slug)}
    <!-- unchanged FilmCard block -->
  {/each}
  {#if current.hasMore}
    <InfiniteSentinel onNearEnd={() => current.loadMore()} loading={current.loadingMore} />
  {/if}
```

- [ ] **Step 2: Run the frontend checks**

Run: `cd frontend && npm run check`
Expected: PASS.

- [ ] **Step 3: Commit**

```bash
git add frontend/src/lib/TouTv.svelte
git commit -m "feat(web): paged tou.tv catalog"
```

---

### Task 12: Lookup search "More results" button

**Files:**
- Modify: `frontend/src/lib/lookupState.svelte.ts`
- Modify: `frontend/src/lib/Lookup.svelte`
- Test: `frontend/src/lib/Lookup.test.ts`

**Interfaces:**
- Consumes: `api.search` paged (Task 7).
- Produces: `LookupStore` gains `resultsNext: string | null` and `resultsHasMore: boolean`, plus `loadMoreResults()`; a "More results" button below the search results.

- [ ] **Step 1: Extend the store** — in `frontend/src/lib/lookupState.svelte.ts`, add two fields and a loader. `submit()` (in `Lookup.svelte`) will set them from the first page; `loadMoreResults()` appends the next:

```ts
  resultsNext = $state<string | null>(null);
  resultsHasMore = $state(false);

  async loadMoreResults() {
    if (this.results === null || !this.resultsHasMore || this.busy) return;
    this.busy = true;
    this.error = null;
    try {
      const page = await api.search(this.resultsQuery, this.resultsNext);
      this.results = [...this.results, ...page.items];
      this.resultsNext = page.next;
      this.resultsHasMore = page.has_more;
    } catch (e) {
      this.error = describe(e);
    } finally {
      this.busy = false;
    }
  }
```

Also reset `resultsNext`/`resultsHasMore` in `snapshot()`/`restore()` so they round-trip: add them to the `LookupSnapshot` type, `snapshot()`, and `restore()`.

- [ ] **Step 2: Set them on first search** — in `frontend/src/lib/Lookup.svelte`, update `submit()`:

```ts
    try {
      const page = await api.search(q);
      lookup.film = null;
      lookup.hitPanel = null;
      lookup.results = page.items;
      lookup.resultsNext = page.next;
      lookup.resultsHasMore = page.has_more;
      lookup.resultsQuery = q;
      onupdate();
    } catch (e) {
      lookup.error = describe(e);
    }
```

- [ ] **Step 3: Add the button** — in `Lookup.svelte`, after the results list (inside the `{:else}` for `lookup.results !== null`), when `lookup.resultsHasMore`:

```svelte
      {#if lookup.resultsHasMore}
        <button class="primary" onclick={() => void lookup.loadMoreResults()} disabled={lookup.busy}>
          More results
        </button>
      {/if}
```

- [ ] **Step 4: Update the component test** — in `frontend/src/lib/Lookup.test.ts`, add:

```ts
it('shows a "More results" button and appends the next page', async () => {
  const search = vi.spyOn(api, 'search')
    .mockResolvedValueOnce({ items: [HIT], has_more: true, next: 'CURSOR_1', total: null })
    .mockResolvedValueOnce({ items: [HIT2], has_more: false, next: null, total: null });
  // mount, type a query, submit (reuse the existing submit helper in this test file)
  await vi.waitFor(() => expect(document.body.textContent).toContain(HIT.title));
  const more = [...document.body.querySelectorAll('button')].find((b) => b.textContent === 'More results')!;
  more.click();
  await vi.waitFor(() => expect(document.body.textContent).toContain(HIT2.title));
  expect(search).toHaveBeenNthCalledWith(2, 'night', 'CURSOR_1');
});
```

(Define `HIT2`/`HIT` as the existing `SearchHit` fixtures this file already uses.)

- [ ] **Step 5: Run tests to verify they pass**

Run: `cd frontend && npm test -- Lookup && npm run check`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add frontend/src/lib/lookupState.svelte.ts frontend/src/lib/Lookup.svelte frontend/src/lib/Lookup.test.ts
git commit -m "feat(web): more-results button for film search"
```

---

### Task 13: YouTube search "More results" button

**Files:**
- Modify: `frontend/src/lib/YouTube.svelte`
- Test: `frontend/src/lib/YouTube.test.ts`

**Interfaces:**
- Consumes: `api.youtubeSearch` paged (Task 7).
- Produces: a "More results" button below YouTube results.

- [ ] **Step 1: Rework the component** — in `frontend/src/lib/YouTube.svelte`, add `next`/`hasMore` state and a `loadMore`:

```ts
  let next = $state<string | null>(null);
  let hasMore = $state(false);

  async function search(e: Event) {
    e.preventDefault();
    const q = query.trim();
    if (!q) return;
    busy = true;
    error = '';
    playing = null;
    try {
      const page = await api.youtubeSearch(q);
      results = page.items;
      next = page.next;
      hasMore = page.has_more;
    } catch (err) {
      error = describe(err);
      results = null;
    } finally {
      busy = false;
    }
  }

  async function loadMore() {
    if (!hasMore || busy) return;
    busy = true;
    error = '';
    try {
      const page = await api.youtubeSearch(query.trim(), next);
      results = [...(results ?? []), ...page.items];
      next = page.next;
      hasMore = page.has_more;
    } catch (err) {
      error = describe(err);
    } finally {
      busy = false;
    }
  }
```

Add the button after the results list:

```svelte
  <div class="list">
    {#each results as video (video.video_id)}
      <!-- unchanged -->
    {/each}
  </div>
  {#if hasMore}
    <button class="primary" onclick={loadMore} disabled={busy}>More results</button>
  {/if}
```

- [ ] **Step 2: Update the component test** — in `frontend/src/lib/YouTube.test.ts`, update the existing `search` mock to return the envelope and add a "more" test:

```ts
    const search = vi.spyOn(api, 'youtubeSearch').mockResolvedValue({ items: [HIT], has_more: false, next: null, total: null });
```

And add:

```ts
  it('loads more results on demand', async () => {
    const search = vi.spyOn(api, 'youtubeSearch')
      .mockResolvedValueOnce({ items: [HIT], has_more: true, next: 'TOKEN', total: null })
      .mockResolvedValueOnce({ items: [HIT2], has_more: false, next: null, total: null });
    // mount, search, then click "More results"
    const more = [...document.body.querySelectorAll('button')].find((b) => b.textContent === 'More results')!;
    more.click();
    await vi.waitFor(() => expect(document.body.textContent).toContain('Second Video'));
    expect(search).toHaveBeenNthCalledWith(2, 'rick astley', 'TOKEN');
  });
```

- [ ] **Step 3: Run tests to verify they pass**

Run: `cd frontend && npm test -- YouTube && npm run check`
Expected: PASS.

- [ ] **Step 4: Commit**

```bash
git add frontend/src/lib/YouTube.svelte frontend/src/lib/YouTube.test.ts
git commit -m "feat(web): more-results button for YouTube search"
```

---

## Final verification

Run the whole backend and frontend suites once, from the repo root:

```bash
uv run pytest -q
cd frontend && npm run check && npm test
```

All green, and `git log` shows 13 commits, one per task.

## Self-review notes

- Spec coverage: envelope (§Paging contract) → Tasks 3–6 backend, Task 7 types; local scroll (§UX) → Tasks 9–11; search "More results" → Tasks 12–13; cursor mechanisms (§Approach) → Tasks 1–2, 5–6; scroll-back retention → `listCache` paged singletons (Task 9) + existing `nav.ts`.
- Out of scope respected: no #84/#89 work, no playlists-index/recommendations paging.
- Type consistency: `next` is `string | null` everywhere; local `next` is `str(offset)`, search `next` is the provider cursor; `total` is `int | null`.
