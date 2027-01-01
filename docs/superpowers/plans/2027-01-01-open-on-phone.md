# Open a film on the phone when no Roku is reachable — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** When the Android app knows the Roku is unreachable, a film's watch action opens the title in the service's Android app (else the browser) via that service's own URL, replacing the Roku launch.

**Architecture:** The backend exposes each phone-eligible service's `target_url` on the `Plan` it already returns; the phone adds a genuine `'unreachable'` TV status (split from `'standby'`) so it can tell "away from home" from "asleep"; `Lookup.svelte` swaps the plan button to "Open on phone" only when `isNative()` and that status hold, firing an `AppLauncher.openUrl` intent that Android resolves to the app or the browser.

**Tech Stack:** Python/FastAPI + pydantic (backend); Svelte 5 + Capacitor 9 (frontend); `@capacitor/app-launcher` (new native dependency); pytest + Vitest.

**Spec:** `docs/superpowers/specs/2027-01-01-open-on-phone-design.md`

## Global Constraints

- **Android release is deferred.** The diff touches backend deploy paths (`src/**`) *and* `frontend/`, so the app needs the new backend live first; the backend deploys only from `master` (`.github/workflows/deploy-backend.yml`). Cut the Android release in ship stage 7 after the merge, not now.
- ADR 0004: request/response shapes start in `src/tvhub/schemas.py`; `frontend/openapi.json` and `frontend/src/lib/api.gen.ts` are generated (`tvhub openapi` then `npm run gen:api`), never hand-edited, and CI fails if they're stale.
- ADR 0007: the phone-eligibility rule (which services offer "Open on phone") lives in the backend (`resolver.py`); the frontend only checks "is there a `target_url`".
- ADR 0006: `GET /api/films/{id}` writes nothing; attaching `target_url` must not add a write.
- Backend tests run in parallel (`addopts = "-n auto"`): keep tests worker-safe, use the existing `env`/`tmp_path` fixtures, no shared fixed paths.
- Judge a check by its exit code, never by grep-filtered output (CLAUDE.md).
- "Open on phone" is Android-only and fire-and-forget: no **Play session** is recorded.

## Corrections applied at Build (owner decisions + review)

1. **Banner wording** (Task 3): real standby keeps "The TV is in standby…"; native `'unreachable'` reads "The TV isn't answering. Tap to turn it on." — true away from home and with the TV off, still tap-to-wake.
2. **Stale status** (Task 3): `nowPlayingStore.invalidateTv()` clears the status on resume (`visibilitychange`) and Settings save (device change); `pollTv` requires two consecutive `'unreachable'` results before committing, so one transient probe failure can't flip the button while the TV is on.
3. **Launch failure** (Task 4): Capacitor's `openUrl` resolves `{ completed: boolean }`, it does not reject; `openOnPhone` throws on `completed: false`, which the owner sees as an error.
4. **Error routing** (Task 5): a phone-launch failure is a plain `Error`, so `onTv` sends it to `lookup.error`, never to the TV-problem handler (`ontvproblem`).
5. **`'standby'` readers** (Task 3): `NowPlayingMini`/`NowPlayingTab` already call `statusLabel(v, tvStatus === 'standby')`, which stays correct; `Remote`'s `standby` prop and the header banner widen to `wakeable` so Power/WoL still work for `'unreachable'`.

---

### Task 1: `Plan.target_url` (model) and `offer_target_urls` (resolver)

**Files:**
- Modify: `src/tvhub/models.py` (the `Plan` dataclass, currently `:139-146`)
- Modify: `src/tvhub/resolver.py` (add `PHONE_SERVICES` and `offer_target_urls` near `links_from_offers`, `:297`)
- Test: `tests/test_resolver.py`

**Interfaces:**
- Consumes: `StreamOffer` (has `target_url: str`), `_rule_for_offer`, `rule_for` (already in `resolver.py`).
- Produces: `offer_target_urls(offers: list[StreamOffer]) -> dict[str, str]`; `Plan.target_url: str | None` (default `None`).

- [ ] **Step 1: Write the failing test**

In `tests/test_resolver.py`, add `offer_target_urls` to the `from tvhub.resolver import …` line (it already imports `links_from_offers` at `:5`), then append:

```python
def test_offer_target_urls_returns_url_for_phone_services_including_crave() -> None:
    crave = StreamOffer("crave", "Crave", "https://www.crave.ca/en/movie/inland-empire")
    appletv = StreamOffer("appletvplus", "Apple TV", "https://tv.apple.com/us/movie/x")
    nfb = StreamOffer("nfb", "NFB/ONF", "https://www.nfb.ca/film/foo/")
    assert offer_target_urls([TUBI, crave, appletv, nfb]) == {
        "tubi": "https://tubitv.com/movies/675222",
        "crave": "https://www.crave.ca/en/movie/inland-empire",
    }


def test_offer_target_urls_first_offer_wins() -> None:
    first = StreamOffer("tubitv", "Tubi TV", "https://tubitv.com/movies/111")
    second = StreamOffer("tubitv", "Tubi TV", "https://tubitv.com/movies/222")
    assert offer_target_urls([first, second]) == {"tubi": "https://tubitv.com/movies/111"}
```

`TUBI` is already defined at `tests/test_resolver.py:15`. The first test encodes the key difference from `links_from_offers`: Crave's `url_re` is `(?!)`, so it never yields a Roku contentId, but its web URL must still surface; Apple TV and NFB are phone-ineligible and must be absent.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_resolver.py::test_offer_target_urls_returns_url_for_phone_services_including_crave tests/test_resolver.py::test_offer_target_urls_first_offer_wins`
Expected: FAIL — `ImportError: cannot import name 'offer_target_urls'`.

- [ ] **Step 3: Add `target_url` to the `Plan` dataclass**

In `src/tvhub/models.py`, add one field to the end of the `Plan` dataclass (after `link_source`):

```python
@dataclass(frozen=True)
class Plan:
    service_id: str
    service_name: str
    kind: PlanKind
    channel_id: str
    content_id: str | None
    media_type: str | None
    post_launch_key: str | None
    link_source: LinkSource | None
    target_url: str | None = None
```

The default keeps `_plan`, `rental_plan` and `_deep_link_plan` (which build `Plan` without a URL) unchanged.

- [ ] **Step 4: Implement `offer_target_urls`**

In `src/tvhub/resolver.py`, add next to `links_from_offers` (after the `RULES`/helpers, before or after `links_from_offers` at `:297`):

```python
# Services whose web URL deep-links to the title in the Android app (spike, 2026-12-23): Prime, Crave,
# Disney+, Shudder, Tubi. Apple TV and TV5 are left out (links untested); TOU.TV/Télé-Québec have no web URL.
PHONE_SERVICES = frozenset({"prime", "crave", "disney", "shudder", "tubi"})


def offer_target_urls(offers: list[StreamOffer]) -> dict[str, str]:
    """The service's own URL per phone-eligible service, first offer wins. Unlike links_from_offers it
    does not need the Roku url_re to match — Crave is open-channel on the Roku yet deep-links on the phone."""
    found: dict[str, str] = {}
    for offer in offers:
        rule = _rule_for_offer(offer)
        if rule is None or rule.id not in PHONE_SERVICES or rule.id in found:
            continue
        found[rule.id] = offer.target_url
    return found
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `pytest tests/test_resolver.py tests/test_models.py -n0`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add src/tvhub/models.py src/tvhub/resolver.py tests/test_resolver.py
git commit -m "feat(resolver): offer_target_urls and Plan.target_url"
```

---

### Task 2: Expose `target_url` on the film detail and regenerate the contract

**Files:**
- Modify: `src/tvhub/schemas.py` (`Plan`, `:85-92`)
- Modify: `src/tvhub/core.py` (`Hub.film`, `:481-490`; add `offer_target_urls` to the resolver import near `:38-45`)
- Regenerate: `frontend/openapi.json`, `frontend/src/lib/api.gen.ts`
- Test: `tests/test_core.py`

**Interfaces:**
- Consumes: `offer_target_urls` (Task 1), `replace` (already imported in `core.py`), the `env`/`film_id`/`expire_film_offers` helpers in `tests/test_core.py`.
- Produces: `FilmDetail.plans[*].target_url` (schema `Plan.target_url: str | None = None`); generated TS `Plan.target_url?: string | null`.

- [ ] **Step 1: Write the failing tests**

In `tests/test_core.py`, after `test_film_detail_returns_tubi_plan` (`:136`), add:

```python
def test_film_detail_plans_carry_target_url(env) -> None:
    hub, *_ = env
    detail = hub.film_detail(TMDB_REF)
    assert [(p.service_id, p.target_url) for p in detail.plans] == [
        ("tubi", "https://tubitv.com/movies/675222"),
        ("prime", "https://app.primevideo.com/detail?gti=amzn1.dv.gti.20bc4553-b941-cf85-1b93-d39251f0cca2"),
    ]


def test_film_detail_manual_link_has_no_target_url(env) -> None:
    hub, *_ = env
    fid = film_id(hub)
    conn = db.connect(hub.database.path)
    conn.execute(
        "INSERT INTO content_link (film_id, service_id, content_id, media_type, source) "
        "VALUES (?, 'tubi', '999', 'movie', 'manual')", (fid,))
    conn.commit()
    conn.close()
    hub.justwatch.offer_list = []
    expire_film_offers(hub)
    assert [(p.service_id, p.target_url) for p in hub.film_detail(TMDB_REF).plans] == [("tubi", None)]
```

(The offer URLs come from `tests/stub_justwatch.py` `OFFERS`; `env` subscribes tubi and prime, matching `test_film_detail_returns_tubi_plan`.)

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_core.py::test_film_detail_plans_carry_target_url tests/test_core.py::test_film_detail_manual_link_has_no_target_url -n0`
Expected: FAIL — plans have no `target_url` attribute.

- [ ] **Step 3: Add `target_url` to the `Plan` schema**

In `src/tvhub/schemas.py`, in the `Plan` model, append one field:

```python
class Plan(Schema):
    service_id: str
    service_name: str
    kind: PlanKind
    channel_id: str
    content_id: str | None
    media_type: str | None
    post_launch_key: str | None
    link_source: Literal["manual", "auto"] | None
    target_url: str | None = None
```

- [ ] **Step 4: Attach the URL in `Hub.film`**

In `src/tvhub/core.py`, add `offer_target_urls` to the `from .resolver import …` block, then in `Hub.film` change the `plans = build_plans(...)` block (`:481-486`) to attach URLs:

```python
            target_urls = offer_target_urls(offers)
            plans = [
                replace(p, target_url=target_urls.get(p.service_id))
                for p in build_plans(
                    library.list_services(conn, subscribed_only=True),
                    library.list_links(conn, film_id),
                    offered,
                )
            ]
```

(`offers` is already in scope in `Hub.film`; `replace` is imported from `dataclasses`.)

- [ ] **Step 5: Run the tests to verify they pass**

Run: `pytest tests/test_core.py -n0`
Expected: PASS.

- [ ] **Step 6: Regenerate the contract (ADR 0004)**

```bash
tvhub openapi
cd frontend && npm run gen:api && cd ..
```

Then confirm the diff: `frontend/openapi.json` and `frontend/src/lib/api.gen.ts` gain `target_url` on `Plan` (optional, `string | null`). Do not hand-edit either file.

- [ ] **Step 7: Run the backend suite and the type check**

Run: `pytest -n auto` (backend) and `cd frontend && npm run check && cd ..`
Expected: PASS; `svelte-check` is clean (existing `Plan` literals in `tv.test.ts` keep compiling because `target_url` is optional).

- [ ] **Step 8: Commit**

```bash
git add src/tvhub/schemas.py src/tvhub/core.py tests/test_core.py frontend/openapi.json frontend/src/lib/api.gen.ts
git commit -m "feat(api): expose Plan.target_url on the film detail"
```

---

### Task 3: A native `'unreachable'` status, and keep the wake path

**Files:**
- Modify: `frontend/src/lib/tv.ts` (`nativeStatus`, `:118-133`)
- Modify: `frontend/src/App.svelte` (`standbyWake`/`downMessage`/Remote `standby`, `:45-55`, `:202`)
- Test: `frontend/src/lib/tv.test.ts`

**Interfaces:**
- Consumes: `TvStatus` (already includes `'unreachable'`), `RokuUnreachable`, the `setTv()`/`DEVICE_INFO` helpers in `tv.test.ts`.
- Produces: `tv.status()` returns `'unreachable'` (not `'standby'`) when the probe fails; `App.svelte` exposes `wakeable` = `standby || unreachable`.

- [ ] **Step 1: Update the failing test (behaviour change)**

In `frontend/src/lib/tv.test.ts`, change the test at `:313-320` (its name and final assertion):

```ts
  it('status is unreachable when a remembered TV stops answering', async () => {
    setTv();
    httpMock.get.mockResolvedValueOnce({ status: 200, text: DEVICE_INFO });
    expect(await tv.status()).toBe('connected');
    httpMock.get.mockRejectedValue(new Error('timeout'));
    expect(await tv.status()).toBe('unreachable');
  });
```

Leave `'status is standby when the TV answers with its screen off'` (`:321`) unchanged — it must still return `'standby'`.

- [ ] **Step 2: Run it to verify it fails**

Run: `cd frontend && npm test -- src/lib/tv.test.ts && cd ..`
Expected: FAIL — `expected 'standby' to be 'unreachable'` (the probe-failure path still returns `'standby'`).

- [ ] **Step 3: Split the `catch` branch in `nativeStatus`**

In `frontend/src/lib/tv.ts`, change the last line of `nativeStatus` (`:132`):

```ts
  } catch (e) {
    if (e instanceof RokuControlDisabled) return 'control_disabled';
    return 'unreachable'; // probe failed: the TV is off-network or away; a screen-off TV still answers device-info
  }
```

- [ ] **Step 4: Widen the wake affordances in `App.svelte`**

Replace the `standbyWake`/`downMessage` derivation (`:45-55`):

```ts
  // A reachable TV with its screen off, or (on the phone) one whose probe failed: both may still be
  // woken (PowerOn / WoL). The browser can't wake, so only the phone treats "unreachable" as wakeable.
  const wakeable = $derived(tvState === 'standby' || (isNative() && tvState === 'unreachable'));
  const standbyWake = $derived(wakeable && tv.canWake());
  const downMessage = $derived(
    !tvDown
      ? null
      : tvState === 'control_disabled'
        ? MESSAGES.tv_control_disabled
        : tvState === 'standby'
          ? standbyWake
            ? 'The TV is in standby. Tap to turn it on.'
            : 'The TV is in standby. Press Power to turn it on.'
          : isNative() && tvState === 'unreachable' && standbyWake
            ? "The TV isn't answering. Tap to turn it on."
            : tvState === 'not_set'
              ? 'No TV selected. Choose one in Settings.'
              : tvState === 'remote'
                ? MESSAGES.remote_mode
                : MESSAGES.tv_unreachable,
  );
```

And pass the wider `standby` to the Remote tab (`:202`), and invalidate on a settings save (`:208`):

```svelte
    <Remote {tvDown} standby={wakeable} onwoke={() => nowPlaying.pollTv()} />
    <Settings onSaved={() => { error = null; clearListCaches(); nowPlaying.invalidateTv(); void nowPlaying.pollTv(); }} />
```

Add `invalidateTv()` and the two-probe confirmation to `nowPlayingStore.svelte.ts` (declaration `#confirmUnreachable = false;` beside `#mark`):

```ts
  /** Drop the last status so nothing acts on it before a fresh check answers (resume, device change). */
  invalidateTv(): void {
    this.tvStatus = null;
    this.#confirmUnreachable = false;
  }

  #onVisible = () => {
    if (document.hidden) return;
    this.invalidateTv();
    void this.pollTv();
    void this.refreshSessions();
  };

  async pollTv() {
    if (document.hidden) return;
    let next: HeaderTv;
    try {
      next = isNative() ? await tv.status() : (await api.health()).tv;
      this.statusError = null;
      this.lastChecked = Date.now();
    } catch (e) {
      this.statusError = describe(e);
      this.tvNow = null;
      return;
    }
    // One failed probe (already re-tried once in withTv) must not flip a reachable TV to "unreachable";
    // confirm with a second consecutive failure. After an invalidate (null), the first answer commits at
    // once — there is no reachable status to protect.
    if (next === 'unreachable' && this.tvStatus !== null && this.tvStatus !== 'unreachable') {
      if (!this.#confirmUnreachable) {
        this.#confirmUnreachable = true;
        return;
      }
    }
    this.#confirmUnreachable = false;
    this.tvStatus = next;
    // … (unchanged tvNow handling, #writeProgress, media controls)
  }
```

This keeps the header wake banner and the Remote Power button for `'unreachable'` — an at-home user whose TV's network is off can still wake and play, exactly as they could before the split.

- [ ] **Step 5: Run the frontend tests and type check**

Run: `cd frontend && npm test -- src/lib/tv.test.ts && npm run check && cd ..`
Expected: PASS (the changed test passes; `tv.test.ts`'s `wake`/standby tests still pass because `wake()` is untouched).

- [ ] **Step 6: Commit**

```bash
git add frontend/src/lib/tv.ts frontend/src/App.svelte frontend/src/lib/tv.test.ts
git commit -m "feat(tv): distinguish unreachable from standby, keep the wake path"
```

Note: `App.svelte` has no unit-test harness in this repo; its change is verified by `svelte-check` here and by the on-device check in Task 5's final step.

---

### Task 4: `@capacitor/app-launcher` and the `openOnPhone` helper

**Files:**
- Create: `frontend/src/lib/openOnPhone.ts`
- Test: `frontend/src/lib/openOnPhone.test.ts`
- Modify: `frontend/package.json`, `frontend/package-lock.json` (via `npm install`)

**Interfaces:**
- Consumes: `@capacitor/app-launcher`'s `AppLauncher.openUrl({ url })`.
- Produces: `openOnPhone(url: string): Promise<void>` (Task 5 uses it).

- [ ] **Step 1: Install the dependency**

```bash
cd frontend && npm install @capacitor/app-launcher@^9 && cd ..
```

This adds the dependency and registers it on the next `npx cap sync` (run at build time; no `capacitor.config.ts` change).

- [ ] **Step 2: Write the failing test**

Create `frontend/src/lib/openOnPhone.test.ts`:

```ts
import { beforeEach, describe, expect, it, vi } from 'vitest';

const appLauncherMock = vi.hoisted(() => ({ openUrl: vi.fn() }));
vi.mock('@capacitor/app-launcher', () => ({ AppLauncher: appLauncherMock }));

import { openOnPhone } from './openOnPhone';

describe('openOnPhone', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    appLauncherMock.openUrl.mockResolvedValue({ completed: true });
  });

  it('opens the service URL via AppLauncher', async () => {
    await openOnPhone('https://www.primevideo.com/detail/foo');
    expect(appLauncherMock.openUrl).toHaveBeenCalledWith({ url: 'https://www.primevideo.com/detail/foo' });
  });

  it('throws when nothing could open the URL', async () => {
    appLauncherMock.openUrl.mockResolvedValue({ completed: false });
    await expect(openOnPhone('https://x')).rejects.toThrow('Nothing on this phone could open the link.');
  });
});
```

- [ ] **Step 3: Run it to verify it fails**

Run: `cd frontend && npm test -- src/lib/openOnPhone.test.ts && cd ..`
Expected: FAIL — cannot resolve `./openOnPhone`.

- [ ] **Step 4: Implement the helper**

Create `frontend/src/lib/openOnPhone.ts`:

```ts
import { AppLauncher } from '@capacitor/app-launcher';

/** Open the service's own URL; Android resolves it to the app via App Links, else the browser. */
export async function openOnPhone(url: string): Promise<void> {
  // Capacitor's openUrl does not reject when nothing can open the URL; it resolves `{ completed }`.
  const { completed } = await AppLauncher.openUrl({ url });
  if (!completed) throw new Error('Nothing on this phone could open the link.');
}
```

(The plugin's `AppLauncherPlugin.java`, v9.0.3, resolves `{ completed: boolean }` — it never rejects for a URL, so the test asserts `completed: false` throws, not a rejection.)

- [ ] **Step 5: Run the test to verify it passes**

Run: `cd frontend && npm test -- src/lib/openOnPhone.test.ts && cd ..`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add frontend/src/lib/openOnPhone.ts frontend/src/lib/openOnPhone.test.ts frontend/package.json frontend/package-lock.json
git commit -m "feat(phone): app-launcher openUrl helper"
```

---

### Task 5: The "Open on phone" button in Lookup

**Files:**
- Modify: `frontend/src/lib/Lookup.svelte` (`:82`, the plan loop `:222-226`)
- Test: `frontend/src/lib/Lookup.test.ts`

**Interfaces:**
- Consumes: `isNative` (`frontend/src/lib/platform`), `nowPlaying.tvStatus` (`HeaderTv | null`), `openOnPhone` (Task 4), `plan.target_url` (Task 2).
- Produces: the film detail's plan buttons show "Open on phone" (and call `openOnPhone`) only when `isNative()` and `nowPlaying.tvStatus === 'unreachable'` and `plan.target_url` is set.

- [ ] **Step 1: Write the failing tests**

In `frontend/src/lib/Lookup.test.ts`, add the hoisted mocks near the top (with the other imports) and import `nowPlaying`:

```ts
import { nowPlaying } from './nowPlayingStore.svelte';

const isNativeMock = vi.hoisted(() => vi.fn<() => boolean>());
vi.mock('./platform', () => ({ isNative: isNativeMock }));
const openOnPhoneMock = vi.hoisted(() => vi.fn());
vi.mock('./openOnPhone', () => ({ openOnPhone: openOnPhoneMock }));
```

Add a `describe('Lookup open on phone', …)` block with:

```ts
const primePlan = {
  service_id: 'prime', service_name: 'Prime Video', kind: 'deep_link' as const, channel_id: '13',
  content_id: 'gti', media_type: 'movie', post_launch_key: null, link_source: 'auto' as const,
  target_url: 'https://app.primevideo.com/detail?gti=x',
};

it('shows Open on phone and calls openOnPhone when unreachable on Android', async () => {
  vi.spyOn(api, 'playlists').mockResolvedValue([]);
  vi.spyOn(api, 'film').mockResolvedValue({ ...baseDetail, plans: [primePlan] });
  isNativeMock.mockReturnValue(true);
  openOnPhoneMock.mockResolvedValue(undefined);
  nowPlaying.tvStatus = 'unreachable';
  const hit = { tmdb_id: 329865, justwatch_id: 'tm123', title: 'Inland Empire', year: 2006, poster_url: null } as SearchHit;
  await lookup.refreshFilm(lookup.openFilm(filmOpenFromHit(hit), { kind: 'results' }));
  const component = mount(Lookup, {
    target: document.body,
    props: { onback: () => {}, onopenfilm: () => {}, onupdate: () => {}, ontvproblem: () => {} },
  });
  destroy = () => unmount(component);
  flushSync();

  const open = button(document.body, /open on phone/i);
  open.click();
  expect(openOnPhoneMock).toHaveBeenCalledWith('https://app.primevideo.com/detail?gti=x');
});

it('keeps the TV button when the TV is connected, and when the plan has no URL', async () => {
  vi.spyOn(api, 'playlists').mockResolvedValue([]);
  vi.spyOn(api, 'film').mockResolvedValue({
    ...baseDetail,
    plans: [primePlan, { ...primePlan, service_id: 'appletv', service_name: 'Apple TV', target_url: null }],
  });
  isNativeMock.mockReturnValue(true);
  nowPlaying.tvStatus = 'connected';
  const hit = { tmdb_id: 329865, justwatch_id: 'tm123', title: 'Inland Empire', year: 2006, poster_url: null } as SearchHit;
  await lookup.refreshFilm(lookup.openFilm(filmOpenFromHit(hit), { kind: 'results' }));
  const component = mount(Lookup, {
    target: document.body,
    props: { onback: () => {}, onopenfilm: () => {}, onupdate: () => {}, ontvproblem: () => {} },
  });
  destroy = () => unmount(component);
  flushSync();

  expect([...document.body.querySelectorAll('button')].some((b) => /play on prime video/i.test(b.textContent ?? ''))).toBe(true);
  expect([...document.body.querySelectorAll('button')].some((b) => /open on phone/i.test(b.textContent ?? ''))).toBe(false);
});
```

In `beforeEach` add `isNativeMock.mockReturnValue(false);` and in `afterEach` add `nowPlaying.tvStatus = null;` so the singleton and the mock reset between tests (alongside the existing `lookup.restore(...)` / `vi.restoreAllMocks()`).

- [ ] **Step 2: Run them to verify they fail**

Run: `cd frontend && npm test -- src/lib/Lookup.test.ts && cd ..`
Expected: FAIL — no "Open on phone" button; `openOnPhone` never called.

- [ ] **Step 3: Branch the plan loop in `Lookup.svelte`**

Add to the imports: `import { isNative } from './platform';` and `import { openOnPhone } from './openOnPhone';`. Add a derivation and a handler next to `play` (`:82`):

```ts
  const openOnPhoneReady = $derived(isNative() && nowPlaying.tvStatus === 'unreachable');
  const openPhone = (url: string) => onTv(() => openOnPhone(url));
```

Replace the plan loop (`:222-226`) with:

```svelte
        {#each detail.plans as plan, i}
          {#if openOnPhoneReady && plan.target_url}
            <button type="button" class:primary={i === 0} disabled={lookup.busy} onclick={() => openPhone(plan.target_url!)}>
              Open on phone
            </button>
          {:else}
            <button type="button" class:primary={i === 0} disabled={lookup.busy || nowPlaying.tvDown} onclick={() => play(detail.film.id, plan)}>
              {plan.kind === 'deep_link' ? 'Play' : 'Open'} on {plan.service_name}
            </button>
          {/if}
        {/each}
```

`onTv` already clears `lookup.error`, sets `lookup.busy`, and routes `RokuUnreachable`/other errors to the existing banner; a non-TV `openUrl` rejection lands in `lookup.error` via the same `catch`.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd frontend && npm test -- src/lib/Lookup.test.ts && cd ..`
Expected: PASS.

- [ ] **Step 5: Full frontend check**

Run: `cd frontend && npm run check && npm test && cd ..`
Expected: PASS (exit code 0; `svelte-check` clean, Vitest green). Judge by exit code, not filtered output.

- [ ] **Step 6: Commit**

```bash
git add frontend/src/lib/Lookup.svelte frontend/src/lib/Lookup.test.ts
git commit -m "feat(lookup): Open on phone when the TV is unreachable"
```

---

## Final verification (before the Build pause)

- [ ] Backend suite: `pytest -n auto` — green.
- [ ] Frontend: `cd frontend && npm run check && npm test && npm run build` — green.
- [ ] `git status` shows only the intended files; `openapi.json`/`api.gen.ts` match `tvhub openapi` + `npm run gen:api` (CI `check.yml` enforces this).
- [ ] On-device (deferred to the Android release after merge, per Global Constraints): away from the TV, a Prime film shows "Open on phone" and opens the Prime app (AC1); Crave/Disney+/Shudder/Tubi (AC2); Roku reachable → unchanged (AC3); app not installed → browser, no error (AC4).

## Self-review

- Spec coverage: §1 → Task 1/2; §2 → Task 3; §3 → Task 5; §4 → Task 4. The `'not_set'`/`'connected'`/`'standby'`/`null` non-phone states fall out of `openOnPhoneReady === false` (Task 5). Apple TV/TV5 exclusion falls out of `PHONE_SERVICES` (Task 1), giving them the disabled TV button (Task 5's else branch).
- Placeholders: none — every step has code and expected output.
- Type consistency: `offer_target_urls` (Task 1) is called as `offer_target_urls(offers)` in Task 2; `Plan.target_url` (Task 1/2) is read as `plan.target_url` in Task 5; `openOnPhone(url)` (Task 4) is called in Task 5. The `'unreachable'` status produced in Task 3 is the value Task 5's `openOnPhoneReady` checks.
