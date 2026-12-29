# Offers on Playlist cards — design

Ticket: #64 (folds in #214). ADRs: 0003, 0004, 0005, 0006, 0007, 0008.

## Goal

Every **Playlist** card shows the same badge as Lookup and Recommended: the **Subscribed services** that offer the **Film**, or "Not on your services". A card whose **Offers** are unknown or stale shows no badge.

## Non-goals

- Diary cards show no badge.
- No Leaving soon shelf (#45); this change only records the date an **Offer** ends so #45 can use it.
- No scheduled job: the refresh runs only when the app asks for it.

## 1. Offers module (`src/tvhub/offers.py`)

Owns the `film_offer` table, its JSON encoding and its expiry (ADR 0005, #214), as `tmdb_meta` does for TMDB metadata. Callers never see JSON or `fetched_at` strings.

- `OFFER_TTL = 7 days`: one expiry for every reader (film screen, recommendations, Similar, Playlists). The recommendation **Pool**'s own `pool_max_age_days` keeps governing which Pool films are re-gathered; reads of `film_offer` go through this module.
- `fresh(conn, justwatch_id, now) -> StoredOffers | None` and `fresh_many(conn, ids, now) -> dict[str, StoredOffers]`: stored **Offers** fetched within `OFFER_TTL`, typed (`StreamOffer` list, rentals, details).
- `store(conn, justwatch_id, offers, *, rentals=None, details=None, now)`: upsert; rentals and details left `None` keep the stored ones (today's `COALESCE` behaviour).
- `due(conn, now, limit) -> list[DueFilm]`: Films in any Playlist, then Films in the **Pool**, whose Offers are missing or older than `OFFER_TTL`, missing first, then oldest; Films already tried and unresolvable within the TTL are skipped (see 3).

`library.put_film_offer`, `get_film_offer*` and the `_dump_*/_load_*` helpers in `core.py` are deleted; every caller (`core.py` film screen, `recommend.py`, `similar.py`) moves to this module. `tests/test_sql_ownership.py` lists `offers.py` as an owner.

## 2. Leaving date on an Offer

`StreamOffer` gains `available_to: date | None`, parsed from JustWatch's `availableToTime` (requested in the `_TITLE` and `_SEARCH` queries). It is stored inside the existing Offers JSON; no column. Nothing displays it yet. JustWatch may leave it empty for Canada; that is #45's concern.

## 3. Refresh

`POST /api/offers/refresh` (a write, ADR 0006) returns at once with the run's state and, when no run is live, starts a background task through the request's `BackgroundTasks`.

- A run is a row in a new `offer_refresh` table: `id`, `status` (`running|ok|failed`), `started_at`, `finished_at`, `refreshed` count, `error`.
- A live run is `running` and younger than `OFFER_REFRESH_TIMEOUT` (10 min); a call during a live run starts nothing. An older `running` row counts as stalled and is marked failed by the next call (ADR 0008).
- The task takes `due(limit=100)` and, per Film: resolves a missing `justwatch_id` with `find_id` and records it through `identity`, fetches `title`, and `store`s the result immediately, so a stopped run loses at most the Film in hand. A Film JustWatch can't match is recorded as tried (fetched with no Offers, keyed by film) so it isn't retried until `OFFER_TTL` passes.
- JustWatch calls keep the shared client's 2 req/s limiter. One JustWatch error on a Film is skipped; a run ends `failed` only on an error outside a single Film.

The app calls the endpoint when the Playlists tab opens, ignoring its response.

## 4. Playlist entries

`PlaylistEntry` gains `available: list[str] | None` in `schemas.py`; `openapi.json` and `api.gen.ts` are regenerated (ADR 0004).

- `Hub.playlist` reads `offers.fresh_many` for the page's Films and builds each list with the existing `ranked_service_names` rule (subscribed services, deep links, VF), the same as Lookup. The rule stays in the backend (ADR 0007).
- `None`: no fresh Offers (unknown or older than `OFFER_TTL`), no badge. `[]`: "Not on your services".
- `GET /api/playlists/{id}` writes nothing (ADR 0006).
- `Playlists.svelte` passes `availability={entry.available}` to `FilmCard`, which already renders both cases.

## 5. Lookup and the film screen

Both keep writing fetched Offers, now through `offers.store`, so opening or looking up a Film refreshes its stored Offers.

## 6. Schema

`SCHEMA_VERSION` 22 → 23: the `offer_refresh` table and the film-keyed record of unresolvable Films; one upgrade step (ADR 0003).

## Testing

- `offers.due`: playlist Films before Pool Films, missing before oldest, fresh and recently-unresolvable Films excluded, limit honoured.
- `offers.fresh_many`: Offers older than 7 days are not returned; round-trip keeps rentals/details and `available_to`.
- Refresh: stores each Film as it goes; a second call during a live run starts nothing; a stalled run is marked failed and a new one starts; an unmatched Film is not retried within the TTL.
- Playlist entry: `available` is `None` for missing/stale Offers, `[]` for Offers on no Subscribed service, names otherwise.
- `available_to` parsed from a JustWatch response fixture.
- `test_get_routes_read_only` still passes.
- Frontend: playlist card shows the badge; verified on the phone after a refresh on À voir.
