<script lang="ts">
  import { onMount } from 'svelte';
  import { api, describe, type SearchHit, type Session } from './api';
  import { filmOpenFromSession, type FilmOpen } from './filmOrigin';
  import FilmCard from './FilmCard.svelte';
  import LogForm from './LogForm.svelte';
  import { AD_LABEL, clock, clockTime, STATE_LABEL } from './nowPlaying';
  import { nowPlaying } from './nowPlayingStore.svelte';
  import { tv } from './tv';
  import { backCloses } from './backCloses.svelte';

  let { onopen }: { onopen: (open: FilmOpen) => void } = $props();

  const TRANSPORT = [
    { key: 'InstantReplay', label: '↺', title: 'Instant replay' },
    { key: 'Rev', label: '⏪', title: 'Rewind' },
    { key: 'Play', label: '⏯', title: 'Play / pause' },
    { key: 'Fwd', label: '⏩', title: 'Fast forward' },
  ];

  let error = $state<string | null>(null);
  let busy = $state(false);
  let logging = $state<Session | null>(null);
  let searching = $state(false);
  let query = $state('');
  let hits = $state<SearchHit[] | null>(null);
  backCloses(() => logging !== null, () => (logging = null));
  backCloses(() => searching, () => ((searching = false), (hits = null)));

  const v = $derived(nowPlaying.view);
  const status = $derived(
    v.ad
      ? AD_LABEL
      : v.tv === null
        ? 'Unreachable'
        : v.tv.app === null
          ? 'Home'
          : (STATE_LABEL[v.tv.state] ?? 'Open'),
  );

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
    if (!q) return;
    error = null;
    busy = true;
    try {
      hits = (await api.search(q)).results;
    } catch (e) {
      error = describe(e);
    } finally {
      busy = false;
    }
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
      const detail = await api.filmById(session.film_id);
      const plan = detail.plans.find((p) => p.service_id === session.service_id) ?? detail.plans[0];
      if (!plan) {
        error = `${session.title} is not streaming on your services.`;
        return;
      }
      await tv.play(session.film_id, plan, () => void nowPlaying.refreshSessions());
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
    <button type="button" class="film" onclick={() => onopen(filmOpenFromSession(film))}>
      {#if film.poster_url}<img class="poster" src={film.poster_url} alt="" />{/if}
      <span>
        <strong>{film.title}</strong>{#if film.year}<span class="muted">{` (${film.year})`}</span>{/if}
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

  <div class="row transport">
    {#each TRANSPORT as b (b.key)}
      <button type="button" title={b.title} disabled={!v.tv?.app} onclick={() => press(b.key)}>{b.label}</button>
    {/each}
  </div>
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
      <button class="primary" onclick={() => (logging = open)}>Finished: log it</button>
      <button onclick={() => close(open, 'unfinished')}>Didn't finish</button>
      <button onclick={() => close(open, 'not_watched')}>Didn't watch</button>
    </div>
  </div>
{/if}

{#if v.can_attach}
  <div class="card">
    {#if !searching}
      <div class="row">
        <button type="button" onclick={() => (searching = true)}>What's this?</button>
        {#if v.open}<span class="muted">Attaching a film closes {v.open.title} as Didn't finish.</span>{/if}
      </div>
    {:else}
      <form class="row" onsubmit={search}>
        <input class="grow" placeholder="Which film is playing?" bind:value={query} required />
        <button class="primary" type="submit" disabled={busy}>Find</button>
        <button type="button" onclick={() => ((searching = false), (hits = null))}>Cancel</button>
      </form>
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

{#if !v.media && v.resume}
  {@const last = v.resume}
  <div class="card row">
    <span class="grow">Last unfinished: <strong>{last.title}</strong></span>
    <button class="primary" disabled={busy || nowPlaying.tvDown} onclick={() => resume(last)}>Resume</button>
  </div>
{/if}

<style>
  .icon { height: 40px; border-radius: 6px; }
  .film { display: flex; gap: 0.75rem; align-items: center; text-align: left; background: none; border: 0; padding: 0; }
  .poster { width: 64px; aspect-ratio: 2 / 3; object-fit: cover; border-radius: 4px; }
  progress { width: 100%; height: 6px; accent-color: var(--accent); }
  .transport button { font-size: 1.2rem; min-width: 3rem; }
</style>
