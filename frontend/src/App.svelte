<script lang="ts">
  import { onMount } from 'svelte';
  import { api, describe, MESSAGES, setUnauthorizedHandler, type TvState } from './lib/api';
  import { loadSettings } from './lib/settings';
  import { isNative } from './lib/platform';
  import { tv, type TvStatus } from './lib/tv';
  import { captureVolumeKeys, listenVolumeKeys } from './lib/volumeKeys';
  import Diary from './lib/Diary.svelte';
  import Lookup from './lib/Lookup.svelte';
  import NowPlayingMini from './lib/NowPlayingMini.svelte';
  import NowPlayingTab from './lib/NowPlayingTab.svelte';
  import { nowPlaying } from './lib/nowPlayingStore.svelte';
  import Playlists from './lib/Playlists.svelte';
  import Recommended from './lib/Recommended.svelte';
  import Remote from './lib/Remote.svelte';
  import Settings from './lib/Settings.svelte';
  import TouTv from './lib/TouTv.svelte';
  import { createNav, type Nav } from './lib/nav';
  import { useAppNav } from './lib/backCloses.svelte';
  import type { FilmOpen, FilmOrigin } from './lib/filmOrigin';
  import { lookup, type LookupSnapshot } from './lib/lookupState.svelte';
  import { clearListCaches } from './lib/listCache.svelte';

  type HeaderTv = TvState | TvStatus;

  const TV_LABEL: Record<HeaderTv, string> = {
    connected: 'TV connected',
    unreachable: 'TV unreachable',
    control_disabled: 'TV control disabled',
    remote: '',
    not_set: 'No TV selected',
  };

  let tvState = $state<HeaderTv | null>(null);
  let tvDown = $state(false);
  const downMessage = $derived(
    !tvDown
      ? null
      : tvState === 'control_disabled'
        ? MESSAGES.tv_control_disabled
        : tvState === 'not_set'
          ? 'No TV selected. Choose one in Settings.'
          : MESSAGES.tv_unreachable,
  );

  $effect(() => {
    nowPlaying.tvDown = tvDown;
  });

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
      try {
        await refreshTvStatus();
      } catch {
        tvState = 'unreachable';
        tvDown = true;
      }
    } finally {
      volumeBusy = false;
    }
  }

  let error = $state<string | null>(null);
  type View = 'playlists' | 'diary' | 'lookup' | 'toutv' | 'recommended' | 'nowplaying' | 'remote' | 'settings';
  // The first screen: Back from any tab returns here, and Back from here leaves the app.
  const START: View = 'lookup';
  let view = $state<View>(START);
  let playlist = $state<number | null>(null);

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

  const nav = createNav<NavState>({ root: snapshot(), onRestore: applyNav, storage: localStorage });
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

  async function refreshTvStatus() {
    if (isNative()) {
      const status = await tv.status();
      tvState = status;
      tvDown = status !== 'connected';
    } else {
      tvState = (await api.health()).tv;
      tvDown = false;
    }
  }

  async function refresh() {
    try {
      await refreshTvStatus();
    } catch (e) {
      error = describe(e);
    }
  }
  onMount(() => {
    setUnauthorizedHandler(openSettings);
    if (loadSettings().baseUrl === '' && isNative()) openSettings();
    const volume = isNative() ? listenVolumeKeys((key) => void pressVolume(key)) : null;
    refresh();

    return () => void volume?.then((h) => h.remove());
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

<main>
  <header>
    <h1>tvhub</h1>
    <div class="row">
      {#if tvState && tvState !== 'remote'}<span><span class="dot {tvState}"></span>{TV_LABEL[tvState]}</span>{/if}
      <button type="button" class="gear" aria-label="Settings" onclick={openSettings}>⚙</button>
    </div>
  </header>

  {#if error}<div class="card error">{error}</div>{:else if downMessage}<div class="card error">{downMessage}</div>{/if}

  <nav class="row">
    <button class:primary={view === 'lookup'} onclick={() => go('lookup')}>Lookup</button>
    <button class:primary={view === 'playlists'} onclick={() => go('playlists')}>Playlists</button>
    <button class:primary={view === 'recommended'} onclick={() => go('recommended')}>Recommended</button>
    <button class:primary={view === 'diary'} onclick={() => go('diary')}>Diary</button>
    <button class:primary={view === 'toutv'} onclick={() => go('toutv')}>TOU.TV</button>
    <button class:primary={view === 'nowplaying'} onclick={() => go('nowplaying')}>Now Playing</button>
    <button class:primary={view === 'remote'} onclick={() => go('remote')}>Remote</button>
  </nav>

  {#if view !== 'nowplaying' && view !== 'settings'}<NowPlayingMini onopen={() => go('nowplaying')} />{/if}

  {#if view === 'nowplaying'}
    <NowPlayingTab onopen={(open) => openFilm(open, { kind: 'nowplaying' })} />
  {:else if view === 'remote'}
    <Remote {tvDown} />
  {:else if view === 'settings'}
    <Settings onSaved={() => { error = null; clearListCaches(); refresh(); }} />
  {:else if view === 'playlists'}
    <Playlists {playlist} onopen={openFilm} onplaylist={openPlaylist} onclose={() => nav.back()} />
  {:else if view === 'recommended'}
    <Recommended onopen={openFilm} />
  {:else if view === 'diary'}
    <Diary onopen={openFilm} />
  {:else if view === 'toutv'}
    <TouTv {tvDown} />
  {:else}
    <Lookup
      onback={() => void nav.back()}
      onopenfilm={openFilm}
      onupdate={() => void nav.replace(snapshot())}
      ontvproblem={(state) => { tvState = state; tvDown = true; }}
    />
  {/if}

<footer class="muted">
  <div class="tmdb">
    <img src="/tmdb.svg" alt="TMDB" width="64" />
    <small>Posters from TMDB. This product uses the TMDB API but is not endorsed or certified by TMDB.</small>
  </div>
  <small class="version">v{__APP_VERSION__}</small>
</footer>

<style>
  footer { display: flex; flex-direction: column; gap: 0.4rem; margin-top: 2rem; }
  .tmdb { display: flex; align-items: center; gap: 0.6rem; }
  .version { white-space: nowrap; }
  .gear { border: 0; background: none; padding: 0.4rem 0.6rem; font-size: 1.2rem; flex-shrink: 0; }
</style>
</main>
