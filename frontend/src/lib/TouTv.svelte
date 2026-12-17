<script lang="ts">
  import { onMount } from 'svelte';
  import { api, describe, type TouTvFilm } from './api';

  let films = $state<TouTvFilm[] | null>(null);
  let query = $state('');
  let submitted = $state('');
  let message = $state<string | null>(null);
  let error = $state<string | null>(null);
  let busy = $state(false);

  function normalize(text: string): string {
    return text.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
  }

  let filtered = $derived(
    (films ?? []).filter((film) => !submitted || normalize(film.title).includes(normalize(submitted))),
  );

  async function load() {
    try {
      films = await api.toutvFilms();
    } catch (e) {
      error = describe(e);
    }
  }
  onMount(load);

  function search(event: SubmitEvent) {
    event.preventDefault();
    submitted = query.trim();
    message = null;
  }

  async function refresh() {
    error = null;
    message = null;
    busy = true;
    try {
      films = await api.toutvRefresh();
    } catch (e) {
      error = describe(e);
    } finally {
      busy = false;
    }
  }

  async function launch(film: TouTvFilm) {
    error = null;
    message = null;
    busy = true;
    try {
      await api.toutvLaunch(film.slug);
      message = 'Opened on TOU.TV';
    } catch (e) {
      error = describe(e);
    } finally {
      busy = false;
    }
  }
</script>

{#if error}<div class="card error">{error}</div>{/if}

<form class="row" onsubmit={search}>
  <input class="grow" placeholder="Search TOU.TV films" bind:value={query} />
  <button class="primary" type="submit" disabled={busy}>Search</button>
  <button type="button" onclick={refresh} disabled={busy}>Refresh</button>
</form>

{#if message}<div class="card">{message}</div>{/if}

{#if films === null}
  {#if !error}<p class="muted">Loading…</p>{/if}
{:else if filtered.length === 0}
  <div class="card"><p class="muted">No films found</p></div>
{:else}
  {#each filtered as film (film.slug)}
    <button class="film-row" disabled={busy} onclick={() => launch(film)}>
      <span>
        <strong>{film.title}</strong>
        <span class="muted">{film.info}</span>
      </span>
      {#if film.tier === 'Premium'}<span class="tag">Premium</span>{/if}
    </button>
  {/each}
{/if}

<style>
  .film-row {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 0.75rem;
    text-align: left;
  }
  .film-row > span:first-child { display: grid; gap: 0.15rem; }
  .tag {
    border: 1px solid var(--accent);
    color: var(--accent);
    border-radius: 999px;
    padding: 0.1rem 0.5rem;
    font-size: 0.75rem;
    white-space: nowrap;
  }
</style>
