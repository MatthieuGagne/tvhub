# Device & service settings in the shared DB (#122 + #4) — design

## Goal

Promote the durable parts of the phone's local state into the shared Turso database so it
survives a reinstall and is shared across devices:

- **#122** — the remembered-device store (#73) becomes durable: `name` / `location` / `model`
  per MAC live in the backend, `ip` / `lastSeen` stay phone-local.
- **#4** — the streaming services are chosen and ordered from the phone instead of the two
  `services` lists in the config files. The `service` table becomes the sole source of truth,
  used by every device and by Cloud Run.

Both interlock on one pattern: the phone reads the TV directly (only it can), then pushes the
durable fields to the shared DB through authed endpoints.

## Current state

- `service` table already exists: `id, name, roku_channel_id, subscribed, priority`. Startup
  (`library.sync_services`) upserts every `RULES` entry and rewrites `subscribed`/`priority` from
  the config `services` list — so `config.toml` and `deploy/cloud.config.toml` must match.
- `Hub.subscribed` is a tuple captured at construction (from config) and cached; `search`,
  `film_detail` and `RecommendationEngine` all read it. In remote mode the phone controls the TV,
  so `resolve_channels` (which reads `/query/apps`) only ever runs on the direct-mode PC.
- `RULES` (resolver.py) is the complete known-services list; each rule has `id`, `name`,
  `channel_id` (only `crave` is `None`), `app_name_re`, and `url_re` (`"(?!)"` = open-channel
  only, i.e. no deep link).
- Phone: `devices.ts` holds `{ mac, name, model, location, ip, lastSeen }` per MAC in
  `localStorage`; `RokuClient.apps()`/`deviceInfo()` read the TV directly; `api.ts` `request()`
  supports only `GET`/`POST`/`DELETE`.
- Auth already gates every `/api/` route via the `api_token` Bearer middleware.

## 1. Device table & API (#122)

### 1.1 Schema (migration v6)

```sql
CREATE TABLE IF NOT EXISTS device (
    mac         TEXT PRIMARY KEY,
    name        TEXT,
    location    TEXT,
    model       TEXT,
    updated_at  TEXT NOT NULL
);
```

`mac` is the identity, normalised by the phone (lowercase, colon-separated). `updated_at` is
`utcnow()` on every write. Bump `SCHEMA_VERSION` to 6; add `migrate_v6` (create the table) and
the `version < 6` gate, plus the table in `SCHEMA` for fresh databases.

### 1.2 Endpoints

| Route | Body / result |
|---|---|
| `GET /api/devices` | `[{ mac, name, location, model, updated_at }]` |
| `PUT /api/devices/{mac}` | `{ name?, location?, model? }` → upsert (partial), returns the record |
| `DELETE /api/devices/{mac}` | `{ deleted: mac }` |

`Hub` gains `devices()`, `upsert_device(mac, …)`, `delete_device(mac)`; `library` gains
`list_devices`, `upsert_device` (INSERT … ON CONFLICT(mac) DO UPDATE, `COALESCE` on each optional
field), `delete_device`.

### 1.3 Phone sync

`ip`/`lastSeen` and the `tvMac` selection stay phone-local forever. The durable fields
(`name`/`location`/`model`) are pushed fire-and-forget on every mutation — discover, rename,
set location, forget — and reconciled on load:

- **On load** (app start, and again when Settings opens): `GET /api/devices`, merge into the
  local store — backend wins for `name`/`location`/`model`, the phone keeps `ip`/`lastSeen`.
- **On mutation**: `upsertDevice`/`updateDevice` → `PUT /api/devices/{mac}`; `forgetDevice` →
  `DELETE /api/devices/{mac}`. A failed push is silent; the next load reconciles it.

Sync lives in a new `devices-sync.ts` (or `tv.ts`) so `devices.ts` stays a pure, testable
localStorage store. It needs `baseUrl`+`token` from `settings.ts`.

## 2. Services become DB-authoritative (#4)

### 2.1 Config

- Remove `services` from `config.toml`, `deploy/cloud.config.toml`, `config.example.toml`, and
  the `Config.services` field / `load_config` read.
- `DEFAULT_SERVICES` (config.py) stays as the first-run seed only.

### 2.2 Startup

`library.sync_services(conn, RULES, seed)` changes from "rewrite subscribed/priority from config"
to:

1. Upsert every rule's `name` and `roku_channel_id` (keep the existing `COALESCE` so a resolved
   channel id is never clobbered).
2. Seed `subscribed`/`priority` from `seed` **only when no row is `subscribed = 1`** (a fresh
   database). Existing databases keep their current 15 services untouched.

`Hub` no longer takes a `subscribed` sequence; `make_hub` stops passing `config.services`.

### 2.3 Reading `subscribed` at runtime

`subscribed` becomes a per-request DB read instead of a cached tuple:

- Add `library.subscribed_ids(conn) -> list[str]` (`WHERE subscribed = 1 ORDER BY priority, id`).
- `Hub.search` and `Hub.film_detail` read `subscribed_ids` from the connection they already open.
- `RecommendationEngine` drops its `subscribed` constructor arg and reads `subscribed_ids` from
  the DB at the start of `refresh` (replacing the `self.subscribed` uses in availability
  filtering).

### 2.4 Endpoints

| Route | Body / result |
|---|---|
| `GET /api/services` | `[{ id, name, channel_id, app_name_re, deep_linkable, subscribed, priority }]` for every `RULES` entry, enriched with DB state |
| `PUT /api/services` | `{ services: [{ id, channel_id? }] }` (ordered) → validate ids against `RULES`, set `subscribed`/`priority`, report matched channel ids, return the saved list |

- `deep_linkable` = `url_re != "(?!)"` (can deep-link into the film; otherwise open-channel only).
- `channel_id` on a PUT item is optional; when present, `set_channel_id` stores it. This lets the
  phone resolve `crave` (and any other `channel_id = None` rule) in remote mode without the PC
  ever running.
- New `library.set_subscribed(conn, ids)` (clear all, then set `subscribed=1, priority=index`
  for the ordered ids).

## 3. Services UI (Settings)

A new "Streaming services" card in `Settings.svelte`, shown only in native (phone) mode:

- **Fresh reads on every connection**: the card re-reads `/query/apps` from the selected TV each
  time it opens (and on device change) — no caching.
- Fetches `GET /api/services` (known services + current selection + order).
- Matches installed apps to rules **client-side** via `app_name_re` (the patterns are simple
  anchors, portable to a JS `RegExp`).
- Shows the TV's installed apps, each labelled "plays directly" / "opens the app" / "tvhub can't
  launch films here" (no matching rule). Known services are toggleable and ordered; saving sends
  `PUT /api/services` with the ordered ids plus each matched `channel_id`.

## 4. Frontend API client

`request()` gains `PUT`. New helpers: `getDevices`, `upsertDevice`, `deleteDevice`,
`getServices`, `setServices`, with matching types.

## Error handling

- `PUT /api/services` with an unknown id → `ValueError` → 400 `bad_request` (existing handler).
- Device upsert of an empty patch → no-op write is fine; `updated_at` still refreshes.
- Phone sync failures are silent and reconciled on the next load (fire-and-forget).
- App-list read fails (TV unreachable) → the services card shows the existing saved selection
  with the installed status unknown/blank, and a "TV unreachable" hint.

## Testing

- **Backend (pytest)**: `migrate_v6` creates the device table on a v5 DB; `sync_services` seeds
  only on a fresh DB and never clobbers an existing selection; `set_subscribed`/`subscribed_ids`
  round-trip order; `upsert_device` partial-upserts and preserves unset fields; services
  `GET`/`PUT` endpoints (validation, channel-id reporting) via `TestClient`.
- **Frontend (Vitest)**: device sync merge (backend wins `name`/`location`/`model`, keeps local
  `ip`/`lastSeen`); fire-and-forget push on rename/forget; services client-side `app_name_re`
  matching against a sample app list; order save body includes matched channel ids.

## Out of scope

- PC UI for devices or services (PC keeps `config.toml`).
- Per-user auth (single-user app).
- Per-device Wake-on-LAN from the list, and any per-network auto-detection (unchanged from #73).
