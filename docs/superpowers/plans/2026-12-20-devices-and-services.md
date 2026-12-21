# Device & Service Settings Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Promote the phone's durable device records (#122) and the service selection (#4) into the shared Turso database, chosen from the phone instead of the config files.

**Architecture:** Two new authed endpoints families (`/api/devices`, `/api/services`) backed by a new `device` table (migration v6) and the existing `service` table, which becomes the sole source of truth for `subscribed`/`priority`. `Hub` reads `subscribed` from the DB per request instead of a construction-time tuple; the phone reads `/query/apps` fresh on every connection, matches apps to services client-side, and pushes both durable device fields and the ordered service selection fire-and-forget.

**Tech Stack:** Python 3.13 + FastAPI + SQLite (Turso via `libsql`); Svelte 5 (runes) + Capacitor; pytest; Vitest (happy-dom).

**Spec:** `docs/superpowers/specs/2026-12-20-devices-and-services-design.md`

## Global Constraints

- Backend tests run with `uv run pytest <path>`; frontend tests with `cd frontend && npx vitest run <path>`; type check with `cd frontend && npm run check`.
- Backend API: every `/api/` route is already behind the `api_token` Bearer middleware (`api.py`). New routes need no extra auth.
- Schema version gate lives in `db.init_schema` (`if version < N: migrate_vN(conn)`); `SCHEMA_VERSION` must be bumped with each new migration.
- MAC identity is the phone-normalised form: lowercase, colon-separated (`aa:bb:cc:dd:ee:ff`).
- `RULES` (resolver.py) is the complete known-services list; `rule.url_re == "(?!)"` means open-channel only (not deep-linkable).
- Fire-and-forget phone pushes must swallow failures (`.catch(() => {})`); reconciliation happens on the next load.
- Do not change `devices.ts` into an HTTP module — keep it a pure localStorage store; sync lives in `devices-sync.ts`.

---

### Task 1: Device table migration (v6)

**Files:**
- Modify: `src/tvhub/db.py` (add table to `SCHEMA`, add `migrate_v6`, bump `SCHEMA_VERSION`, add gate)
- Test: `tests/test_migration.py`

**Interfaces:**
- Consumes: existing `SCHEMA`, `SCHEMA_VERSION = 5`, `init_schema` gate pattern.
- Produces: `SCHEMA_VERSION = 6`; `device(mac TEXT PRIMARY KEY, name TEXT, location TEXT, model TEXT, updated_at TEXT NOT NULL)`.

- [ ] **Step 1: Write the failing test**

Append to `tests/test_migration.py`:

```python
def test_v5_db_migrates_to_v6_with_device_table(tmp_path: Path) -> None:
    db.connect(tmp_path / "t.db").close()
    conn = db.connect(tmp_path / "t.db")
    conn.execute("UPDATE schema_version SET version = 5")
    conn.commit()
    conn.close()
    conn = db.connect(tmp_path / "t.db")
    assert conn.execute("SELECT version FROM schema_version").fetchone()[0] == 6
    assert conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'device'").fetchone() is not None
    conn.execute(
        "INSERT INTO device (mac, name, updated_at) VALUES ('aa:bb:cc:dd:ee:ff', 'Salon', '2026-12-20T00:00:00+00:00')"
    )
    assert conn.execute("SELECT name FROM device WHERE mac = 'aa:bb:cc:dd:ee:ff'").fetchone()[0] == "Salon"
```

- [ ] **Step 2: Run it to confirm it fails**

Run: `uv run pytest tests/test_migration.py::test_v5_db_migrates_to_v6_with_device_table -v`
Expected: FAIL (`no such table: device` / `version` is 5).

- [ ] **Step 3: Add the table, migration and gate**

In `src/tvhub/db.py`:

Add the `device` table to `SCHEMA` (right after the `service` table block):

```sql
CREATE TABLE IF NOT EXISTS device (
    mac TEXT PRIMARY KEY,
    name TEXT,
    location TEXT,
    model TEXT,
    updated_at TEXT NOT NULL
);
```

Change `SCHEMA_VERSION = 5` → `SCHEMA_VERSION = 6`.

Add after `migrate_v5`:

```python
def migrate_v6(conn: Any) -> None:
    """Add the device table for backend-stored device records (issue #122)."""
    conn.execute(
        """CREATE TABLE IF NOT EXISTS device (
            mac TEXT PRIMARY KEY,
            name TEXT,
            location TEXT,
            model TEXT,
            updated_at TEXT NOT NULL
        )"""
    )
    conn.execute("UPDATE schema_version SET version = 6")
```

Add the gate in `init_schema`, after the `version < 5` gate:

```python
    if version < 6:
        migrate_v6(conn)
```

- [ ] **Step 4: Run the migration tests**

Run: `uv run pytest tests/test_migration.py -v`
Expected: PASS (the fresh-db, legacy-db, idempotency tests now assert version 6 automatically).

- [ ] **Step 5: Commit**

```bash
git add src/tvhub/db.py tests/test_migration.py
git commit -m "feat(db): device table migration v6 (#122)"
```

---

### Task 2: Device library functions, Hub methods, endpoints

**Files:**
- Modify: `src/tvhub/library.py`, `src/tvhub/core.py`, `src/tvhub/api.py`
- Test: `tests/test_library.py`, `tests/test_api.py`

**Interfaces:**
- Produces (library): `list_devices(conn) -> list[dict]`, `upsert_device(conn, mac, *, name=None, location=None, model=None, now: str) -> None`, `delete_device(conn, mac) -> None`.
- Produces (Hub): `devices() -> list[dict]`, `upsert_device(mac, name, location, model) -> dict`, `delete_device(mac) -> None`.
- Produces (API): `GET /api/devices`, `PUT /api/devices/{mac}` (body `{name?, location?, model?}`), `DELETE /api/devices/{mac}`.

- [ ] **Step 1: Write the failing library tests**

Append to `tests/test_library.py` (uses the existing `NOW`/`LATER` constants and `conn` fixture):

```python
def test_device_upsert_and_list(conn) -> None:
    with conn:
        library.upsert_device(conn, "aa:bb:cc:dd:ee:ff", name="Salon", location="Home", model="Sharp", now=NOW)
    rows = library.list_devices(conn)
    assert len(rows) == 1
    assert (rows[0]["name"], rows[0]["location"], rows[0]["model"]) == ("Salon", "Home", "Sharp")
    with conn:
        library.upsert_device(conn, "aa:bb:cc:dd:ee:ff", location="Mom's Home", now=LATER)
    row = library.list_devices(conn)[0]
    assert (row["name"], row["location"], row["model"], row["updated_at"]) == ("Salon", "Mom's Home", "Sharp", LATER)


def test_device_delete(conn) -> None:
    with conn:
        library.upsert_device(conn, "aa:bb:cc:dd:ee:ff", now=NOW)
        library.delete_device(conn, "aa:bb:cc:dd:ee:ff")
    assert library.list_devices(conn) == []
```

- [ ] **Step 2: Run to confirm they fail**

Run: `uv run pytest tests/test_library.py::test_device_upsert_and_list tests/test_library.py::test_device_delete -v`
Expected: FAIL (`module 'tvhub.library' has no attribute 'upsert_device'`).

- [ ] **Step 3: Implement the library functions**

Add to `src/tvhub/library.py` (near `get_service`/`set_channel_id`):

```python
def list_devices(conn: sqlite3.Connection) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT mac, name, location, model, updated_at FROM device ORDER BY mac"
    )]


def upsert_device(
    conn: sqlite3.Connection,
    mac: str,
    *,
    name: str | None = None,
    location: str | None = None,
    model: str | None = None,
    now: str,
) -> None:
    conn.execute(
        """INSERT INTO device (mac, name, location, model, updated_at) VALUES (?, ?, ?, ?, ?)
           ON CONFLICT(mac) DO UPDATE SET
             name = COALESCE(excluded.name, device.name),
             location = COALESCE(excluded.location, device.location),
             model = COALESCE(excluded.model, device.model),
             updated_at = excluded.updated_at""",
        (mac, name, location, model, now),
    )


def delete_device(conn: sqlite3.Connection, mac: str) -> None:
    conn.execute("DELETE FROM device WHERE mac = ?", (mac,))
```

- [ ] **Step 4: Run the library tests**

Run: `uv run pytest tests/test_library.py -v`
Expected: PASS.

- [ ] **Step 5: Write the failing API test**

Append to `tests/test_api.py`:

```python
def test_devices_endpoints(setup) -> None:
    client, _ = setup
    assert client.get("/api/devices").json() == []
    r = client.put("/api/devices/aa:bb:cc:dd:ee:ff", json={"name": "Salon", "location": "Home", "model": "Sharp"})
    assert r.status_code == 200
    assert r.json()["name"] == "Salon"
    assert client.get("/api/devices").json()[0]["mac"] == "aa:bb:cc:dd:ee:ff"
    r = client.put("/api/devices/aa:bb:cc:dd:ee:ff", json={"location": "Mom's Home"})
    assert r.json()["name"] == "Salon" and r.json()["location"] == "Mom's Home"
    assert client.delete("/api/devices/aa:bb:cc:dd:ee:ff").json() == {"deleted": "aa:bb:cc:dd:ee:ff"}
    assert client.get("/api/devices").json() == []
```

- [ ] **Step 6: Run to confirm it fails**

Run: `uv run pytest tests/test_api.py::test_devices_endpoints -v`
Expected: FAIL (404, no route).

- [ ] **Step 7: Add Hub methods and routes**

In `src/tvhub/core.py`, add (near the `remote` section):

```python
    def devices(self) -> list[dict]:
        with self._db() as conn:
            return library.list_devices(conn)

    def upsert_device(self, mac: str, name: str | None, location: str | None, model: str | None) -> dict:
        with self._db() as conn:
            library.upsert_device(conn, mac, name=name, location=location, model=model, now=self.now())
            row = conn.execute(
                "SELECT mac, name, location, model, updated_at FROM device WHERE mac = ?", (mac,)
            ).fetchone()
        return dict(row)

    def delete_device(self, mac: str) -> None:
        with self._db() as conn:
            library.delete_device(conn, mac)
```

In `src/tvhub/api.py`, add a body model (near the other `BaseModel`s):

```python
class DeviceBody(BaseModel):
    name: str | None = None
    location: str | None = None
    model: str | None = None
```

Add routes (near the `remote` routes):

```python
    @app.get("/api/devices")
    def devices() -> list[dict]:
        return hub.devices()

    @app.put("/api/devices/{mac}")
    def upsert_device(mac: str, body: DeviceBody) -> dict:
        return hub.upsert_device(mac, body.name, body.location, body.model)

    @app.delete("/api/devices/{mac}")
    def delete_device(mac: str) -> dict:
        hub.delete_device(mac)
        return {"deleted": mac}
```

- [ ] **Step 8: Run the API tests**

Run: `uv run pytest tests/test_api.py::test_devices_endpoints -v`
Expected: PASS.

- [ ] **Step 9: Commit**

```bash
git add src/tvhub/library.py src/tvhub/core.py src/tvhub/api.py tests/test_library.py tests/test_api.py
git commit -m "feat: device CRUD in library, Hub and API (#122)"
```

---

### Task 3: `sync_services` seeds only on a fresh DB; add `subscribed_ids` / `set_subscribed`

**Files:**
- Modify: `src/tvhub/library.py`
- Test: `tests/test_library.py`

**Interfaces:**
- Produces: `sync_services(conn, rules, seed)` — upserts name/channel_id for every rule, seeds `subscribed`/`priority` from `seed` only when no row is `subscribed = 1`.
- Produces: `subscribed_ids(conn) -> list[str]`, `set_subscribed(conn, ids: Sequence[str]) -> None`.

- [ ] **Step 1: Rewrite the two existing tests**

In `tests/test_library.py`, replace `test_sync_services_subscription_and_priority` with:

```python
def test_sync_services_seeds_only_on_fresh_db(conn) -> None:
    tubi = library.get_service(conn, "tubi")
    assert (tubi.subscribed, tubi.priority, tubi.channel_id) == (True, 0, "41468")
    # A second sync with a different seed must NOT clobber the existing selection.
    with conn:
        library.sync_services(conn, RULES, ["prime"])
    assert library.get_service(conn, "tubi").subscribed is True
    assert library.get_service(conn, "prime").subscribed is False


def test_set_subscribed_orders_and_clears(conn) -> None:
    with conn:
        library.set_subscribed(conn, ["crave", "tubi"])
    assert [s.id for s in library.list_services(conn, subscribed_only=True)] == ["crave", "tubi"]
    assert library.get_service(conn, "tubi").priority == 1
    with conn:
        library.set_subscribed(conn, [])
    assert library.list_services(conn, subscribed_only=True) == []
    assert library.get_service(conn, "tubi").priority == 1000
```

Keep `test_sync_services_rejects_unknown` and `test_sync_services_keeps_discovered_channel` unchanged (their semantics hold under the new contract).

- [ ] **Step 2: Run to confirm they fail**

Run: `uv run pytest tests/test_library.py::test_sync_services_seeds_only_on_fresh_db tests/test_library.py::test_set_subscribed_orders_and_clears -v`
Expected: FAIL (`set_subscribed` missing; old `sync_services` semantics wrong).

- [ ] **Step 3: Rewrite `sync_services` and add the new functions**

In `src/tvhub/library.py`, replace `sync_services` with:

```python
def sync_services(conn: sqlite3.Connection, rules: Sequence[ServiceRule], seed: Sequence[str]) -> None:
    known = {r.id for r in rules}
    unknown = [s for s in seed if s not in known]
    if unknown:
        raise ValueError(f"unknown service(s) in seed: {', '.join(unknown)}; known: {', '.join(sorted(known))}")
    for rule in rules:
        conn.execute(
            """INSERT INTO service (id, name, roku_channel_id, subscribed, priority) VALUES (?, ?, ?, 0, 1000)
               ON CONFLICT(id) DO UPDATE SET
                 name = excluded.name,
                 roku_channel_id = COALESCE(excluded.roku_channel_id, service.roku_channel_id)""",
            (rule.id, rule.name, rule.channel_id),
        )
    if conn.execute("SELECT 1 FROM service WHERE subscribed = 1 LIMIT 1").fetchone() is None:
        set_subscribed(conn, seed)


def subscribed_ids(conn: sqlite3.Connection) -> list[str]:
    return [r["id"] for r in conn.execute(
        "SELECT id FROM service WHERE subscribed = 1 ORDER BY priority, id"
    )]


def set_subscribed(conn: sqlite3.Connection, ids: Sequence[str]) -> None:
    conn.execute("UPDATE service SET subscribed = 0, priority = 1000")
    for i, service_id in enumerate(ids):
        conn.execute("UPDATE service SET subscribed = 1, priority = ? WHERE id = ?", (i, service_id))
```

- [ ] **Step 4: Run the library tests**

Run: `uv run pytest tests/test_library.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/tvhub/library.py tests/test_library.py
git commit -m "feat(library): service table is the source of truth (#4)"
```

---

### Task 4: Remove config `services`; `Hub` reads `subscribed` from the DB

**Files:**
- Modify: `src/tvhub/config.py`, `src/tvhub/cli/common.py`, `src/tvhub/core.py`, `src/tvhub/recommend.py`
- Test: `tests/test_api.py`, `tests/test_recommend.py`

**Interfaces:**
- Consumes: `library.sync_services(conn, rules, seed)`, `library.subscribed_ids(conn)` (Task 3).
- Produces: `Hub(..., seed_services: Sequence[str] = DEFAULT_SERVICES, ...)` (renamed from `subscribed`; the 5th positional still binds), `Hub._subscribed() -> list[str]`; `RecommendationEngine(db_path, justwatch, tmdb, llm, config, *, now, turso)` (no `subscribed`).

- [ ] **Step 1: Remove `services` from config and the config files**

In `src/tvhub/config.py`, delete the `services: tuple[str, ...] = DEFAULT_SERVICES` field from the `Config` dataclass and delete the `services=tuple(data.get("services", defaults.services)),` line from `load_config`'s returned `Config(...)`. Keep `DEFAULT_SERVICES` at module level.

Remove the `services` list from the three config files (the key is now ignored by `load_config`, so removal is cosmetic but keeps the files honest):

- `config.example.toml` — delete the two comment lines and `services = ["tubi", "prime", "crave"]`.
- `config.toml` (git-ignored, local) — delete the comment and the `services = ["crave", "shudder", …]` line.
- `deploy/cloud.config.toml` — delete the `services = […]` line and rewrite the leading comment from "`services` MUST match the PC's config.toml…" to "Service selection lives in the shared Turso database (chosen from the phone)."

- [ ] **Step 2: Stop passing config services in `make_hub`**

In `src/tvhub/cli/common.py`, change the `Hub(...)` call to drop the `config.services` positional (the 5th positional argument):

```python
def make_hub(config: Config) -> Hub:
    return Hub(
        config.db_path, make_letterboxd(config), make_justwatch(config), lambda: make_roku(config),
        toutv=make_toutv(),
        tmdb=make_tmdb(config),
        deepseek=DeepSeekClient(model=config.recommend.model),
        recommend_config=config.recommend,
        turso=config.turso,
        letterboxd_sync=config.letterboxd_sync,
        roku_mode=config.roku_mode,
    )
```

- [ ] **Step 3: Rename `Hub`'s param and make `subscribed` DB-derived**

In `src/tvhub/core.py`:

Change the `from .config import RecommendConfig, RokuMode, TursoConfig` import to add `DEFAULT_SERVICES`:

```python
from .config import DEFAULT_SERVICES, RecommendConfig, RokuMode, TursoConfig
```

In `Hub.__init__`, rename the parameter `subscribed: Sequence[str]` → `seed_services: Sequence[str] = DEFAULT_SERVICES` and the attribute `self.subscribed = tuple(subscribed)` → `self.seed_services = tuple(seed_services)`. Remove `self.subscribed` from the `RecommendationEngine(...)` construction (it becomes `RecommendationEngine(db_path, justwatch, self.tmdb, llm, rec_config, now=now, turso=turso)`).

In `startup`, change the `sync_services` call:

```python
    def startup(self) -> None:
        with self._db() as conn:
            library.sync_services(conn, RULES, self.seed_services)
        ...
```

Add a helper (near `_require_direct`):

```python
    def _subscribed(self) -> list[str]:
        with self._db() as conn:
            return library.subscribed_ids(conn)
```

- [ ] **Step 4: Replace runtime `self.subscribed` reads in `search`/`film`/`_offer_links`**

In `search`, add `subscribed = self._subscribed()` right after `query = query.strip()`'s guard, then replace the three `self.subscribed` uses (`"toutv" in self.subscribed` ×2, `rank_services(self.subscribed, …)`) with `subscribed`.

In `_offer_links`, change the signature to `def _offer_links(self, offers: list, subscribed: Sequence[str]) -> dict[str, tuple[str, str]]:` and replace `"pluto" in self.subscribed` with `"pluto" in subscribed`.

In `film`, add `subscribed = self._subscribed()` immediately before `offered = offered_services(offers)`, replace `"toutv" in self.subscribed` with `"toutv" in subscribed`, change `self._offer_links(offers)` to `self._offer_links(offers, subscribed)`, and change `where_to_watch(offers, offered, self.subscribed)` to `where_to_watch(offers, offered, subscribed)`.

Verify no `self.subscribed` reference remains in `core.py` (grep `self.subscribed`).

- [ ] **Step 5: Drop `subscribed` from `RecommendationEngine`**

In `src/tvhub/recommend.py`:

Remove the `subscribed: Sequence[str]` parameter from `RecommendationEngine.__init__` and delete `self.subscribed = tuple(subscribed)`.

Add a helper next to `_db`:

```python
    def _subscribed_ids(self) -> list[str]:
        with self._db() as conn:
            return library.subscribed_ids(conn)
```

In `run_refresh(self, batch_id: int)`, add `subscribed = self._subscribed_ids()` as the first statement, and replace the `self.subscribed` reference inside the `available` closure with `subscribed`:

```python
            available_ids = tuple(sid for sid in resolved.available if sid in subscribed)
```

- [ ] **Step 6: Update the one test fixture that constructs these objects by keyword**

No change to the `Hub(...)` test fixtures: every one passes its service list as the 5th positional, which now binds to `seed_services`, and every fixture calls `hub.startup()` (which seeds the DB via `sync_services`). `test_api.py`, `test_core.py`, `test_remote_mode.py`, `test_cli.py` etc. keep their existing `["tubi"]` / `["toutv", "tubi"]` / `services or ["tubi"]` positionals unchanged.

In `tests/test_recommend.py`, remove `subscribed=["tubi"],` from the `RecommendationEngine(...)` construction in the engine fixture (the DB is already seeded by the following `library.sync_services(conn, RULES, ["tubi"])`):

- [ ] **Step 7: Run the affected backend tests**

Run: `uv run pytest tests/test_api.py tests/test_recommend.py tests/test_library.py tests/test_remote_mode.py tests/test_core.py -v`
Expected: PASS. (If a keyword caller `subscribed=` surfaces, `grep -rn "subscribed=" tests src` and fix it.)

- [ ] **Step 8: Commit**

```bash
git add src/tvhub/config.py src/tvhub/cli/common.py src/tvhub/core.py src/tvhub/recommend.py tests/test_api.py tests/test_recommend.py
git commit -m "feat: subscribed reads from DB; drop config services (#4)"
```

---

### Task 5: Services endpoints

**Files:**
- Modify: `src/tvhub/core.py`, `src/tvhub/api.py`
- Test: `tests/test_api.py`

**Interfaces:**
- Produces (Hub): `services() -> list[dict]`, `set_services(ids: Sequence[str], channels: Mapping[str, str]) -> list[dict]`.
- Produces (API): `GET /api/services`, `PUT /api/services` (body `{services: [{id, channel_id?}]}`).

- [ ] **Step 1: Write the failing test**

Append to `tests/test_api.py`:

```python
def test_services_endpoints(setup) -> None:
    client, _ = setup
    services = client.get("/api/services").json()
    tubi = next(s for s in services if s["id"] == "tubi")
    assert tubi["subscribed"] is True and tubi["deep_linkable"] is True and tubi["channel_id"] == "41468"
    crave = next(s for s in services if s["id"] == "crave")
    assert crave["deep_linkable"] is False
    r = client.put("/api/services", json={"services": [{"id": "crave", "channel_id": "12"}, {"id": "tubi"}]})
    assert r.status_code == 200
    assert [s["id"] for s in r.json() if s["subscribed"]] == ["crave", "tubi"]
    assert next(s for s in r.json() if s["id"] == "crave")["channel_id"] == "12"
    r = client.put("/api/services", json={"services": [{"id": "netflix"}]})
    assert (r.status_code, r.json()["error"]) == (400, "bad_request")
```

- [ ] **Step 2: Run to confirm it fails**

Run: `uv run pytest tests/test_api.py::test_services_endpoints -v`
Expected: FAIL (404, no route).

- [ ] **Step 3: Add Hub methods**

In `src/tvhub/core.py`, add `Mapping` to the `collections.abc` import (already imports `Callable, Iterator, Sequence`), then add near `remote_context`:

```python
    def services(self) -> list[dict]:
        with self._db() as conn:
            states = {s.id: s for s in library.list_services(conn)}
        out = []
        for rule in RULES:
            st = states.get(rule.id)
            out.append({
                "id": rule.id,
                "name": rule.name,
                "channel_id": st.channel_id if st else rule.channel_id,
                "app_name_re": rule.app_name_re,
                "deep_linkable": rule.url_re != "(?!)",
                "subscribed": st.subscribed if st else False,
                "priority": st.priority if st else 1000,
            })
        return out

    def set_services(self, ids: Sequence[str], channels: Mapping[str, str]) -> list[dict]:
        known = {r.id for r in RULES}
        unknown = [s for s in ids if s not in known]
        if unknown:
            raise ValueError(f"unknown service(s): {', '.join(unknown)}")
        with self._db() as conn:
            library.set_subscribed(conn, ids)
            for service_id, channel_id in channels.items():
                library.set_channel_id(conn, service_id, channel_id)
        return self.services()
```

- [ ] **Step 4: Add the routes**

In `src/tvhub/api.py`, add body models:

```python
class ServiceItem(BaseModel):
    id: str
    channel_id: str | None = None


class ServicesBody(BaseModel):
    services: list[ServiceItem]
```

Add routes (near the `remote` routes):

```python
    @app.get("/api/services")
    def services() -> list[dict]:
        return hub.services()

    @app.put("/api/services")
    def set_services(body: ServicesBody) -> list[dict]:
        ids = [it.id for it in body.services]
        channels = {it.id: it.channel_id for it in body.services if it.channel_id}
        return hub.set_services(ids, channels)
```

- [ ] **Step 5: Run the API tests**

Run: `uv run pytest tests/test_api.py::test_services_endpoints -v`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add src/tvhub/core.py src/tvhub/api.py tests/test_api.py
git commit -m "feat: services list/update endpoints (#4)"
```

---

### Task 6: Frontend API client — PUT + device/service helpers

**Files:**
- Modify: `frontend/src/lib/api.ts`
- Test: `frontend/src/lib/api.test.ts`

**Interfaces:**
- Produces: `request`/`call` accept `'PUT'`; new types `DeviceRecord`, `ServiceInfo`, `ServiceSave`; `api.devices`, `api.upsertDevice`, `api.deleteDevice`, `api.services`, `api.setServices`.

- [ ] **Step 1: Add the types**

In `frontend/src/lib/api.ts`, near the other types, add:

```ts
export type DeviceRecord = {
  mac: string;
  name: string | null;
  location: string | null;
  model: string | null;
  updated_at: string;
};
export type ServiceInfo = {
  id: string;
  name: string;
  channel_id: string | null;
  app_name_re: string;
  deep_linkable: boolean;
  subscribed: boolean;
  priority: number;
};
export type ServiceSave = { id: string; channel_id?: string };
```

- [ ] **Step 2: Add `PUT` to the request plumbing**

Change `request`'s method union and `call`'s union to include `'PUT'`:

```ts
async function request<T>(method: 'GET' | 'POST' | 'PUT' | 'DELETE', path: string, body?: BodyInit, contentType?: string): Promise<T> {
```

```ts
const call = <T>(method: 'GET' | 'POST' | 'PUT' | 'DELETE', path: string, body?: unknown) =>
  request<T>(method, path, body === undefined ? undefined : JSON.stringify(body), body === undefined ? undefined : 'application/json');
```

- [ ] **Step 3: Add the `api` methods**

Add to the `api` object (before `MESSAGES`):

```ts
  devices: () => call<DeviceRecord[]>('GET', '/api/devices'),
  upsertDevice: (mac: string, body: { name?: string | null; location?: string | null; model?: string | null }) =>
    call<DeviceRecord>('PUT', `/api/devices/${encodeURIComponent(mac)}`, body),
  deleteDevice: (mac: string) => call<{ deleted: string }>('DELETE', `/api/devices/${encodeURIComponent(mac)}`),
  services: () => call<ServiceInfo[]>('GET', '/api/services'),
  setServices: (services: ServiceSave[]) => call<ServiceInfo[]>('PUT', '/api/services', { services }),
```

- [ ] **Step 4: Write the failing test**

In `frontend/src/lib/api.test.ts` (matching the existing `vi.stubGlobal('fetch', …)` + `Response` style, and reusing the already-imported `saveSettings`), add:

```ts
it('sends PUT for upsertDevice', async () => {
  saveSettings({ baseUrl: 'https://x.run.app', token: 'tok' });
  const fetchMock = vi.fn().mockResolvedValue(
    new Response('{"mac":"aa:bb:cc:dd:ee:ff","name":"Salon","location":null,"model":null,"updated_at":"x"}', { status: 200 }),
  );
  vi.stubGlobal('fetch', fetchMock);
  await api.upsertDevice('aa:bb:cc:dd:ee:ff', { name: 'Salon' });
  const [url, init] = fetchMock.mock.calls[0];
  expect(url).toBe('https://x.run.app/api/devices/aa:bb:cc:dd:ee:ff');
  expect(init.method).toBe('PUT');
  expect(JSON.parse(init.body)).toEqual({ name: 'Salon' });
});
```

- [ ] **Step 5: Run the frontend tests + type check**

Run: `cd frontend && npx vitest run src/lib/api.test.ts`
Expected: PASS.
Run: `cd frontend && npm run check`
Expected: no errors.

- [ ] **Step 6: Commit**

```bash
git add frontend/src/lib/api.ts frontend/src/lib/api.test.ts
git commit -m "feat(api): PUT support and device/service helpers (#122, #4)"
```

---

### Task 7: Device sync (merge + fire-and-forget push)

**Files:**
- Modify: `frontend/src/lib/devices.ts`, `frontend/src/lib/Settings.svelte`, `frontend/src/App.svelte`
- Create: `frontend/src/lib/devices-sync.ts`
- Test: `frontend/src/lib/devices.test.ts`, `frontend/src/lib/devices-sync.test.ts`

**Interfaces:**
- Consumes: `api.devices`, `api.upsertDevice`, `api.deleteDevice` (Task 6).
- Produces: `devices.mergeRemoteDevices(remote)`; `devices-sync.syncDevices()`, `pushDevice(mac)`, `pushForget(mac)`.

- [ ] **Step 1: Add `mergeRemoteDevices` to `devices.ts`**

In `frontend/src/lib/devices.ts`, after `updateDevice`, add:

```ts
/** Merge backend device rows into the store: backend wins name/location/model, phone keeps ip/lastSeen. */
export function mergeRemoteDevices(remote: { mac: string; name: string | null; location: string | null; model: string | null }[]): void {
  const local = loadDevices();
  const remoteByMac = new Map(remote.map((r) => [r.mac, r]));
  const merged = local.map((d) => {
    const r = remoteByMac.get(d.mac);
    if (!r) return d;
    return { ...d, name: r.name ?? d.name, location: r.location ?? d.location, model: r.model ?? d.model };
  });
  for (const r of remote) {
    if (!merged.some((d) => d.mac === r.mac)) {
      merged.push({ mac: r.mac, name: r.name ?? '', model: r.model ?? null, location: r.location ?? '', ip: null, lastSeen: 0 });
    }
  }
  save(merged);
}
```

- [ ] **Step 2: Write the `devices.ts` test**

Add to `frontend/src/lib/devices.test.ts`:

```ts
import { mergeRemoteDevices } from './devices';

it('merges backend devices, backend winning durable fields', () => {
  rememberDevice('192.168.1.66', info());
  mergeRemoteDevices([
    { mac: 'd8:31:34:aa:bb:cc', name: 'Renamed', location: 'Home', model: 'Sharp' },
    { mac: 'aa:bb:cc:dd:ee:ff', name: 'Other', location: "Mom's Home", model: 'TCL' },
  ]);
  expect(deviceByMac('d8:31:34:aa:bb:cc')).toMatchObject({ name: 'Renamed', location: 'Home', model: 'Sharp', ip: '192.168.1.66' });
  expect(deviceByMac('aa:bb:cc:dd:ee:ff')).toMatchObject({ name: 'Other', location: "Mom's Home", ip: null });
});
```

- [ ] **Step 3: Create `devices-sync.ts`**

```ts
import { api } from './api';
import { deviceByMac, mergeRemoteDevices } from './devices';

/** Pull backend devices into the local store. Backend wins durable fields; failures are silent. */
export async function syncDevices(): Promise<void> {
  try {
    mergeRemoteDevices(await api.devices());
  } catch {
    /* offline or unauthed: reconcile on the next load */
  }
}

/** Fire-and-forget push of one device's durable fields. */
export function pushDevice(mac: string): void {
  const d = deviceByMac(mac);
  if (!d) return;
  void api.upsertDevice(mac, { name: d.name, location: d.location, model: d.model }).catch(() => {});
}

export function pushForget(mac: string): void {
  void api.deleteDevice(mac).catch(() => {});
}
```

- [ ] **Step 4: Write `devices-sync.test.ts`**

Create `frontend/src/lib/devices-sync.test.ts`:

```ts
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { deviceByMac, rememberDevice, updateDevice } from './devices';
import { pushDevice, pushForget, syncDevices } from './devices-sync';

vi.mock('./api', () => ({
  api: { devices: vi.fn(), upsertDevice: vi.fn(), deleteDevice: vi.fn() },
}));

import { api } from './api';

const info = () => ({ 'network-type': 'wifi', 'wifi-mac': 'D8:31:34:AA:BB:CC', 'user-device-name': 'Salon' });

beforeEach(() => { localStorage.clear(); vi.clearAllMocks(); });

describe('devices-sync', () => {
  it('merges backend devices, keeping local ip/lastSeen', async () => {
    rememberDevice('192.168.1.66', info());
    (api.devices as any).mockResolvedValue([
      { mac: 'd8:31:34:aa:bb:cc', name: 'Renamed', location: 'Home', model: 'Sharp', updated_at: 'x' },
    ]);
    await syncDevices();
    expect(deviceByMac('d8:31:34:aa:bb:cc')).toMatchObject({ name: 'Renamed', location: 'Home', ip: '192.168.1.66' });
  });

  it('pushes durable fields on mutation', () => {
    rememberDevice('192.168.1.66', info());
    updateDevice('d8:31:34:aa:bb:cc', { name: 'Salon', location: 'Home' });
    pushDevice('d8:31:34:aa:bb:cc');
    expect(api.upsertDevice).toHaveBeenCalledWith('d8:31:34:aa:bb:cc', { name: 'Salon', location: 'Home', model: null });
  });

  it('pushes forget to the backend', () => {
    pushForget('d8:31:34:aa:bb:cc');
    expect(api.deleteDevice).toHaveBeenCalledWith('d8:31:34:aa:bb:cc');
  });

  it('swallows a failed pull', async () => {
    (api.devices as any).mockRejectedValue(new Error('offline'));
    await expect(syncDevices()).resolves.toBeUndefined();
  });
});
```

- [ ] **Step 5: Run the frontend tests**

Run: `cd frontend && npx vitest run src/lib/devices.test.ts src/lib/devices-sync.test.ts`
Expected: PASS.

- [ ] **Step 6: Wire sync into the app**

In `frontend/src/App.svelte`: import `syncDevices` from `./lib/devices-sync`, and add `void syncDevices();` as the first line inside the existing `onMount(() => { ... })`.

In `frontend/src/lib/Settings.svelte`: import `pushDevice`, `pushForget`, `syncDevices` from `./devices-sync`; in `refresh()` add `void syncDevices();`; in `pick(f)` after `tv.choose(f)` add `pushDevice(f.mac);`; in `findTv()` after each `upsertDevice({ ... })` in the found loop add `pushDevice(t.mac);`; in `saveLocation`/`saveEdit` after the `updateDevice(...)` call add `pushDevice(prompting.mac)` / `pushDevice(editing.mac)`; in `forget(d)` after `tv.forget(d.mac)` add `pushForget(d.mac)`. Do **not** add pushes to `tv.ts`'s polling/re-discovery paths (those refresh `ip`/`lastSeen`, not durable fields).

- [ ] **Step 7: Type check and commit**

Run: `cd frontend && npm run check`
Expected: no errors.

```bash
git add frontend/src/lib/devices.ts frontend/src/lib/devices-sync.ts frontend/src/lib/devices.test.ts frontend/src/lib/devices-sync.test.ts frontend/src/lib/Settings.svelte frontend/src/App.svelte
git commit -m "feat: phone syncs devices to the backend (#122)"
```

---

### Task 8: Services UI in Settings

**Files:**
- Modify: `frontend/src/lib/tv.ts`, `frontend/src/lib/Settings.svelte`
- Create: `frontend/src/lib/services.ts`
- Test: `frontend/src/lib/services.test.ts`

**Interfaces:**
- Consumes: `api.services`, `api.setServices` (Task 6).
- Produces: `tv.installedApps(): Promise<{ id: string; name: string }[]>`; `services.ruleForApp(appName, services)`, `services.matchInstalledApps(apps, services)`, `services.servicesSaveBody(order, services, apps)`.

- [ ] **Step 1: Add `tv.installedApps`**

In `frontend/src/lib/tv.ts`, add to the `tv` export object (near `apps`):

```ts
  async installedApps(): Promise<{ id: string; name: string }[]> {
    if (!isNative()) return [];
    return withTv((r) => r.apps());
  },
```

- [ ] **Step 2: Create `services.ts`**

```ts
import type { ServiceInfo } from './api';

export type InstalledApp = { id: string; name: string };

export function ruleForApp(appName: string, services: ServiceInfo[]): ServiceInfo | undefined {
  for (const s of services) {
    try {
      if (new RegExp(s.app_name_re).test(appName)) return s;
    } catch {
      /* malformed pattern: ignore */
    }
  }
  return undefined;
}

/** Map each installed app to the known service it matches; returns serviceId -> channelId. */
export function matchInstalledApps(apps: InstalledApp[], services: ServiceInfo[]): Map<string, string> {
  const matched = new Map<string, string>();
  for (const app of apps) {
    const rule = ruleForApp(app.name, services);
    if (rule && !matched.has(rule.id)) matched.set(rule.id, app.id);
  }
  return matched;
}

export function servicesSaveBody(
  order: string[],
  services: ServiceInfo[],
  apps: InstalledApp[],
): { services: { id: string; channel_id?: string }[] } {
  const channels = matchInstalledApps(apps, services);
  return { services: order.map((id) => (channels.has(id) ? { id, channel_id: channels.get(id) } : { id })) };
}
```

- [ ] **Step 3: Write `services.test.ts`**

```ts
import { describe, expect, it } from 'vitest';
import { matchInstalledApps, ruleForApp, servicesSaveBody } from './services';
import type { ServiceInfo } from './api';

const services: ServiceInfo[] = [
  { id: 'tubi', name: 'Tubi', channel_id: '41468', app_name_re: '^Tubi', deep_linkable: true, subscribed: false, priority: 1000 },
  { id: 'crave', name: 'Crave', channel_id: null, app_name_re: '^Crave', deep_linkable: false, subscribed: false, priority: 1000 },
  { id: 'plex', name: 'Plex', channel_id: '13535', app_name_re: '^Plex - Free', deep_linkable: true, subscribed: false, priority: 1000 },
];

describe('services matching', () => {
  it('matches an installed app to its rule', () => {
    expect(ruleForApp('Crave', services)?.id).toBe('crave');
    expect(ruleForApp('Netflix', services)).toBeUndefined();
  });

  it('maps installed apps to channel ids', () => {
    const apps = [
      { id: '12', name: 'Crave' },
      { id: '41468', name: 'Tubi' },
      { id: '13535', name: 'Plex - Free' },
    ];
    const matched = matchInstalledApps(apps, services);
    expect(matched.get('crave')).toBe('12');
    expect(matched.get('tubi')).toBe('41468');
    expect(matched.get('plex')).toBe('13535');
  });

  it('builds the save body with reported channel ids', () => {
    const apps = [{ id: '12', name: 'Crave' }, { id: '41468', name: 'Tubi' }];
    expect(servicesSaveBody(['crave', 'tubi'], services, apps)).toEqual({
      services: [{ id: 'crave', channel_id: '12' }, { id: 'tubi', channel_id: '41468' }],
    });
  });
});
```

- [ ] **Step 4: Run the helper tests**

Run: `cd frontend && npx vitest run src/lib/services.test.ts`
Expected: PASS.

- [ ] **Step 5: Add the services card to `Settings.svelte`**

Script additions (after the existing state, before `refresh`):

```ts
  import { matchInstalledApps, ruleForApp, servicesSaveBody, type InstalledApp } from './services';
  import type { ServiceInfo } from './api';

  let services = $state<ServiceInfo[]>([]);
  let installedApps = $state<InstalledApp[]>([]);
  let serviceOrder = $state<string[]>([]);
  let servicesNote = $state<string | null>(null);
  let servicesBusy = $state(false);

  async function loadServices() {
    servicesNote = null;
    try {
      services = await api.services();
      serviceOrder = services.filter((s) => s.subscribed).sort((a, b) => a.priority - b.priority).map((s) => s.id);
    } catch (e) {
      servicesNote = describe(e);
    }
    if (currentTv?.ip) {
      try {
        installedApps = await tv.installedApps();
      } catch {
        installedApps = [];
        servicesNote = 'TV unreachable; showing saved services.';
      }
    } else {
      installedApps = [];
    }
  }

  async function saveServices() {
    if (servicesBusy) return;
    servicesBusy = true;
    servicesNote = null;
    try {
      services = await api.setServices(servicesSaveBody(serviceOrder, services, installedApps).services);
      servicesNote = 'Saved.';
    } catch (e) {
      servicesNote = describe(e);
    } finally {
      servicesBusy = false;
    }
  }

  function toggleService(id: string) {
    serviceOrder = serviceOrder.includes(id) ? serviceOrder.filter((s) => s !== id) : [...serviceOrder, id];
  }

  function moveService(id: string, dir: -1 | 1) {
    const i = serviceOrder.indexOf(id);
    const j = i + dir;
    if (i < 0 || j < 0 || j >= serviceOrder.length) return;
    const next = [...serviceOrder];
    [next[i], next[j]] = [next[j], next[i]];
    serviceOrder = next;
  }
```

Call `void loadServices();` inside the existing `onMount` (after `refresh()`).

Template addition, inside the `{#if native}` block after the TV card (`</div>` of `.card.tv`) and before `{#if tvNote}`:

```svelte
    <div class="card services">
      <span class="muted">Streaming services</span>
      <p class="muted">Apps on this TV, refreshed on every connection. Pick and order what tvhub uses.</p>
      <button type="button" onclick={() => void loadServices()} disabled={servicesBusy}>Refresh apps</button>
      {#if installedApps.length > 0}
        <ul class="apps">
          {#each installedApps as app (app.id)}
            {@const rule = ruleForApp(app.name, services)}
            <li>
              <span>{app.name}</span>
              <span class="muted">{rule ? (rule.deep_linkable ? 'plays directly' : 'opens the app') : "tvhub can't launch films here"}</span>
              {#if rule}
                <label><input type="checkbox" checked={serviceOrder.includes(rule.id)} onchange={() => toggleService(rule.id)}> use</label>
              {/if}
            </li>
          {/each}
        </ul>
      {:else}
        <p class="muted">No apps read yet. Connect to the TV and refresh.</p>
      {/if}
      {#if serviceOrder.length > 0}
        <ol class="order">
          {#each serviceOrder as id (id)}
            <li>
              <span>{services.find((s) => s.id === id)?.name ?? id}</span>
              <button type="button" onclick={() => moveService(id, -1)}>↑</button>
              <button type="button" onclick={() => moveService(id, 1)}>↓</button>
            </li>
          {/each}
        </ol>
      {/if}
      <button class="primary" type="button" onclick={() => void saveServices()} disabled={servicesBusy}>Save services</button>
      {#if servicesNote}<p class="muted">{servicesNote}</p>{/if}
    </div>
```

Add a minimal `<style>` block rule (or reuse existing `.card`, `.muted`, `.row` classes; add spacing for `.apps li`/`.order li` only if `npm run check` or visual review needs it).

- [ ] **Step 6: Type check and full frontend tests**

Run: `cd frontend && npm run check`
Expected: no errors.
Run: `cd frontend && npm test`
Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add frontend/src/lib/tv.ts frontend/src/lib/services.ts frontend/src/lib/services.test.ts frontend/src/lib/Settings.svelte
git commit -m "feat: choose and order services from Settings (#4)"
```

---

### Final integration check

- [ ] **Step 1: Run the full backend suite**

Run: `uv run pytest`
Expected: PASS.

- [ ] **Step 2: Run the full frontend suite + check**

Run: `cd frontend && npm test && npm run check`
Expected: PASS, no type errors.

- [ ] **Step 3: Manual smoke (emulator)**

Run: `pwsh frontend/scripts/emulator.ps1`
Expected: Settings shows the device list synced from the backend and the "Streaming services" card reads apps on the connected TV; saving the order persists across an app restart.
