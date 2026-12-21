# Remembered devices across networks (#73) — design

## Goal

Every Roku TV tvhub has ever discovered is remembered across app restarts and network
switches, grouped by a user-labelled location, and selectable — so moving between home
and Mom's Home no longer means re-discovering the TV. MAC is the device's identity; IP is
an ephemeral cache.

## Current state

- `settings.ts` holds one `tvIp` + `tvName` — the only notion of "the TV".
- `devices.ts` (#71) already caches `{ mac, ip, name, lastSeen }` per MAC in
  `localStorage` key `tvhub.devices`, but `rememberDevice` deletes any *other* MAC's
  record that shares the same IP (`d.ip !== ip`), so a recycled DHCP lease can erase a
  device — and its MAC, the only way to wake a sleeping TV.
- `discover()` / `confirm()` return `{ ip, name }`; model and MAC are read from
  `device-info` and dropped.
- `roku()` reads `tvIp` directly; `withTv` re-discovers once on `RokuUnreachable` and
  matches by name; `nativeStatus()` and `wake()` read `deviceAt(tvIp)` for the MAC.
- No SSID-reading plugin is installed; there is no notion of "which network I'm on".

## 1. Data model (`devices.ts`)

One record per MAC. IP is demoted to a cache that may go stale.

```ts
type Device = {
  mac: string;          // identity (lowercase, colon-separated)
  name: string;         // display name, seeded from device-info, user-renamable
  model: string | null; // model-name, informational
  location: string;     // user label for grouping ("Home", "Mom's Home"); "" = Unknown
  ip: string | null;    // last-known IP; null once stale
  lastSeen: number;     // epoch ms
};
```

- `loadDevices()` maps old #71 records to the new shape with defaults
  (`location: ''`, `model: null`), so existing caches load unchanged.
- `rememberDevice(ip, info)` becomes an **upsert**: set `ip`, `name`, `model`,
  `lastSeen` for that MAC; then clear `ip` on any *other* record that held the same IP
  (the lease was recycled, that device is no longer there). The older record keeps its
  MAC, name, location and lastSeen — it is marked stale, never deleted.
- `deviceAt(ip)` is removed (ambiguous once IP is a cache). Add:
  - `deviceByMac(mac)` — lookup by identity.
  - `upsertDevice(device)` — used by discovery and manual confirm.
  - `updateDevice(mac, patch)` — rename / set location.
  - `forgetDevice(mac)` — remove a record.
- `name` is written only while it is empty — i.e. at creation, or to fill in a device
  first seen with no reported name. Once non-empty, re-discovery never rewrites it, so
  a user rename survives. Re-discovery always refreshes `ip`, `model` and `lastSeen`.

## 2. Selection (`settings.ts`, `tv.ts`)

`tvIp`/`tvName` become `tvMac` — the selected device's identity.

- `settings.ts`: `Settings = { baseUrl, token, tvMac }`. On load, if `tvMac` is unset
  but a legacy `tvIp` is present, resolve `tvMac` from the stored record whose `ip`
  matches, then drop the legacy fields. A user with no cached MAC simply re-runs
  "Find TV".
- `tv.ts`: a new `currentDevice()` resolves the selected `Device` from
  `deviceByMac(tvMac)`. `roku()` gets its IP from `currentDevice()?.ip`; if there is no
  IP yet (fresh selection or stale), `withTv` re-discovers first.
- `withTv` keeps its single-retry contract but matches the re-discovery result by
  **MAC** (reliable) instead of name, updates the device's `ip`, and retries.
- `choose(device)` writes `tvMac = device.mac` and upserts the record.
- `nativeStatus()` and `wake()` read the selected device by MAC; `wake()` still fails
  with the existing message when there is no MAC to send WoL to (now only possible for
  a legacy selection that never captured a MAC).

## 3. Discovery (`discovery.ts`)

`confirm(ip, http)` returns `{ ip, name, model, mac }` instead of dropping model/MAC.
`FoundTv` gains `model` and `mac`. `discover()` is otherwise unchanged.

## 4. UI (`Settings.svelte`)

The "TV" card becomes a device manager:

- **Current device** line: selected device's name, location and status.
- **Known devices** list, grouped by `location` (devices with `location === ''` under
  "Unknown"), each row showing name, location, a status dot, IP, and *Use / Edit /
  Forget*.
- **Find TV** (unchanged flow): each found TV is upserted into the store (so it
  persists), auto-selected when there is one, otherwise listed for choice. Choosing one
  upserts and selects it.
- **Manual IP** entry: confirm → upsert by MAC → select.
- **Location prompt**: the first time a *new* MAC is saved (Find or manual IP), ask
  "Which network is this?" — a blank field with the existing labels as one-tap chips
  (e.g. "Home", "Mom's Home") plus free text. Never auto-filled with a guessed name;
  skip leaves the device under Unknown. Re-discovering a known MAC never prompts.
- **Device name**: fully automatic (reported name), never asked.
- **Edit**: one small form setting *Name* and *Location* (rename + group).
- **Forget**: removes the record; clears selection if it was current.

Status per list row: `online` (device-info answered, power on), `standby` (answered,
power-mode off), `unreachable` (no answer). The *selected* device keeps #71's exact
semantics — unreachable with a known MAC still shows standby and keeps Power enabled.

## Out of scope

- Per-device Wake-on-LAN from the list (wake remains the selected device's Power action,
  #71's path).
- Auto-detecting the network by subnet or SSID; grouping is by user label only.
- Device status that probes every known device in the background (status is read when
  the device screen opens, not continuously).

## Testing

Vitest (frontend), existing suites extended:

- Store: upsert adds a new MAC; re-seeing a MAC updates IP/model/lastSeen; a second MAC
  on a recycled IP clears the first record's `ip` but keeps its MAC/name/location; old
  #71 records load with defaults; rename/forget.
- Discovery: `confirm` returns `model` and `mac`; non-Roku still rejected.
- Selection: legacy `tvIp` migrates to `tvMac`; selecting a device whose IP went stale
  re-discovers by MAC and reconnects; `wake()` uses the selected device's MAC.
- UI: a found device is upserted and persists after reload; forget clears the current
  selection; the location prompt appears only for a new MAC and groups the device under
  the chosen label.

Field acceptance (two networks, real TV on each) is manual and out of scope for this
session; the "connect to a saved device whose IP went stale" path is covered by unit
tests and the emulator.
