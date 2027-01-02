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
  import Search from './lib/Search.svelte';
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
  import type { Nav } from './lib/nav';
  import { Screens } from './lib/screens.svelte';
  import { useAppNav } from './lib/backCloses.svelte';
  import BottomNav from './lib/BottomNav.svelte';
  import { isLibraryView, isSearchView, tabForView, titleForView } from './lib/navTabs';
  import { clearListCaches } from './lib/listCache.svelte';
  import { lookup } from './lib/lookupState.svelte';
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
  // Standby (screen off) or unreachable: either may be woken. The phone has a selected device; the
  // browser relies on the server (which needs a known MAC for Wake-on-LAN).
  const wakeable = $derived(tvState === 'standby' || tvState === 'unreachable');
  const canWake = $derived(isNative() ? tv.canWake() : nowPlaying.serverWakeable);
  const standbyWake = $derived(wakeable && canWake);
  const downMessage = $derived(
    !tvDown
      ? null
      : !isNative() && nowPlaying.serverWakeError && !nowPlaying.serverWaking
        ? nowPlaying.serverWakeError
        : tvState === 'control_disabled'
          ? MESSAGES.tv_control_disabled
          : tvState === 'standby'
            ? standbyWake
              ? 'The TV is in standby. Tap to turn it on.'
              : 'The TV is in standby. Press Power to turn it on.'
            : tvState === 'unreachable'
              ? standbyWake
                ? "The TV isn't answering. Tap to turn it on."
                : isNative()
                  ? MESSAGES.tv_unreachable
                  : "The TV isn't answering. Turn it on once with its remote, or set tv_mac in config.toml."
              : tvState === 'not_set'
                ? 'No TV selected. Choose one in Settings.'
                : tvState === 'remote'
                  ? MESSAGES.remote_mode
                  : MESSAGES.tv_unreachable,
  );

  let localWaking = $state(false);
  // Progress: the phone's wake blocks locally; the browser shows the server's in-flight flag.
  const waking = $derived(isNative() ? localWaking : nowPlaying.serverWaking);

  async function wakeTv() {
    if (waking) return;
    if (isNative()) localWaking = true;
    error = null;
    try {
      await tv.wake();
    } catch (e) {
      error = describe(e);
    } finally {
      try {
        await nowPlaying.pollTv();
      } finally {
        if (isNative()) localWaking = false;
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
  const screens = new Screens({
    storage: localStorage,
    version: __APP_VERSION__,
    onChange: () => (error = null),
  });
  const activeTab = $derived(tabForView(screens.view));
  const title = $derived(titleForView(screens.view));
  useAppNav(screens.nav as Nav<unknown>);
  // Called by MainActivity on Android Back; false lets Android close the app.
  window.tvhubBack = screens.handleBack;

  onMount(() => {
    void syncDevices();
    const stopPolling = nowPlaying.start();
    setUnauthorizedHandler(screens.openSettings);
    if (loadSettings().baseUrl === '' && isNative()) screens.openSettings();
    const volume = isNative() ? listenVolumeKeys((key) => void pressVolume(key)) : null;
    const openNowPlaying = isNative() ? listenOpenNowPlaying(() => void screens.go('nowplaying')) : null;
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

</script>

<div class="status-bar" aria-hidden="true"></div>

<header class="topbar" bind:this={topbar}>
  <div class="topbar-inner">
    <div class="row title">
      {#if screens.view === 'settings'}<button type="button" class="gear" aria-label="Back" onclick={() => void screens.back()}>←</button>{/if}
      <h1>{title}</h1>
    </div>
    <div class="row">
      {#if connectivity.offline}<span class="muted">Unknown, last checked {lastCheckedLabel}</span>{:else if tvState && tvState !== 'remote'}<span><span class="dot {tvState}"></span>{TV_LABEL[tvState]}</span>{/if}
      <button type="button" class="gear" aria-label="Settings" aria-pressed={screens.view === 'settings'} onclick={() => screens.toggleSettings()}>⚙</button>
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

  {#if isLibraryView(screens.view)}
    <div class="segmented" role="tablist" aria-label="Library">
      <button type="button" role="tab" aria-selected={screens.view === 'playlists'} class:primary={screens.view === 'playlists'} onclick={() => screens.switchSegment('playlists')}>Playlists</button>
      <button type="button" role="tab" aria-selected={screens.view === 'diary'} class:primary={screens.view === 'diary'} onclick={() => screens.switchSegment('diary')}>Diary</button>
    </div>
  {/if}

  {#if isSearchView(screens.view) && lookup.film === null}
    <div class="segmented segmented3" role="tablist" aria-label="Search">
      <button type="button" role="tab" aria-selected={screens.view === 'all'} class:primary={screens.view === 'all'} onclick={() => screens.switchSegment('all')}>All</button>
      <button type="button" role="tab" aria-selected={screens.view === 'lookup'} class:primary={screens.view === 'lookup'} onclick={() => screens.switchSegment('lookup')}>TMDB</button>
      <button type="button" role="tab" aria-selected={screens.view === 'toutv'} class:primary={screens.view === 'toutv'} onclick={() => screens.switchSegment('toutv')}>TOU.TV</button>
    </div>
  {/if}

  {#if screens.view === 'nowplaying'}
    <NowPlayingTab onopen={(open) => screens.openFilm(open, { kind: 'nowplaying' })} />
  {:else if screens.view === 'remote'}
    <Remote {tvDown} standby={wakeable} onwoke={() => nowPlaying.pollTv()} />
  {:else if screens.view === 'settings'}
    <Settings onSaved={() => { error = null; clearListCaches(); nowPlaying.invalidateTv(); void nowPlaying.pollTv(); }} />
  {:else if screens.view === 'playlists'}
    <Playlists playlist={screens.playlist} onopen={screens.openFilm} onplaylist={screens.openPlaylist} onclose={() => screens.back()} onfind={() => screens.go('lookup')} onrecommended={() => screens.go('recommended')} />
  {:else if screens.view === 'recommended'}
    <Recommended onopen={screens.openFilm} />
  {:else if screens.view === 'diary'}
    <Diary onopen={screens.openFilm} />
  {:else if screens.view === 'all'}
    <Search
      {tvDown}
      onopenfilm={screens.openFilm}
      onupdate={() => void screens.update()}
      switchSegment={(next) => screens.switchSegment(next)}
    />
  {:else if screens.view === 'toutv'}
    <TouTv {tvDown} onopen={screens.openFilm} />
  {:else if screens.view === 'youtube'}
    <YouTube {tvDown} />
  {:else}
    <Lookup
      onback={() => void screens.back()}
      onopenfilm={screens.openFilm}
      onupdate={() => void screens.update()}
      ontvproblem={() => void nowPlaying.pollTv()}
      switchSegment={(next) => screens.switchSegment(next)}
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

<div class="bottom-dock" hidden={keyboard.open || screens.view === 'settings'}>
  <div class="dock-inner">
    {#if screens.view !== 'nowplaying'}<NowPlayingMini onopen={() => screens.go('nowplaying')} />{/if}
    <BottomNav active={activeTab} onselect={(tab) => screens.go(tab.view)} />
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
  .segmented3 { grid-template-columns: 1fr 1fr 1fr; }
  .segmented button { border: 0; background: none; min-height: 36px; padding: 0.35rem 0.6rem; border-radius: 8px; color: var(--muted); }
  .segmented button.primary { background: var(--accent); color: #111; }
  .banner { display: flex; align-items: center; justify-content: space-between; gap: 0.5rem; border-color: var(--accent); }
  .standby-banner { display: flex; align-items: center; gap: 0.5rem; text-align: left; background: var(--surface); border-radius: 12px; }
  footer { display: flex; flex-direction: column; gap: 0.4rem; margin-top: 2rem; }
  .tmdb { display: flex; align-items: center; gap: 0.6rem; }
  .version { white-space: nowrap; }
</style>
