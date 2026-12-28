<script lang="ts">
  import { onMount } from 'svelte';
  import { describe, MESSAGES, setUnauthorizedHandler } from './lib/api';
  import { syncDevices } from './lib/devices-sync';
  import { loadSettings } from './lib/settings';
  import { isNative } from './lib/platform';
  import { tv } from './lib/tv';
  import { captureVolumeKeys, listenVolumeKeys } from './lib/volumeKeys';
  import { listenOpenNowPlaying } from './lib/mediaControls';
  import Diary from './lib/Diary.svelte';
  import Lookup from './lib/Lookup.svelte';
  import NowPlayingMini from './lib/NowPlayingMini.svelte';
  import NowPlayingTab from './lib/NowPlayingTab.svelte';
  import { connectivity } from './lib/connectivity.svelte';
  import { nowPlaying, type HeaderTv } from './lib/nowPlayingStore.svelte';
  import Playlists from './lib/Playlists.svelte';
  import Recommended from './lib/Recommended.svelte';
  import Remote from './lib/Remote.svelte';
  import Settings from './lib/Settings.svelte';
  import TouTv from './lib/TouTv.svelte';
  import YouTube from './lib/YouTube.svelte';
  import { createNav, type Nav } from './lib/nav';
  import { useAppNav } from './lib/backCloses.svelte';
  import BottomNav from './lib/BottomNav.svelte';
  import { isAppsView, isLibraryView, tabForView, titleForView, type View } from './lib/navTabs';
  import type { FilmOpen, FilmOrigin } from './lib/filmOrigin';
  import { lookup, type LookupSnapshot } from './lib/lookupState.svelte';
  import { clearListCaches } from './lib/listCache.svelte';
  import { keyboard, watchKeyboard } from './lib/keyboard.svelte';

  const TV_LABEL: Record<HeaderTv, string> = {
    connected: 'TV connected',
    standby: 'TV in standby',
    unreachable: 'TV unreachable',
    control_disabled: 'TV control disabled',
    remote: '',
    not_set: 'No TV selected',
  };

  let topbar = $state<HTMLElement>();

  // One source for every screen: the store polls the TV and the header only reads it.
  const tvState = $derived(nowPlaying.tvStatus);
  const tvDown = $derived(nowPlaying.tvDown);
  // Only standby with a cached MAC can be woken; without one the banner stays plain text (#141).
  const standbyWake = $derived(tvState === 'standby' && tv.canWake());
  const downMessage = $derived(
    !tvDown
      ? null
      : tvState === 'control_disabled'
        ? MESSAGES.tv_control_disabled
        : tvState === 'standby'
          ? standbyWake
            ? 'The TV is in standby. Tap to turn it on.'
            : 'The TV is in standby. Press Power to turn it on.'
          : tvState === 'not_set'
            ? 'No TV selected. Choose one in Settings.'
            : tvState === 'remote'
              ? MESSAGES.remote_mode
              : MESSAGES.tv_unreachable,
  );

  let waking = $state(false);

  async function wakeTv() {
    if (waking) return;
    waking = true;
    error = null;
    try {
      await tv.wake();
    } catch (e) {
      error = describe(e);
    } finally {
      try {
        await nowPlaying.pollTv();
      } finally {
        waking = false;
      }
    }
  }

  const lastCheckedLabel = $derived(
    nowPlaying.lastChecked === null
      ? 'never'
      : new Date(nowPlaying.lastChecked).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
  );

  function retry() {
    void nowPlaying.pollTv();
    void nowPlaying.refreshSessions();
  }

  $effect(() => {
    if (isNative()) void captureVolumeKeys(tvState === 'connected');
  });

  let volumeBusy = false;

  async function pressVolume(key: string) {
    if (volumeBusy) return;
    volumeBusy = true;
    try {
      await tv.press(key);
    } catch {
      // Re-probe: a blip leaves capture on; a real outage turns it off, so the next press changes the phone volume.
      await nowPlaying.pollTv();
    } finally {
      volumeBusy = false;
    }
  }

  let error = $state<string | null>(null);
  // The first screen: Back from any tab returns here, and Back from here leaves the app.
  const START: View = 'lookup';
  let view = $state<View>(START);
  let playlist = $state<number | null>(null);
  const activeTab = $derived(tabForView(view));
  const title = $derived(titleForView(view));

  type NavState = {
    view: View;
    playlist: number | null;
    lookup: LookupSnapshot;
  };

  function snapshot(): NavState {
    return { view, playlist, lookup: lookup.snapshot() };
  }

  function applyNav(s: NavState) {
    view = s.view;
    playlist = s.playlist ?? null;
    lookup.restore(s.lookup);
    error = null;
  }

  const nav = createNav<NavState>({
    root: snapshot(),
    onRestore: applyNav,
    storage: localStorage,
    version: __APP_VERSION__,
  });
  useAppNav(nav as Nav<unknown>);
  applyNav(nav.top());
  // Called by MainActivity on Android Back; false lets Android close the app.
  window.tvhubBack = () => {
    if (nav.depth() === 0) return false;
    void nav.back();
    return true;
  };

  // Tabs sit one step above the first screen, so Back from any tab goes there; tapping the current tab
  // again returns to its top.
  async function go(next: View) {
    if (view === next && nav.depth() === (next === START ? 0 : 1)) return;
    nav.saveScroll();
    await nav.backToRoot();
    clearListCaches();
    if (next === START) return;
    view = next;
    playlist = null;
    await nav.push(snapshot());
  }

  // Switching between the two Library segments replaces the Library entry instead of stacking more history.
  async function switchLibrary(next: 'playlists' | 'diary') {
    if (view === next) return;
    if (!isLibraryView(view) || nav.depth() > 1) return go(next);
    nav.saveScroll();
    view = next;
    playlist = null;
    await nav.replace(snapshot());
  }

  // Switching between the two Apps segments replaces the Apps entry instead of stacking more history.
  async function switchApps(next: 'toutv' | 'youtube') {
    if (view === next) return;
    if (!isAppsView(view) || nav.depth() > 1) return go(next);
    nav.saveScroll();
    view = next;
    playlist = null;
    await nav.replace(snapshot());
  }

  // The gear toggles Settings; it is its own screen, so closing it is Back.
  function toggleSettings() {
    if (view === 'settings') void nav.back();
    else openSettings();
  }

  function openSettings() {
    if (view === 'settings') return;
    nav.saveScroll();
    view = 'settings';
    void nav.push(snapshot());
  }

  function openPlaylist(id: number) {
    nav.saveScroll();
    playlist = id;
    void nav.push(snapshot());
  }

  onMount(() => {
    void syncDevices();
    const stopPolling = nowPlaying.start();
    setUnauthorizedHandler(openSettings);
    if (loadSettings().baseUrl === '' && isNative()) openSettings();
    const volume = isNative() ? listenVolumeKeys((key) => void pressVolume(key)) : null;
    const openNowPlaying = isNative() ? listenOpenNowPlaying(() => void go('nowplaying')) : null;
    const unwatchKeyboard = watchKeyboard(() => topbar?.getBoundingClientRect().bottom ?? 0);
    const onOnline = () => {
      connectivity.offline = false;
      void nowPlaying.pollTv();
      void nowPlaying.refreshSessions();
    };
    window.addEventListener('online', onOnline);

    return () => {
      stopPolling();
      unwatchKeyboard();
      window.removeEventListener('online', onOnline);
      void volume?.then((h) => h.remove());
      void openNowPlaying?.then((h) => h.remove());
    };
  });

  // Opens the single film-detail screen as a history step: it renders at once from the list's data,
  // refreshes in the background, and Back (button or system) returns to the origin list and scroll.
  function openFilm(open: FilmOpen, origin: FilmOrigin | null) {
    nav.saveScroll();
    view = 'lookup';
    error = null;
    const key = lookup.openFilm(open, origin);
    void nav.push(snapshot());
    void lookup.refreshFilm(key).then(() => {
      if (view === 'lookup' && lookup.film?.key === key) void nav.replace(snapshot());
    });
  }
</script>

<div class="status-bar" aria-hidden="true"></div>

<header class="topbar" bind:this={topbar}>
  <div class="topbar-inner">
    <div class="row title">
      {#if view === 'settings'}<button type="button" class="gear" aria-label="Back" onclick={() => void nav.back()}>←</button>{/if}
      <h1>{title}</h1>
    </div>
    <div class="row">
      {#if connectivity.offline}<span class="muted">Unknown, last checked {lastCheckedLabel}</span>{:else if tvState && tvState !== 'remote'}<span><span class="dot {tvState}"></span>{TV_LABEL[tvState]}</span>{/if}
      <button type="button" class="gear" aria-label="Settings" aria-pressed={view === 'settings'} onclick={toggleSettings}>⚙</button>
    </div>
  </div>
</header>

<main>

  {#if connectivity.offline}
    <div class="card banner">
      <span>You're offline. Showing saved data.</span>
      <button type="button" onclick={retry}>Retry</button>
    </div>
  {:else if error}
    <div class="card error">{error}</div>
  {:else if nowPlaying.statusError}
    <div class="card error">{nowPlaying.statusError}</div>
  {:else if downMessage}
    {#if standbyWake}
      <button type="button" class="card error standby-banner" disabled={waking} onclick={wakeTv}>
        {#if waking}<span class="spinner" aria-hidden="true"></span>Turning on the TV…{:else}{downMessage}{/if}
      </button>
    {:else}
      <div class="card error">{downMessage}</div>
    {/if}
  {/if}

  {#if isLibraryView(view)}
    <div class="segmented" role="tablist" aria-label="Library">
      <button type="button" role="tab" aria-selected={view === 'playlists'} class:primary={view === 'playlists'} onclick={() => switchLibrary('playlists')}>Playlists</button>
      <button type="button" role="tab" aria-selected={view === 'diary'} class:primary={view === 'diary'} onclick={() => switchLibrary('diary')}>Diary</button>
    </div>
  {/if}

  {#if isAppsView(view)}
    <div class="segmented" role="tablist" aria-label="Apps">
      <button type="button" role="tab" aria-selected={view === 'toutv'} class:primary={view === 'toutv'} onclick={() => switchApps('toutv')}>TOU.TV</button>
      <button type="button" role="tab" aria-selected={view === 'youtube'} class:primary={view === 'youtube'} onclick={() => switchApps('youtube')}>YouTube</button>
    </div>
  {/if}

  {#if view === 'nowplaying'}
    <NowPlayingTab onopen={(open) => openFilm(open, { kind: 'nowplaying' })} />
  {:else if view === 'remote'}
    <Remote {tvDown} standby={tvState === 'standby'} onwoke={() => nowPlaying.pollTv()} />
  {:else if view === 'settings'}
    <Settings onSaved={() => { error = null; clearListCaches(); void nowPlaying.pollTv(); }} />
  {:else if view === 'playlists'}
    <Playlists {playlist} onopen={openFilm} onplaylist={openPlaylist} onclose={() => nav.back()} onfind={() => go('lookup')} onrecommended={() => go('recommended')} />
  {:else if view === 'recommended'}
    <Recommended onopen={openFilm} />
  {:else if view === 'diary'}
    <Diary onopen={openFilm} />
  {:else if view === 'toutv'}
    <TouTv {tvDown} onopen={openFilm} />
  {:else if view === 'youtube'}
    <YouTube {tvDown} />
  {:else}
    <Lookup
      onback={() => void nav.back()}
      onopenfilm={openFilm}
      onupdate={() => void nav.replace(snapshot())}
      ontvproblem={() => void nowPlaying.pollTv()}
    />
  {/if}

<footer class="muted">
  <div class="tmdb">
    <img src="/tmdb.svg" alt="TMDB" width="64" />
    <small>Posters from TMDB. This product uses the TMDB API but is not endorsed or certified by TMDB.</small>
  </div>
  <small class="version">v{__APP_VERSION__}</small>
</footer>
</main>

<div class="bottom-dock" hidden={keyboard.open || view === 'settings'}>
  <div class="dock-inner">
    {#if view !== 'nowplaying'}<NowPlayingMini onopen={() => go('nowplaying')} />{/if}
    <BottomNav active={activeTab} onselect={(tab) => go(tab.view)} />
  </div>
</div>

<style>
  header.topbar { position: fixed; top: 0; left: 0; right: 0; z-index: 95; background: var(--bg); border-bottom: 1px solid var(--border); padding-top: env(safe-area-inset-top); }
  .topbar-inner { max-width: 672px; margin: 0 auto; height: var(--topbar-h); padding: 0 calc(1rem + env(safe-area-inset-right)) 0 calc(1rem + env(safe-area-inset-left)); display: flex; align-items: center; justify-content: space-between; gap: 0.5rem; }
  .topbar-inner h1 { font-size: 1.25rem; margin: 0; flex-shrink: 0; }
  .topbar-inner .row { flex-wrap: nowrap; justify-content: flex-end; gap: 0.25rem; min-width: 0; }
  .topbar-inner .row.title { flex-shrink: 0; }
  .topbar-inner .row > span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0; font-size: 0.9rem; }
  .gear { border: 0; background: none; padding: 0; min-height: 44px; min-width: 44px; font-size: 1.2rem; flex-shrink: 0; }
  .bottom-dock[hidden] { display: none; }
  .bottom-dock { position: fixed; left: 0; right: 0; bottom: 0; z-index: 90; background: var(--bg); border-top: 1px solid var(--border); padding: 0.4rem calc(0.5rem + env(safe-area-inset-right)) calc(0.4rem + env(safe-area-inset-bottom)) calc(0.5rem + env(safe-area-inset-left)); }
  .dock-inner { max-width: 672px; margin: 0 auto; display: grid; gap: 0.4rem; }
  .segmented { display: grid; grid-template-columns: 1fr 1fr; padding: 0.2rem; background: var(--surface); border: 1px solid var(--border); border-radius: 10px; }
  .segmented button { border: 0; background: none; min-height: 36px; padding: 0.35rem 0.6rem; border-radius: 8px; color: var(--muted); }
  .segmented button.primary { background: var(--accent); color: #111; }
  .banner { display: flex; align-items: center; justify-content: space-between; gap: 0.5rem; border-color: var(--accent); }
  .standby-banner { display: flex; align-items: center; gap: 0.5rem; text-align: left; background: var(--surface); border-radius: 12px; }
  footer { display: flex; flex-direction: column; gap: 0.4rem; margin-top: 2rem; }
  .tmdb { display: flex; align-items: center; gap: 0.6rem; }
  .version { white-space: nowrap; }
</style>
