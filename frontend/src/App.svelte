<script lang="ts">
  import { onMount } from 'svelte';
  import { api, describe, type FilmDetail, type Plan, type Session, type TvState } from './lib/api';
  import Diary from './lib/Diary.svelte';
  import LogForm from './lib/LogForm.svelte';
  import Playlists from './lib/Playlists.svelte';

  const TV_LABEL: Record<TvState, string> = {
    connected: 'TV connected',
    unreachable: 'TV unreachable',
    control_disabled: 'TV control disabled',
  };

  let tv = $state<TvState | null>(null);
  let prompt = $state<Session | null>(null);
  let ref = $state('');
  let detail = $state<FilmDetail | null>(null);
  let current = $state<Session | null>(null);
  let logging = $state<Session | null>(null);
  let error = $state<string | null>(null);
  let busy = $state(false);
  let view = $state<'playlists' | 'diary' | 'lookup'>('playlists');

  function fmt(seconds: number | null): string {
    if (seconds === null) return '?';
    const h = Math.floor(seconds / 3600);
    const m = Math.floor((seconds % 3600) / 60);
    return h ? `${h}h${String(m).padStart(2, '0')}` : `${m} min`;
  }

  async function refresh() {
    try {
      tv = (await api.health()).tv;
      prompt = await api.prompt();
    } catch (e) {
      error = describe(e);
    }
  }
  onMount(refresh);

  async function openFilm(slug: string) {
    ref = slug;
    view = 'lookup';
    await lookup();
  }

  async function lookup(event?: SubmitEvent) {
    event?.preventDefault();
    error = null;
    busy = true;
    try {
      detail = await api.film(ref);
    } catch (e) {
      error = describe(e);
    } finally {
      busy = false;
    }
  }

  async function play(plan: Plan) {
    if (!detail) return;
    error = null;
    busy = true;
    try {
      const { session_id } = await api.play(detail.film.id, plan);
      current = await api.session(session_id);
      while (current.launch_check === 'pending') {
        await new Promise((r) => setTimeout(r, 2000));
        current = await api.session(session_id);
      }
    } catch (e) {
      error = describe(e);
    } finally {
      busy = false;
    }
  }

  async function close(session: Session, status: 'unfinished' | 'not_watched') {
    try {
      await api.close(session.id, status);
      if (current?.id === session.id) current = null;
      await refresh();
    } catch (e) {
      error = describe(e);
    }
  }

  async function logged() {
    if (current?.id === logging?.id) current = null;
    logging = null;
    await refresh();
  }
</script>

<main>
  <header>
    <h1>tvhub</h1>
    {#if tv}<span><span class="dot {tv}"></span>{TV_LABEL[tv]}</span>{/if}
  </header>

  {#if error}<div class="card error">{error}</div>{/if}

  {#if logging}
    <LogForm session={logging} ondone={logged} />
  {:else if prompt && prompt.id !== current?.id}
    <div class="card">
      <span>
        You started <strong>{prompt.title}</strong> on {new Date(prompt.started_at).toLocaleString()}
        {#if prompt.last_position_s !== null}(stopped at ~{fmt(prompt.last_position_s)} of {fmt(prompt.duration_s)}){/if}
      </span>
      <div class="row">
        <button class="primary" onclick={() => (logging = prompt)}>Finished: log it</button>
        <button onclick={() => prompt && close(prompt, 'unfinished')}>Didn't finish</button>
        <button onclick={() => prompt && close(prompt, 'not_watched')}>Didn't watch</button>
      </div>
    </div>
  {/if}

  <nav class="row">
    <button class:primary={view === 'playlists'} onclick={() => (view = 'playlists')}>Playlists</button>
    <button class:primary={view === 'diary'} onclick={() => (view = 'diary')}>Diary</button>
    <button class:primary={view === 'lookup'} onclick={() => (view = 'lookup')}>Lookup</button>
  </nav>

  {#if view === 'playlists'}
    <Playlists onplay={openFilm} />
  {:else if view === 'diary'}
    <Diary />
  {:else}
  <form class="card" onsubmit={lookup}>
    <div class="row">
      <input class="grow" placeholder="Letterboxd film URL or slug" bind:value={ref} required />
      <button class="primary" type="submit" disabled={busy}>Find</button>
    </div>
  </form>

  {#if detail}
    <div class="card">
      <div class="film">
        {#if detail.film.poster_url}<img src={detail.film.poster_url} alt="" />{:else}<div class="poster-placeholder" aria-hidden="true"></div>{/if}
        <div>
          <strong>{detail.film.title}</strong>
          <div class="muted">
            {detail.film.year ?? ''}{#if detail.film.director} · {detail.film.director}{/if}{#if detail.film.runtime} · {detail.film.runtime} min{/if}
          </div>
        </div>
      </div>
      {#if detail.plans.length === 0}
        <p class="muted">Not streaming on your services.</p>
        {#if detail.offers.length}
          <p class="muted">Available on: {detail.offers.map((o) => o.service_name).join(', ')}</p>
        {/if}
      {:else}
        {#each detail.plans as plan, i}
          <button class:primary={i === 0} disabled={busy} onclick={() => play(plan)}>
            {plan.kind === 'deep_link' ? 'Play' : 'Open'} on {plan.service_name}{plan.verified ? ' ✓' : ''}
          </button>
        {/each}
      {/if}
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
</main>
