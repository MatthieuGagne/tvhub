<script lang="ts">
  import { onMount } from 'svelte';
  import {
    api,
    describe,
    MESSAGES,
    setUnauthorizedHandler,
    type FilmDetail,
    type Plan,
    type SearchHit,
    type Session,
    type TvState,
  } from './lib/api';
  import { loadSettings } from './lib/settings';
  import { isNative } from './lib/platform';
  import { RokuControlDisabled, RokuUnreachable } from './lib/roku';
  import { tv, type TvStatus } from './lib/tv';
  import { captureVolumeKeys, listenVolumeKeys } from './lib/volumeKeys';
  import AddToPlaylist from './lib/AddToPlaylist.svelte';
  import Diary from './lib/Diary.svelte';
  import LogForm from './lib/LogForm.svelte';
  import NowPlayingMini from './lib/NowPlayingMini.svelte';
  import NowPlayingTab from './lib/NowPlayingTab.svelte';
  import { nowPlaying } from './lib/nowPlayingStore.svelte';
  import Playlists from './lib/Playlists.svelte';
  import Recommended from './lib/Recommended.svelte';
  import Remote from './lib/Remote.svelte';
  import Settings from './lib/Settings.svelte';
  import TouTv from './lib/TouTv.svelte';
  import FilmCard from './lib/FilmCard.svelte';
  import FilmPanel from './lib/FilmPanel.svelte';
  import FilmInfo from './lib/FilmInfo.svelte';
  import type { PanelKind } from './lib/filmCard';
  import { createNav, type Nav } from './lib/nav';
  import { backCloses, useAppNav } from './lib/backCloses.svelte';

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

  let ref = $state('');
  let detail = $state<FilmDetail | null>(null);
  let results = $state<SearchHit[] | null>(null);
  let current = $state<Session | null>(null);
  let logging = $state<Session | null>(null);
  let error = $state<string | null>(null);
  let busy = $state(false);
  let hitPanel = $state<{ tmdbId: number; filmId: number; kind: PanelKind } | null>(null);
  type View = 'playlists' | 'diary' | 'lookup' | 'toutv' | 'recommended' | 'nowplaying' | 'remote' | 'settings';
  // The first screen: Back from any tab returns here, and Back from here leaves the app.
  const START: View = 'lookup';
  let view = $state<View>(START);
  let playlist = $state<number | null>(null);

  type NavState = {
    view: View;
    ref: string;
    results: SearchHit[] | null;
    detail: FilmDetail | null;
    playlist: number | null;
  };

  function snapshot(): NavState {
    return $state.snapshot({ view, ref, results, detail, playlist }) as NavState;
  }

  function applyNav(s: NavState) {
    view = s.view;
    ref = s.ref;
    results = s.results;
    detail = s.detail;
    playlist = s.playlist ?? null;
    hitPanel = null;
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

  backCloses(() => hitPanel !== null, () => (hitPanel = null));
  backCloses(() => logging !== null, () => (logging = null));

  // Tabs sit one step above the first screen, so Back from any tab goes there; tapping the current tab
  // again returns to its top.
  async function go(next: View) {
    if (view === next && nav.depth() === (next === START ? 0 : 1)) return;
    nav.saveScroll();
    await nav.backToRoot();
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

  async function openFilm(target: number | string) {
    nav.saveScroll();
    ref = String(target);
    view = 'lookup';
    error = null;
    busy = true;
    results = null;
    try {
      detail = typeof target === 'number' ? await api.filmById(target) : await api.film(target);
      void nav.push(snapshot());
    } catch (e) {
      error = describe(e);
    } finally {
      busy = false;
    }
  }

  async function lookup(event?: SubmitEvent) {
    event?.preventDefault();
    const q = ref.trim();
    if (!q) return;
    error = null;
    busy = true;
    try {
      detail = null;
      hitPanel = null;
      results = (await api.search(q)).results;
      void nav.replace(snapshot());
    } catch (e) {
      error = describe(e);
    } finally {
      busy = false;
    }
  }

  async function openHit(hit: SearchHit) {
    nav.saveScroll();
    error = null;
    busy = true;
    results = null;
    hitPanel = null;
    try {
      detail = await api.film(`tmdb:${hit.tmdb_id}`, {
        title: hit.title,
        year: hit.year,
        justwatch_id: hit.justwatch_id,
      });
      void nav.push(snapshot());
    } catch (e) {
      error = describe(e);
    } finally {
      busy = false;
    }
  }

  async function showHitPanel(hit: SearchHit, kind: PanelKind) {
    error = null;
    try {
      const d = await api.film(`tmdb:${hit.tmdb_id}`, { title: hit.title, year: hit.year, justwatch_id: hit.justwatch_id });
      hitPanel = { tmdbId: hit.tmdb_id, filmId: d.film.id, kind };
    } catch (e) {
      error = describe(e);
    }
  }

  async function play(filmId: number, plan: Plan) {
    error = null;
    busy = true;
    try {
      await tv.play(filmId, plan, (s) => (current = s));
    } catch (e) {
      if (e instanceof RokuUnreachable) {
        tvState = 'unreachable';
        tvDown = true;
      } else if (e instanceof RokuControlDisabled) {
        tvState = 'control_disabled';
        tvDown = true;
      }
      error = describe(e);
    } finally {
      busy = false;
    }
  }

  async function close(session: Session, status: 'unfinished' | 'not_watched') {
    try {
      await api.close(session.id, status);
      if (current?.id === session.id) current = null;
      await nowPlaying.refreshSessions();
    } catch (e) {
      error = describe(e);
    }
  }

  async function logged() {
    if (current?.id === logging?.id) current = null;
    logging = null;
    await nowPlaying.refreshSessions();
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

  {#if logging}
    {@const activeLog = logging}
    <LogForm
      title={activeLog.title}
      defaultDate={new Date(activeLog.started_at).toLocaleDateString('en-CA')}
      submit={(body) => api.log(activeLog.id, body)}
      ondone={logged}
    />
  {/if}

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
    <NowPlayingTab onopen={openFilm} />
  {:else if view === 'remote'}
    <Remote {tvDown} />
  {:else if view === 'settings'}
    <Settings onSaved={() => { error = null; refresh(); }} />
  {:else if view === 'playlists'}
    <Playlists {playlist} onopen={openFilm} onplaylist={openPlaylist} onclose={() => nav.back()} />
  {:else if view === 'recommended'}
    <Recommended onopen={openFilm} />
  {:else if view === 'diary'}
    <Diary onopen={openFilm} />
  {:else if view === 'toutv'}
    <TouTv {tvDown} />
  {:else}
  <form class="card" onsubmit={lookup}>
    <div class="row">
      <input class="grow" placeholder="Search films by title" bind:value={ref} required />
      <button class="primary" type="submit" disabled={busy}>Find</button>
    </div>
  </form>

  {#if results !== null}
    {#if results.length === 0}
      <div class="card"><p class="muted">No films found</p></div>
    {:else}
      <div class="list">
        {#each results as hit (hit.tmdb_id)}
          <FilmCard
            title={hit.title}
            year={hit.year}
            posterUrl={hit.poster_url}
            meta={[hit.seen && '✓ Seen', hit.rating !== null && `★ ${hit.rating}`, hit.liked && '♥']}
            availability={hit.available}
            disabled={busy}
            onclick={() => openHit(hit)}
            menu={[
              { label: 'Add to playlist', action: () => showHitPanel(hit, 'playlist') },
              { label: 'Log / rate', action: () => showHitPanel(hit, 'log') },
            ]}
          >
            {#if hitPanel?.tmdbId === hit.tmdb_id}
              <FilmPanel kind={hitPanel.kind} filmId={hitPanel.filmId} title={hit.title} ondone={() => (hitPanel = null)} />
            {/if}
          </FilmCard>
        {/each}
      </div>
    {/if}
  {/if}

  {#if detail}
    {@const filmId = detail.film.id}
    {@const meta = [detail.film.year, detail.film.director, detail.film.runtime ? `${detail.film.runtime} min` : null].filter((part) => part !== null && part !== '').join(' · ')}
    <div class="card">
      <div class="film">
        {#if detail.film.poster_url}<img src={detail.film.poster_url} alt="" />{:else}<div class="poster-placeholder" aria-hidden="true"></div>{/if}
        <div>
          <strong>{detail.film.title}</strong>
          <div class="muted">{meta}</div>
        </div>
      </div>
      {#key filmId}<FilmInfo {detail} />{/key}
      {#if detail.where_to_watch.length}
        <div>
          <span class="muted">Where to watch</span>
          <ul class="where">
            {#each detail.where_to_watch as option (option.service_name)}
              <li class:mine={option.subscribed}>{option.service_name}</li>
            {/each}
          </ul>
        </div>
      {/if}
      {#if detail.plans.length === 0}
        <p class="muted">Not streaming on your services.</p>
      {:else}
        {#each detail.plans as plan, i}
          <button type="button" class:primary={i === 0} disabled={busy} onclick={() => play(filmId, plan)}>
            {plan.kind === 'deep_link' ? 'Play' : 'Open'} on {plan.service_name}{plan.verified ? ' ✓' : ''}
          </button>
        {/each}
      {/if}
      {#key filmId}<AddToPlaylist {filmId} />{/key}
    </div>
  {/if}

  {#if current}
    <div class="card">
      {#if current.launch_check === 'pending'}
        <span>Starting {current.title}… checking the TV.</span>
      {:else if current.launch_check === 'ok'}
        <span>Playing {current.title} ✓</span>
      {:else}
        <span class="error">Didn't start? Try another option above, or start it with the remote.</span>
      {/if}
      <div class="row">
        <button onclick={() => (logging = current)}>Finished: log it</button>
        <button onclick={() => current && close(current, 'unfinished')}>Didn't finish</button>
      </div>
    </div>
  {/if}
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
