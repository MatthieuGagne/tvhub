<script lang="ts">
  import { onMount } from 'svelte';
  import { api, describe, type SearchHit, type Session } from './api';
  import { filmOpenFromSession, type FilmOpen } from './filmOrigin';
  import FilmCard from './FilmCard.svelte';
  import { metaLine } from './filmCard';
  import LogForm from './LogForm.svelte';
  import { clock, clockTime, statusLabel } from './nowPlaying';
  import { nowPlaying } from './nowPlayingStore.svelte';
  import { resumeSession } from './resume';
  import Transport from './Transport.svelte';
  import { tv } from './tv';
  import { backCloses } from './backCloses.svelte';

  let { onopen }: { onopen: (open: FilmOpen) => void } = $props();

  let error = $state<string | null>(null);
  let busy = $state(false);
  let logging = $state<Session | null>(null);
  let searching = $state(false);
  let query = $state('');
  let hits = $state<SearchHit[] | null>(null);
  let queryError = $state<string | null>(null);
  backCloses(() => searching, () => ((searching = false), (hits = null), (queryError = null)));

  const v = $derived(nowPlaying.view);
  const status = $derived(statusLabel(v, nowPlaying.tvStatus === 'standby'));

  onMount(() => nowPlaying.start());

  async function press(key: string) {
    error = null;
    try {
      await tv.press(key);
      await nowPlaying.pollTv();
    } catch (e) {
      error = describe(e);
    }
  }

  async function close(session: Session, outcome: 'unfinished' | 'not_watched') {
    error = null;
    try {
      await api.close(session.id, outcome);
      await nowPlaying.refreshSessions();
    } catch (e) {
      error = describe(e);
    }
  }

  async function logged() {
    logging = null;
    await nowPlaying.refreshSessions();
  }

  async function search(event: SubmitEvent) {
    event.preventDefault();
    const q = query.trim();
    if (!q) {
      queryError = 'Enter a film title to search.';
      return;
    }
    queryError = null;
    error = null;
    busy = true;
    (document.activeElement as HTMLElement | null)?.blur();
    try {
      hits = (await api.search(q)).results;
    } catch (e) {
      error = describe(e);
    } finally {
      busy = false;
    }
  }

  function clearQuery() {
    query = '';
    queryError = null;
  }

  async function attach(hit: SearchHit) {
    const app = v.tv?.app;
    if (!app) return;
    error = null;
    busy = true;
    try {
      const detail = await api.film(`tmdb:${hit.tmdb_id}`, {
        title: hit.title,
        year: hit.year,
        justwatch_id: hit.justwatch_id,
      });
      await api.attach(detail.film.id, app.id);
      searching = false;
      hits = null;
      query = '';
      await nowPlaying.refreshSessions();
    } catch (e) {
      error = describe(e);
    } finally {
      busy = false;
    }
  }

  async function resume(session: Session) {
    error = null;
    busy = true;
    try {
      const msg = await resumeSession(session);
      if (msg) error = msg;
    } catch (e) {
      error = describe(e);
    } finally {
      busy = false;
    }
  }
</script>

{#if error}<div class="card error">{error}</div>{/if}
{#if nowPlaying.sessionsError}<div class="card error">{nowPlaying.sessionsError}</div>{/if}

{#if logging}
  {@const target = logging}
  <LogForm
    title={target.title}
    defaultDate={new Date(target.started_at).toLocaleDateString('en-CA')}
    submit={(body) => api.log(target.id, body)}
    ondone={logged}
    onclose={() => (logging = null)}
  />
{/if}

<div class="card">
  <div class="row">
    {#if v.tv?.app}
      {#await tv.iconUrl(v.tv.app.id) then src}<img class="icon" {src} alt="" />{:catch}{/await}
    {/if}
    <div class="grow">
      <strong>{v.tv?.app?.name ?? 'TV'}</strong>
      <div class="muted">{status}</div>
    </div>
  </div>

  {#if v.matched && v.open}
    {@const film = v.open}
    {@const lib = film.library}
    {@const mine = lib.my_entry}
    <button type="button" class="film" onclick={() => onopen(filmOpenFromSession(film))}>
      {#if film.poster_url}<img class="poster" src={film.poster_url} alt="" />{/if}
      <span>
        <strong>{film.title}</strong>{#if film.year}<span class="muted">{` (${film.year})`}</span>{/if}
        <span class="muted lib">
          {mine
            ? metaLine([`✓ Seen ${mine.watched_date}`, mine.rating !== null && `★ ${mine.rating}`, mine.liked && '♥', !!mine.review_text && '✎ Review'])
            : 'Not seen'}
        </span>
        {#if lib.playlists.length}<span class="muted lib">{lib.playlists.join(' · ')}</span>{/if}
      </span>
    </button>
  {/if}

  {#if v.tv?.position_s != null}
    {@const pos = v.tv.position_s}
    {@const dur = v.tv.duration_s}
    {#if dur}<progress value={Math.min(1, pos / dur)}></progress>{/if}
    <div class="muted">
      {clock(pos)}{#if dur}{` / ${clock(dur)}`}{/if}
      {#if v.remaining_s !== null}{` · ${clock(v.remaining_s)} left`}{/if}
      {#if v.ends_at}{` · ends at ${clockTime(v.ends_at)}`}{/if}
    </div>
  {/if}

  <Transport onpress={press} disabled={!v.tv?.app} mute muteDisabled={v.tv === null} />
</div>

{#if v.open}
  {@const open = v.open}
  <div class="card">
    {#if !v.matched}
      <span>
        You started <strong>{open.title}</strong> on {new Date(open.started_at).toLocaleString()}
        {#if open.last_position_s !== null}
          (stopped at ~{clock(open.last_position_s)}{#if open.duration_s}{` of ${clock(open.duration_s)}`}{/if})
        {/if}
      </span>
    {/if}
    <div class="row">
      {#if !v.matched}<button disabled={busy || nowPlaying.tvDown} onclick={() => resume(open)}>Resume</button>{/if}
      <button class:primary={v.nearFinished} onclick={() => (logging = open)}>Finished: log it</button>
      <button onclick={() => close(open, 'unfinished')}>Didn't finish</button>
      <button onclick={() => close(open, 'not_watched')}>Didn't watch</button>
    </div>
  </div>
{/if}

{#if v.can_attach}
  <div class="card">
    {#if !searching}
      <button type="button" onclick={() => (searching = true)}>Match a film</button>
    {:else}
      <p class="muted">Match the film playing on the TV so you can log it when it ends.</p>
      {#if v.open}<p class="muted">Matching a film closes {v.open.title} as Didn't finish.</p>{/if}
      <form class="find-form" onsubmit={search} novalidate>
        <div class="row">
          <input class="grow" placeholder="Which film is playing?" bind:value={query} enterkeyhint="search" oninput={() => (queryError = null)} />
          {#if query}<button type="button" class="clear" aria-label="Clear search" onclick={clearQuery}>×</button>{/if}
        </div>
        <div class="row">
          <button class="primary" type="submit" disabled={busy}>Find</button>
          <button type="button" onclick={() => ((searching = false), (hits = null), (queryError = null))}>Cancel</button>
        </div>
      </form>
      {#if queryError}<p class="error">{queryError}</p>{/if}
      {#if hits !== null}
        {#if hits.length === 0}
          <p class="muted">No films found</p>
        {:else}
          <div class="list">
            {#each hits as hit (hit.tmdb_id)}
              <FilmCard title={hit.title} year={hit.year} posterUrl={hit.poster_url} disabled={busy} onclick={() => attach(hit)} />
            {/each}
          </div>
        {/if}
      {/if}
    {/if}
  </div>
{/if}

<style>
  .icon { height: 40px; border-radius: 6px; }
  .film { display: flex; gap: 0.75rem; align-items: center; text-align: left; background: none; border: 0; padding: 0; }
  .lib { display: block; font-size: 0.85rem; }
  .poster { width: 64px; aspect-ratio: 2 / 3; object-fit: cover; border-radius: 4px; }
  progress { width: 100%; height: 6px; accent-color: var(--accent); }
  .clear { padding: 0 0.5rem; flex-shrink: 0; }
  .find-form { display: grid; gap: 0.5rem; min-width: 0; }
</style>
