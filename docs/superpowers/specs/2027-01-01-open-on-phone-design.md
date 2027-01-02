# Open a film on the phone when no Roku is reachable — design

Ticket: #154. ADRs relied on: 0004 (backend schemas are the app contract), 0006 (reads don't change user state), 0007 (the side that acts owns the rule). Contradicts none.

## Classification

**Architectural.** Not a flag or a one-file fix: it adds a second launch mode (phone deep-link) beside the Roku launch, widens the `Plan` contract (ADR 0004), introduces a native dependency (`@capacitor/app-launcher`), and — to offer the phone only when the TV is *known* unreachable — splits one native TV status into two. It spans the backend (resolver, core, schemas) and the frontend (tv, App, Lookup, a new helper, package.json).

## Goal

When the phone knows the Roku is unreachable, the film's watch action opens the title in the streaming service's Android app via that service's own URL, replacing the Roku launch. When the Roku is reachable — or merely asleep, or its status unknown — behaviour is exactly as today.

## Owner decisions

- When the TV is unreachable, the plan button shows **only "Open on phone"**; it replaces the TV button.
- No **Play session** is recorded for a phone open; it is fire-and-forget.
- When the TV does not answer at all, "Open on phone" shows **and** the tap-to-wake banner stays, so an at-home TV with its network off can still be woken and played.
- **Follow-up (2027-01-01), owner-approved:** "Open on phone" also shows in **standby** (screen off but network up), alongside the tap-to-wake banner; the TV can still be turned on. It shows for **every service whose offer has a web link**, not just the five originally verified — the URL opens the service's app or its website. A resold channel (Crave/Shudder via Amazon or Apple TV) keeps the link only when its URL is the service's own, not the reseller's. A service with no link keeps the TV button.
- **Mobile data (owner-approved):** when the phone is on cellular data (not Wi-Fi), the home TV is unreachable by definition, so the poll reports `'unreachable'` at once — no probe, no re-discovery/subnet scan, no two-probe hold (the ten-second wrong-button delay this caused is gone). The network is re-checked every poll, so coming home brings the TV back without a refresh. Wi-Fi and an unknown type keep the normal path (a VPN over cellular reads 'cellular', a VPN over Wi-Fi reads 'wifi').

## Non-goals (v1)

- Casting (Chromecast); the user taps Cast inside the service's app themselves.
- Series/TV (tvhub is films-only, #75).
- Services not in `RULES` (Netflix, Paramount+, Starz, Criterion, …): they never produce a **Plan**, so they can't show "Open on phone". TOU.TV is not a JustWatch offer, so it never has a `target_url`; its plan keeps the TV button.
- Phone launch on the PC browser: "Open on phone" is Android-only; the browser keeps today's behaviour.

## Current behaviour (what still holds in the code)

- `StreamOffer.target_url` already carries the service's own URL per title (`src/tvhub/models.py:52`), populated from JustWatch `standardWebURL` (`src/tvhub/justwatch.py:108`).
- `resolver.links_from_offers` regexes that URL into a Roku `contentId` and discards the URL (`src/tvhub/resolver.py:297-305`); only `content_id`/`media_type` survive into the `content_link` table (`src/tvhub/db.py:45-48`, `src/tvhub/library.py:567-599`). `target_url` is never persisted and never reaches the app.
- `FilmDetail` (`src/tvhub/schemas.py:139-147`) returns `plans: list[Plan]`; `Plan` (`schemas.py:85-92`, `models.py:139-146`) has no `target_url`.
- `Lookup.svelte` renders one button per plan, "Play/Open on {service_name}", `disabled` when `nowPlaying.tvDown` (`frontend/src/lib/Lookup.svelte:222-226`); `play` routes to `tv.play` (`:82`).
- `capacitor.config.ts` exists; no app-launcher dependency is present (`frontend/package.json` has only `@capacitor/android|cli|core` and zeroconf).

Two "Files Impacted" entries drifted in name only:
- "`roku.ts` — TV-down detection (`tvDown`)" — `tvDown` lives in `nowPlayingStore.svelte.ts`, not `roku.ts`.
- "`capacitor.config.ts`" — the app-launcher plugin needs no `plugins` entry for `openUrl`; the real change is the dependency plus `npx cap sync`. No `capacitor.config.ts` edit.

## Design

### 1. Expose the per-service `target_url` (backend)

- New pure resolver helper `offer_target_urls(offers: list[StreamOffer]) -> dict[str, str]` that maps `rule.id -> target_url` for the first matching offer of **every service** whose offer carries a web URL — no allow-list. Unlike `links_from_offers` it does **not** require `url_re` to match (Crave's `url_re` is `(?!)` yet its crave.ca URL deep-links), so a web URL opens the service's app or site even when its Roku app can't deep-link. A resold channel (`amazoncrave`, `amazonshudder`, `appletvshudder`) is skipped only when its URL is the reseller's (`app.primevideo.com` / `tv.apple.com`); Shudder's resold channels carry Shudder's own `watch.shudder.com` URL and stay. The rule stays in the backend (ADR 0007); the frontend only checks "is there a URL".
- `Plan` gains `target_url: str | None = None` in both `models.py` (dataclass) and `schemas.py` (pydantic). Additive and optional; existing constructors (`_plan`, `rental_plan`, `_deep_link_plan`) are untouched.
- In `Hub.film` (`src/tvhub/core.py:481-490`), after `build_plans`, attach: `plans = [replace(p, target_url=urls.get(p.service_id)) for p in plans]` where `urls = offer_target_urls(offers)`. The offers are already in hand; nothing is persisted, and the read still writes nothing (ADR 0006).
- Regenerate `frontend/openapi.json` and `frontend/src/lib/api.gen.ts` (`tvhub openapi` + `npm run gen:api`), per ADR 0004. The generated `Plan` type gains an optional `target_url?: string | null`.

Why `Plan` carries the URL rather than a separate list: the button already iterates `detail.plans`, so the URL lands exactly where it is used; a parallel list would duplicate service ranking and invite drift (ADR 0007).

### 2. A native "unreachable" state (frontend, tv + App)

`tv.status()` currently collapses two different situations into one native state (`frontend/src/lib/tv.ts:118-133`):

- a reachable TV with its screen off (`power-mode != PowerOn`) → `'standby'`; and
- a TV whose device-info probe fails (network down / away from home) → the `catch` also returns `'standby'`, with the comment "unreachable means standby (wakeable)".

So today "away from home" is indistinguishable from "asleep". `nowPlayingStore.tvDown` is `tvStatus !== 'connected'` (`nowPlayingStore.svelte.ts:24-28`), which therefore also covers `'standby'` and `'not_set'` — exactly the states the coordinator flagged as "unknown / still being checked".

The design splits the `catch` branch into a genuine `'unreachable'` state (`tv.ts`):

```
} catch (e) {
  if (e instanceof RokuControlDisabled) return 'control_disabled';
  return 'unreachable';
}
```

`'standby'` then means only "reachable, screen off". This is the one behaviour change to an existing path, and it is the whole reason the phone option is trustworthy:

- **`'connected'`** — play on TV (today).
- **`'standby'`** (screen off, network up) — the wake banner + **"Open on phone"** (follow-up: the TV is still wakeable, and the user can open the film on the phone meanwhile).
- **`'unreachable'`** (probe failed) — "Open on phone".
- **`'not_set'`** (no device) — "No TV selected", **no** "Open on phone" (not *known* unreachable).
- **`'control_disabled'`** — "TV control disabled", no "Open on phone".
- **`null`** (first check not yet answered) — buttons behave as today; no "Open on phone" until the status resolves.

To preserve the wake path, `App.svelte` widens its wake affordances from `'standby'` to `'standby' || 'unreachable'`:

```
const wakeable = $derived(tvState === 'standby' || (isNative() && tvState === 'unreachable'));
const standbyWake = $derived(wakeable && tv.canWake());
```

`wakeable` is native-only for `'unreachable'` because the browser can't send WoL. The banner wording distinguishes the two: real standby keeps "The TV is in standby. Tap to turn it on.", while native `'unreachable'` reads "The TV isn't answering. Tap to turn it on." — true both away from home and with the TV fully off, and still tappable. `wake()` itself is unchanged: it already tries a `PowerOn` keypress, then Wake-on-LAN (`tv.ts:249-276`).

Two staleness guards make the `'unreachable'` signal trustworthy (added at Build):

- **Resume / device change.** `nowPlayingStore.invalidateTv()` sets `tvStatus = null`; it runs on `visibilitychange` (resume) and from Settings `onSaved` (device select/forget), before the next poll answers. So a stale `'unreachable'` never shows "Open on phone" while a fresh check is pending, and a tap always acts on a fresh status.
- **Transient probe failure.** `pollTv` requires two consecutive `'unreachable'` results before committing (one failed probe — already re-tried once in `withTv` — is held). A single blip can't flip a reachable TV to "Open on phone". After an invalidate (`null`), the first answer commits at once.
- **Mobile data.** `pollTv` checks `isOnMobileData()` (the Capacitor `@capacitor/network` plugin's `connectionType === 'cellular'`) before probing: on cellular it sets `'unreachable'` at once, skipping the probe, re-discovery and the two-probe hold. The check runs every poll, so the TV returns on its own when the phone re-joins Wi-Fi.

The residual ambiguity — "away from home" and "at home with the TV's network off" both fail the probe and look identical to the app — is accepted: both become `'unreachable'`, which shows "Open on phone" *and* keeps the wake banner, so the at-home user can still wake and play (see Risks).

### 3. Offer "Open on phone" (frontend, Lookup)

- `Lookup.svelte` derives `openOnPhoneReady = $derived(isNative() && (nowPlaying.tvStatus === 'unreachable' || nowPlaying.tvStatus === 'standby'))` and branches the plan loop: when ready and `plan.target_url` is set, the button reads "Open on phone" and calls a new `openOnPhone` helper; otherwise the existing TV button (disabled on `tvDown`) is shown unchanged. A plan with no `target_url` (a manual link, or a service with no web link) keeps the disabled TV button.
- New helper `frontend/src/lib/openOnPhone.ts` wrapping `AppLauncher.openUrl({ url })`. On Android, `openUrl` fires `ACTION_VIEW`, which the OS resolves through App Links to the installed app, else the browser — R3 falls out of the platform. Capacitor's `openUrl` does **not** reject when nothing can open the URL; it resolves `{ completed: boolean }` (checked in the plugin's `AppLauncherPlugin.java`, v9.0.3). `openOnPhone` throws only when `completed` is false, and that error is surfaced through the existing `lookup.error` banner — it is a plain `Error`, not `RokuUnreachable`, so `onTv` never routes it to the TV-problem handler.
- The browser never reaches this branch: `isNative()` is false there, and the browser's `mapBrowserStatus` (`tv.ts:114-116`) reports backend states that don't include a native `'unreachable'` in the way the Lookup condition needs — so the PC keeps today's behaviour by construction.

### 4. Native dependency

Add `@capacitor/app-launcher` to `frontend/package.json` (and `package-lock.json`), then `npx cap sync` to register it in the Android project. No `capacitor.config.ts` change.

## Data flow

1. User opens a film → `GET /api/films/{id}` returns `plans`, each phone-eligible service now with `target_url`.
2. `nowPlayingStore` polls `tv.status()` every 2 s and keeps `tvStatus` (and `tvDown`) current.
3. Android + `tvStatus` is `'unreachable'` or `'standby'` → button reads `plan.target_url` and calls `AppLauncher.openUrl`; Android opens the service's app at the title, or the browser.
4. Any other state → `tv.play` → `/api/films/{id}/play` → Roku launch, exactly as today (AC3/R4).

## Error handling

- First-run prompts (Tubi autoplay, Crave permission) may swallow the first deep-link (spike note). Tolerated: the button does nothing crash-worthy; the user taps again. No retry logic in v1.
- `target_url` missing → the plan keeps its TV-only button; no phone button is offered.
- `openUrl` resolving `completed: false` (no handler at all) → `openOnPhone` throws, surfaced as `lookup.error`, never as a TV problem.
- A transient probe failure no longer flips the button: the two-probe confirmation holds the previous status (see §2).

## Risks

- App Links depend on the service's manifest declaring the JustWatch URL host; the spike proved Prime/Crave/Disney+/Shudder/Tubi on device, but a service can change its URL scheme and silently break a deep link. Mitigation: `target_url` is re-fetched with every film open (fresh JustWatch offers), so nothing stale is cached.
- Splitting `'standby'`/`'unreachable'` changes one existing path; the two wake affordances (header banner and Remote Power button) must both widen to `'unreachable'` or an at-home user with the TV's network off loses wake+play. The plan covers both.
- "Open on phone" for a film on several subscribed services yields several identically-labelled buttons; the service is still unambiguous from context (each button was "Play/Open on {service}"). Copy can be revisited without a design change.

## Files that would change

Backend:
- `src/tvhub/resolver.py` — `PHONE_SERVICES` + `offer_target_urls`.
- `src/tvhub/models.py` — `Plan.target_url`.
- `src/tvhub/schemas.py` — `Plan.target_url`.
- `src/tvhub/core.py` — attach `target_url` in `Hub.film`.

Frontend:
- `frontend/src/lib/tv.ts` — `nativeStatus` `catch` returns `'unreachable'`.
- `frontend/src/App.svelte` — `wakeable` derivation; widen `standbyWake`/`downMessage`/Remote `standby`; invalidate on Settings save.
- `frontend/src/lib/nowPlayingStore.svelte.ts` — `invalidateTv()` and the two-probe `'unreachable'` confirmation.
- `frontend/src/lib/Lookup.svelte` — branch the plan buttons on `openOnPhoneReady`.
- `frontend/src/lib/openOnPhone.ts` (new) — `AppLauncher.openUrl` wrapper.
- `frontend/package.json` / `package-lock.json` — `@capacitor/app-launcher`.
- `frontend/openapi.json` + `frontend/src/lib/api.gen.ts` — regenerated (ADR 0004).

Overlap note: #89 reworks `Lookup.svelte` and #232 makes the PC browser control the Roku. This ticket touches `Lookup.svelte`'s plan-button block, `tv.ts`'s status `catch` and `App.svelte`'s wake derivations; it does not touch the browser remote path. It is likely built before #89, which should rebase onto this branch's `Lookup.svelte`.

## Testing

- Backend unit: `offer_target_urls` returns one URL per service with a web link (including Crave, whose `url_re` never matches, and Apple TV/NFB), skips a resold channel whose URL is the reseller's, and keeps a resold channel with the service's own URL (Shudder); `Hub.film` returns `target_url` on the tubi/prime plans and `None` on a manual-only link.
- Contract: `openapi.json`/`api.gen.ts` regenerated; CI `check.yml` green (exit code, not grep).
- Frontend (Vitest): `nativeStatus` returns `'unreachable'` (not `'standby'`) when a remembered TV stops answering, and still `'standby'` when its screen is off; `App.svelte` shows the wake banner for `'unreachable'` with a known device; `Lookup.svelte` renders "Open on phone" only when `isNative()` and `tvStatus === 'unreachable'` and `plan.target_url` is set, calls the helper with the URL, and keeps the disabled TV button otherwise.
- On device (owner, after Build): away from the TV (or TV off), open a Prime film — the button reads "Open on phone" and opens the Prime app at the title (AC1); repeat for Crave/Disney+/Shudder/Tubi (AC2); with the TV reachable the Roku launch is unchanged (AC3); on a title whose service app is absent, the URL opens in the browser without an error (AC4).

## Open questions (resolved by owner)

1. Record a **Play session** on phone open — decided: no.
2. Replace vs add alongside the TV button — decided: replace.
3. Which services get the button — decided (follow-up): every service whose offer has a web link; a service without a link keeps the TV button; a resold channel keeps its link only when the URL is the service's own.
4. Standby — decided (follow-up): show "Open on phone" in standby too, keeping the wake banner.
