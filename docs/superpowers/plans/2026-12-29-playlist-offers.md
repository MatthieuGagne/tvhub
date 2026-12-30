# Offers on Playlist cards Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Playlist cards show the Subscribed-services badge from stored **Offers**, kept fresh by a bounded background refresh the app starts when Playlists opens.

**Architecture:** A new `offers.py` owns `film_offer` (typed reads/writes, one 7-day expiry, #214), the list of Films due a refresh, and the refresh run state. `POST /api/offers/refresh` starts a background run of up to 100 Films. `Hub.playlist` attaches `available` to each entry from fresh stored Offers, with the same badge rule Lookup uses.

**Tech Stack:** Python 3.12, FastAPI, pydantic, SQLite/Turso, pytest (xdist); Svelte 5 + Vitest frontend; generated OpenAPI types.

**Spec:** `docs/superpowers/specs/2026-12-29-playlist-offers-design.md`

## Global Constraints

- `OFFER_TTL = timedelta(days=7)` is the only expiry for reading `film_offer`.
- Refresh batch: 100 Films per run (`OFFER_REFRESH_LIMIT = 100`); stall timeout `OFFER_REFRESH_TIMEOUT = timedelta(minutes=10)`.
- Due order: Films in any Playlist before Films in the Pool; within each, missing Offers before oldest.
- `available: None` = no badge; `[]` = "Not on your services".
- GET routes write nothing but caches (ADR 0006); `offer_refresh` and `offer_miss` are caches, not `USER_STATE`.
- SQL only in `offers.py`, `library.py`, `db.py` (ADR 0005). Schema change = edit `SCHEMA`, bump to 23, replace `_migrate` (ADR 0003).
- Shapes start in `schemas.py`; regenerate `frontend/openapi.json` (`uv run tvhub openapi > frontend/openapi.json`) and `api.gen.ts` (`npm run gen:api` in `frontend/`), never hand-edit (ADR 0004).
- Backend tests: `uv run pytest <files>` (parallel by default; tests use `tmp_path`). Frontend: `npm test -- <file>` in `frontend/`.
- Commit with `git commit` from the worktree root.

## File map

- Create `src/tvhub/offers.py`: `StoredOffers`, `OFFER_TTL`, `store`, `fresh`, `fresh_many`, `store_miss`, `due`, refresh run state (`start_run`, `finish_run`).
- Create `tests/test_offers.py`.
- Modify `src/tvhub/models.py` (`StreamOffer.available_to`), `justwatch.py` (query + parse), `db.py` (v23), `core.py` (film screen, `playlist`, refresh, badge helper), `recommend.py`, `similar.py`, `library.py` (delete offer functions), `schemas.py` (`PlaylistEntry.available`, `OfferRefresh`), `api.py` (route).
- Modify tests: `test_library.py` (delete offer tests), `test_core.py`, `test_recommend.py:1583`, `test_similar.py:87`, `test_sql_ownership.py`, `test_justwatch.py`, `test_api.py`, `test_get_routes_read_only.py` (only if it must list the new POST; it lists GETs).
- Frontend: `frontend/src/lib/Playlists.svelte`, `api.ts`, `Playlists.test.ts`, generated files.

---

### Task 1: `offers.py` owns the `film_offer` cache (#214)

**Files:**
- Create: `src/tvhub/offers.py`, `tests/test_offers.py`
- Modify: `src/tvhub/core.py:146-171,456-471`, `src/tvhub/recommend.py:220-233,1300-1330,1562-1581`, `src/tvhub/similar.py:100-155`, `src/tvhub/library.py:1092-1137`, `tests/test_library.py:559-576`, `tests/test_core.py:240-312`, `tests/test_recommend.py:1583`, `tests/test_similar.py:87`, `tests/test_sql_ownership.py:9`

**Interfaces:**
- Produces:
  - `OFFER_TTL: timedelta`
  - `@dataclass(frozen=True) class StoredOffers: offers: list[StreamOffer]; details: JustWatchDetails | None; rentals: list[RentalOffer] | None`
  - `store(conn, justwatch_id: str, offers: Sequence[StreamOffer], now: str, *, details: JustWatchDetails | None = None, rentals: Sequence[RentalOffer] | None = None) -> None`
  - `fresh(conn, justwatch_id: str, now: str) -> StoredOffers | None`
  - `fresh_many(conn, justwatch_ids: Iterable[str], now: str) -> dict[str, list[StreamOffer]]`

- [ ] **Step 1: Write the failing tests** in `tests/test_offers.py`:

```python
from datetime import timedelta
from pathlib import Path

import pytest

from tvhub import db, offers
from tvhub.justwatch import JustWatchDetails
from tvhub.models import RentalOffer, StreamOffer

NOW = "2026-12-16T20:00:00+00:00"
EIGHT_DAYS_LATER = "2026-12-24T20:00:00+00:00"
TUBI = StreamOffer("tubitv", "Tubi TV", "https://tubitv.com/movies/1")
RENTAL = RentalOffer("itunes", "Apple TV Store", "rent", "CA$ 4.99", ("HD",), False, None)


@pytest.fixture
def conn(tmp_path: Path):
    database = db.Database.local(tmp_path / "t.db")  # use the same constructor tests/test_library.py's fixture uses
    with database.connect() as c:
        yield c


def test_round_trip_keeps_offers_details_and_rentals(conn) -> None:
    details = JustWatchDetails(("Horror",), ("US",), 7.8, 1000, 7.5, 0.9)
    offers.store(conn, "jw1", [TUBI], NOW, details=details, rentals=[RENTAL])
    got = offers.fresh(conn, "jw1", NOW)
    assert got == offers.StoredOffers([TUBI], details, [RENTAL])


def test_offers_only_write_keeps_details_and_rentals(conn) -> None:
    details = JustWatchDetails(("Horror",))
    offers.store(conn, "jw1", [], NOW, details=details, rentals=[RENTAL])
    offers.store(conn, "jw1", [TUBI], NOW)
    got = offers.fresh(conn, "jw1", NOW)
    assert got.offers == [TUBI] and got.details == details and got.rentals == [RENTAL]


def test_offers_older_than_ttl_are_not_fresh(conn) -> None:
    offers.store(conn, "jw1", [TUBI], NOW)
    assert offers.fresh(conn, "jw1", EIGHT_DAYS_LATER) is None
    assert offers.fresh_many(conn, ["jw1"], EIGHT_DAYS_LATER) == {}
    assert offers.OFFER_TTL == timedelta(days=7)


def test_fresh_many_returns_only_stored_ids(conn) -> None:
    offers.store(conn, "jw1", [TUBI], NOW)
    assert offers.fresh_many(conn, ["jw1", "jw2"], NOW) == {"jw1": [TUBI]}
```

(Before writing the fixture, read `tests/test_library.py`'s `conn` fixture and copy its database construction exactly.)

- [ ] **Step 2: Run** `uv run pytest tests/test_offers.py -n0` → FAIL (`No module named tvhub.offers`).

- [ ] **Step 3: Implement `src/tvhub/offers.py`.** Move `_dump_rentals/_load_rentals/_dump_details/_load_details` from `core.py:149-171` here (private), and the SQL from `library.put_film_offer/get_film_offer_row/get_film_offers`:

```python
"""Stored Offers: the film_offer cache, its encoding and its expiry (#214, ADR 0005)."""

import json
import sqlite3
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta

from .justwatch import JustWatchDetails
from .models import RentalOffer, StreamOffer, dump_offers, load_offers

OFFER_TTL = timedelta(days=7)


@dataclass(frozen=True)
class StoredOffers:
    offers: list[StreamOffer]
    details: JustWatchDetails | None  # None until the film screen fetched them
    rentals: list[RentalOffer] | None


def _cutoff(now: str) -> str:
    return (datetime.fromisoformat(now) - OFFER_TTL).isoformat()


def store(conn, justwatch_id, offers, now, *, details=None, rentals=None) -> None:
    conn.execute(
        "INSERT INTO film_offer (justwatch_id, offers, details, rentals, fetched_at) VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT(justwatch_id) DO UPDATE SET "
        "offers=excluded.offers, details=COALESCE(excluded.details, film_offer.details), "
        "rentals=COALESCE(excluded.rentals, film_offer.rentals), fetched_at=excluded.fetched_at",
        (
            justwatch_id,
            dump_offers(offers),
            None if details is None else _dump_details(details),
            None if rentals is None else _dump_rentals(rentals),
            now,
        ),
    )
```

Then:

```python
def fresh(conn, justwatch_id: str, now: str) -> StoredOffers | None:
    row = conn.execute(
        "SELECT offers, details, rentals FROM film_offer WHERE justwatch_id = ? AND fetched_at > ?",
        (justwatch_id, _cutoff(now)),
    ).fetchone()
    if row is None:
        return None
    return StoredOffers(
        load_offers(row["offers"]),
        None if row["details"] is None else _load_details(row["details"]),
        None if row["rentals"] is None else _load_rentals(row["rentals"]),
    )


def fresh_many(conn, justwatch_ids: Iterable[str], now: str) -> dict[str, list[StreamOffer]]:
    ids = list(dict.fromkeys(justwatch_ids))
    out: dict[str, list[StreamOffer]] = {}
    for start in range(0, len(ids), 500):
        chunk = ids[start : start + 500]
        rows = conn.execute(
            f"SELECT justwatch_id, offers FROM film_offer "
            f"WHERE fetched_at > ? AND justwatch_id IN ({','.join('?' * len(chunk))})",
            (_cutoff(now), *chunk),
        ).fetchall()
        out.update({r["justwatch_id"]: load_offers(r["offers"]) for r in rows})
    return out
```

- [ ] **Step 4: Migrate callers and delete the old API.**
  - `core.py` film screen (`:456-471`): `cached = offers.fresh(conn, jw_id, now)`; use it when `cached is not None and cached.details is not None and cached.rentals is not None`; else fetch `title` and `offers.store(conn, jw_id, title.offers, now, details=title.details, rentals=title.rentals)`. Delete `FILM_OFFER_TTL` and the four helpers. Name the module import `from . import offers as offer_store` if `offers` clashes with the local variable.
  - `recommend.py:231` → `offer_store.store(conn, resolved.justwatch_id, offers, now)`.
  - `recommend.py:_cached_offers` (`:1562`): drop the `fresh_after` parameter; `stored = offer_store.fresh(conn, film["justwatch_id"], self.now())`, return `None` when `stored is None`, else use `stored.offers`. Remove the `fresh_after` local at `:1309` if nothing else uses it there.
  - `similar.py:112`: `offers_by_jw = offer_store.fresh_many(conn, jw_ids, self._now())`; change `_display`'s `offers_by_jw: dict[str, list[StreamOffer]]` and replace `load_offers(raw) if raw is not None else None` with `offers_by_jw.get(jw_id) if jw_id else None`.
  - Delete `library.put_film_offer/get_film_offer/get_film_offers/get_film_offer_row` and `tests/test_library.py:559-576` (covered by `test_offers.py`).
  - Tests that seed through `library.put_film_offer` (`test_core.py:244,311`, `test_recommend.py:1583`, `test_similar.py:87`): seed with `offers.store(...)` using `StreamOffer` objects; `test_core.py:250` asserts `offers.fresh(conn, "tm1", NOW).details is not None`.
  - `tests/test_sql_ownership.py:9`: add `"offers.py"` to `OWNERS`.

- [ ] **Step 5: Run** `uv run pytest tests/test_offers.py tests/test_core.py tests/test_recommend.py tests/test_similar.py tests/test_library.py tests/test_sql_ownership.py tests/test_lookup.py` → PASS. Run `uv run ruff check src tests` if configured in `pyproject.toml`.

- [ ] **Step 6: Commit** `git commit -am "offers.py owns the film_offer cache and its expiry (#214)"` (add `src/tvhub/offers.py tests/test_offers.py` first).

---

### Task 2: An Offer records when it ends (`available_to`)

**Files:**
- Modify: `src/tvhub/models.py:47-61`, `src/tvhub/justwatch.py:48-70,89-108`
- Test: `tests/test_justwatch.py`

**Interfaces:**
- Produces: `StreamOffer.available_to: str | None = None` (ISO date `YYYY-MM-DD`; JSON-safe so `dump_offers/load_offers` keep working, and rows stored before it load with `None`).

- [ ] **Step 1: Failing test** in `tests/test_justwatch.py`, following that file's existing transport-stub pattern for `title()`: a `node.offers` item with `"availableToTime": "2027-01-31T04:59:59Z"`, monetization `FLATRATE`, package `crave`; assert `title.offers[0].available_to == "2027-01-31"`; and an offer without the field gives `None`. Add to `tests/test_offers.py`: `load_offers('[{"service_id":"a","service_name":"A","target_url":"u","french_audio":false}]')[0].available_to is None`.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.** Add `availableToTime` to the offer selection in both `_SEARCH` and `_TITLE`. In `_playable_offers`, `available_to=_ends(offers)` where

```python
def _ends(offers: list[dict[str, Any]]) -> str | None:
    """The latest end date among a package's grouped offers, or None when any has none (open-ended)."""
    ends = [o.get("availableToTime") for o in offers]
    if not ends or any(e is None for e in ends):
        return None
    return max(ends)[:10]
```

- [ ] **Step 4: Run** `uv run pytest tests/test_justwatch.py tests/test_offers.py tests/test_core.py` → PASS.
- [ ] **Step 5: Commit** `"An Offer records when it leaves its Service (for #45)"`.

---

### Task 3: Schema v23 and the Films due a refresh

**Files:**
- Modify: `src/tvhub/db.py:194-263`, `src/tvhub/offers.py`
- Test: `tests/test_offers.py`, `tests/test_migration.py` (if it pins the v22 step, update it to v23)

**Interfaces:**
- Produces:
  - Tables: `offer_miss(film_id INTEGER PRIMARY KEY REFERENCES film(id), fetched_at TEXT NOT NULL)`; `offer_refresh(id INTEGER PRIMARY KEY, status TEXT NOT NULL CHECK (status IN ('running','ok','failed')), started_at TEXT NOT NULL, finished_at TEXT, refreshed INTEGER NOT NULL DEFAULT 0, error TEXT)`.
  - `@dataclass(frozen=True) class DueFilm: film_id: int; title: str; year: int | None; tmdb_id: int | None; justwatch_id: str | None`
  - `due(conn, now: str, limit: int) -> list[DueFilm]`
  - `store_miss(conn, film_id: int, now: str) -> None`

- [ ] **Step 1: Failing tests** (`tests/test_offers.py`), seeding films with `identity.find_or_create` and playlist/pool rows with `library` helpers already used in `tests/test_library.py` (`local_playlist_id` + `add_to_playlist`; for the pool, copy the `recommendation_pool` insert helper used in `tests/test_recommend.py`):

```python
def test_due_puts_playlist_films_before_pool_films_and_missing_before_oldest(conn) -> None:
    a = playlist_film(conn, "A", jw="jwA")  # stored, stale
    b = playlist_film(conn, "B", jw="jwB")  # never stored
    c = pool_film(conn, "C", jw="jwC")      # never stored
    d = playlist_film(conn, "D", jw="jwD")  # fresh
    offers.store(conn, "jwA", [], "2026-12-01T00:00:00+00:00")
    offers.store(conn, "jwD", [], NOW)
    assert [f.film_id for f in offers.due(conn, NOW, 10)] == [b, a, c]
    assert [f.film_id for f in offers.due(conn, NOW, 1)] == [b]


def test_due_skips_films_recently_unmatched(conn) -> None:
    e = playlist_film(conn, "E", jw=None)
    offers.store_miss(conn, e, NOW)
    assert offers.due(conn, NOW, 10) == []
    assert [f.film_id for f in offers.due(conn, EIGHT_DAYS_LATER, 10)] == [e]


def test_due_lists_a_film_once_when_in_two_playlists_and_the_pool(conn) -> None:
    ...  # same film in two playlists and the pool → one DueFilm
```

- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.** Add both tables to `SCHEMA`, `SCHEMA_VERSION = 23`, replace `_migrate`'s body with `pass` and its docstring line with `v23: offer_miss and offer_refresh (#64).` Then in `offers.py`:

```python
_DUE = """
WITH wanted AS (
    SELECT film_id, 0 AS tier FROM playlist_entry
    UNION ALL SELECT film_id, 1 FROM recommendation_pool
), ranked AS (SELECT film_id, MIN(tier) AS tier FROM wanted GROUP BY film_id)
SELECT f.id, f.title, f.year, f.tmdb_id, f.justwatch_id, o.fetched_at
FROM ranked r JOIN film f ON f.id = r.film_id
LEFT JOIN film_offer o ON o.justwatch_id = f.justwatch_id
LEFT JOIN offer_miss m ON m.film_id = f.id
WHERE (o.fetched_at IS NULL OR o.fetched_at <= :cutoff)
  AND (m.fetched_at IS NULL OR m.fetched_at <= :cutoff)
ORDER BY r.tier, o.fetched_at IS NOT NULL, o.fetched_at, f.id
LIMIT :limit
"""
```

`due` maps rows to `DueFilm`; `store_miss` upserts `offer_miss`.
- [ ] **Step 4: Run** `uv run pytest tests/test_offers.py tests/test_db.py tests/test_migration.py` → PASS.
- [ ] **Step 5: Commit** `"Schema v23: Films due an Offers refresh (#64)"`.

---

### Task 4: The refresh run and `POST /api/offers/refresh`

**Files:**
- Modify: `src/tvhub/offers.py`, `src/tvhub/core.py`, `src/tvhub/schemas.py`, `src/tvhub/api.py`
- Test: `tests/test_offers.py`, `tests/test_core.py`, `tests/test_api.py`

**Interfaces:**
- Produces:
  - `offers.OFFER_REFRESH_TIMEOUT = timedelta(minutes=10)`, `offers.OFFER_REFRESH_LIMIT = 100`
  - `offers.start_run(conn, now: str) -> int | None` — fails `running` rows started before `now - OFFER_REFRESH_TIMEOUT` (`error = 'refresh interrupted (server stopped)'`), returns `None` when a live run exists, else inserts a `running` row and returns its id.
  - `offers.finish_run(conn, run_id: int, now: str, refreshed: int, error: str | None) -> None` — status `ok` when `error is None` else `failed`.
  - `Hub.start_offer_refresh() -> int | None`, `Hub.run_offer_refresh(run_id: int) -> None`
  - `schemas.OfferRefresh(Schema): status: Literal["started", "running"]`
  - Route: `POST /api/offers/refresh -> OfferRefresh`

- [ ] **Step 1: Failing tests.**
  - `test_offers.py`: `start_run` returns an id, then `None` while live; with `now` 11 minutes later returns a new id and the old row reads `failed`.
  - `test_core.py` (env fixture; `StubJustWatch` with `jw_id="tm1"`): put the seeded film in the Watchlist with `hub.add_to_playlist`; `run_id = hub.start_offer_refresh(); hub.run_offer_refresh(run_id)`; assert `offers.fresh(conn, "tm1", NOW)` is not `None`, `hub.justwatch.find_calls` has one entry, and the run row is `ok` with `refreshed == 1`. Second test: `StubJustWatch(jw_id=None)` → no `film_offer` row, an `offer_miss` row, and a second run makes no `find_id` call. Third: a stub whose `title` raises `JustWatchError` for one film still stores the next film and ends `ok`.
  - `test_api.py`: `client.post("/api/offers/refresh").json() == {"status": "started"}` and, with a live run inserted first, `{"status": "running"}`.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.**

```python
# core.py (Hub)
def start_offer_refresh(self) -> int | None:
    with self._db() as conn:
        return offer_store.start_run(conn, self.now())

def run_offer_refresh(self, run_id: int) -> None:
    """Refresh the Offers of up to OFFER_REFRESH_LIMIT due Films, saving each as it arrives (ADR 0008)."""
    refreshed = 0
    try:
        with self._db() as conn:
            due = offer_store.due(conn, self.now(), offer_store.OFFER_REFRESH_LIMIT)
        for film in due:
            try:
                refreshed += self._refresh_film_offers(film)
            except JustWatchError as e:
                log.warning("Offers for film %d skipped: %s", film.film_id, e)
    except Exception as e:
        with self._db() as conn:
            offer_store.finish_run(conn, run_id, self.now(), refreshed, str(e))
        raise
    with self._db() as conn:
        offer_store.finish_run(conn, run_id, self.now(), refreshed, None)

def _refresh_film_offers(self, film: offer_store.DueFilm) -> int:
    jw_id = film.justwatch_id
    if jw_id is None:
        match = self.justwatch.find_id(film.title, film.year, film.tmdb_id)
        if match is None:
            with self._db() as conn:
                offer_store.store_miss(conn, film.film_id, self.now())
            return 0
        with self._db() as conn:
            conflicts = identity.attach(conn, film.film_id, justwatch_id=match.id)
        if conflicts:
            identity.log_conflicts(film.film_id, conflicts)
            return 0
        jw_id = match.id
    title = self.justwatch.title(jw_id)
    with self._db() as conn:
        offer_store.store(conn, jw_id, title.offers, self.now(), details=title.details, rentals=title.rentals)
    return 1
```

```python
# api.py
@app.post("/api/offers/refresh")
def refresh_offers(background: BackgroundTasks) -> OfferRefresh:
    run_id = hub.start_offer_refresh()
    if run_id is None:
        return OfferRefresh(status="running")
    background.add_task(hub.run_offer_refresh, run_id)
    return OfferRefresh(status="started")
```

Each `with self._db()` commits on exit (check `Database.connect`), so every Film is saved before the next JustWatch call.
- [ ] **Step 4: Run** `uv run pytest tests/test_offers.py tests/test_core.py tests/test_api.py tests/test_get_routes_read_only.py` → PASS.
- [ ] **Step 5: Commit** `"POST /api/offers/refresh refreshes due Films in the background (#64)"`.

---

### Task 5: Playlist entries carry `available`

**Files:**
- Modify: `src/tvhub/schemas.py:249-251`, `src/tvhub/core.py:355-380,720-746`
- Test: `tests/test_core.py`, `tests/test_api.py`

**Interfaces:**
- Consumes: `offers.fresh_many`, `library.links_by_tmdb`, `ranked_service_names`, `offered_services`.
- Produces: `PlaylistEntry.available: list[str] | None = None`; `Hub._service_names(offers: Sequence[StreamOffer], subscribed: list[str], links: list[Link], toutv: bool) -> list[str]`.

- [ ] **Step 1: Failing tests** (`test_core.py`, services `["tubi", "prime"]`): film A in the Watchlist with fresh stored `[Tubi, Netflix]` Offers → `available == ["Tubi"]` (use the name `rule_for("tubi").name` gives); film B with fresh `[Netflix]` → `[]`; film C never stored → `None`; film D stored 8 days before `now` → `None`. `test_api.py`: the playlist JSON has the `available` key.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.** Extract from `_search` (`core.py:369-378`) the one badge rule, used by both:

```python
def _service_names(self, offers, subscribed, links, toutv: bool) -> list[str]:
    """Subscribed services that offer the film, ranked, " VF" when French (the Lookup badge rule)."""
    offered = offered_services(offers)
    if toutv:
        offered.add("toutv")
    french = offered_services([o for o in offers if o.french_audio])
    return ranked_service_names(subscribed, links, offered, french=french)
```

`_search` calls it with `current + stored` links and `toutv = "toutv" in subscribed and hit.tmdb_id in toutv_film_ids`. `Hub.playlist`, after selecting `entries` (in the same connection): `stored = offer_store.fresh_many(conn, [e["justwatch_id"] for e in entries if e["justwatch_id"]], self.now())`, `links = library.links_by_tmdb(conn, {e["tmdb_id"] for e in entries if e["tmdb_id"]})`, `subscribed = library.subscribed_ids(conn)`; TOU.TV ids from `self._toutv_film_tmdb_ids()` (no fetch) when subscribed. Build each entry as `PlaylistEntry.from_row(e).model_copy(update={"available": ...})`, `None` when the film has no fresh Offers. Pluto's live content-id lookup is not called here (a GET must not hit Pluto per card); stored links cover ranking.
- [ ] **Step 4: Run** `uv run pytest tests/test_core.py tests/test_api.py tests/test_lookup.py tests/test_get_routes_read_only.py` → PASS.
- [ ] **Step 5: Commit** `"Playlist entries carry the Subscribed services that offer them (#64)"`.

---

### Task 6: The app shows the badge and starts the refresh

**Files:**
- Modify: `frontend/openapi.json`, `frontend/src/lib/api.gen.ts` (generated), `frontend/src/lib/api.ts:176-194`, `frontend/src/lib/Playlists.svelte:72,293-307`
- Test: `frontend/src/lib/Playlists.test.ts`

- [ ] **Step 1: Regenerate types:** `uv run tvhub openapi > frontend/openapi.json` (check the exact command in `.github/workflows/check.yml`), then `cd frontend && npm run gen:api`.
- [ ] **Step 2: Failing tests** in `Playlists.test.ts`, following its existing api mock: (a) an entry with `available: ['Tubi']` renders a badge with text `Tubi`; one with `[]` renders `Not on your services`; one with `null` renders no badge; (b) mounting calls `api.refreshOffers` once.
- [ ] **Step 3: Run** `npm test -- src/lib/Playlists.test.ts` → FAIL.
- [ ] **Step 4: Implement.** `api.ts`: `refreshOffers: () => call<OfferRefresh>('POST', '/api/offers/refresh'),` (import the generated type as the file does for others). `Playlists.svelte` `onMount`: `void api.refreshOffers().catch(() => {});` (the badge is best-effort; a failed refresh must not show an error on Playlists). `FilmCard`: add `availability={entry.available}`.
- [ ] **Step 5: Run** `npm test -- src/lib/Playlists.test.ts src/lib/filmCard.test.ts` and `npm run check` → PASS.
- [ ] **Step 6: Commit** `"Playlist cards show the Offers badge; opening Playlists refreshes Offers (#64)"`.

---

### Task 7: Verify on the phone

- [ ] Build a debug APK in the worktree (needs `frontend/android/local.properties` with `sdk.dir`), run the backend from the worktree against the Live database, then `pwsh frontend/scripts/emulator.ps1 -Apk frontend/android/app/build/outputs/apk/debug/app-debug.apk` (per CLAUDE.md, the branch build goes on the emulator: the phone's release install can't be replaced).
- [ ] Open Playlists → À voir; wait about a minute; pull to refresh; capture `adb exec-out screencap -p > <mktemp>.png` and look at it: cards show green service badges or "Not on your services"; Films not reached yet show none.
- [ ] Android release is deferred to after merge (the diff touches `src/**`).
