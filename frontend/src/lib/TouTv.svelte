<script lang="ts">
  import { onMount } from 'svelte';
  import { api, describe, type TouTvKind, type TouTvTitle } from './api';
  import { tv } from './tv';

  let { tvDown = false }: { tvDown?: boolean } = $props();

  let kind = $state<TouTvKind>('film');
  let byKind = $state<Record<TouTvKind, TouTvTitle[] | null>>({ film: null, serie: null });
  let query = $state('');
  let message = $state<string | null>(null);
  let error = $state<string | null>(null);
  let busy = $state(false);

  function normalize(text: string): string {
    return text.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
  }

  let filtered = $derived(
    (byKind[kind] ?? []).filter(
      (title) => !query.trim() || normalize(title.title).includes(normalize(query.trim())),
    ),
  );

  async function load(k: TouTvKind) {
    if (byKind[k] !== null) return;
    try {
      byKind[k] = await api.toutvTitles(k);
    } catch (e) {
      error = describe(e);
    }
  }
  onMount(() => load('film'));

  function selectKind(k: TouTvKind) {
    kind = k;
    message = null;
    void load(k);
  }

  function search(event: SubmitEvent) {
    event.preventDefault();
  }

  async function refresh() {
    error = null;
    message = null;
    busy = true;
    try {
      const all = await api.toutvRefresh();
      byKind = {
        film: all.filter((t) => t.kind === 'film'),
        serie: all.filter((t) => t.kind === 'serie'),
      };
    } catch (e) {
      error = describe(e);
    } finally {
      busy = false;
    }
  }

  async function launch(title: TouTvTitle) {
    if (tvDown) return;
    error = null;
    message = null;
    busy = true;
    try {
      await tv.toutvLaunch(title.kind, title.slug);
      message = 'Opened on TOU.TV';
    } catch (e) {
      error = describe(e);
    } finally {
      busy = false;
    }
  }
</script>

{#if error}<div class="card error">{error}</div>{/if}

<div class="row">
  <button class:primary={kind === 'film'} onclick={() => selectKind('film')}>Films</button>
  <button class:primary={kind === 'serie'} onclick={() => selectKind('serie')}>Séries</button>
</div>

<form class="row" onsubmit={search}>
  <input class="grow" placeholder="Search TOU.TV {kind === 'film' ? 'films' : 'series'}" bind:value={query} />
  <button class="primary" type="submit" disabled={busy}>Search</button>
  <button type="button" onclick={refresh} disabled={busy}>Refresh</button>
</form>

{#if message}<div class="card">{message}</div>{/if}

{#if byKind[kind] === null}
  {#if !error}<p class="muted">Loading…</p>{/if}
{:else if filtered.length === 0}
  <div class="card"><p class="muted">No films found</p></div>
{:else}
  {#each filtered as title (title.slug)}
    <button class="film-row" disabled={busy || tvDown} onclick={() => launch(title)}>
      <span>
        <strong>{title.title}</strong>
        <span class="muted">{title.info}</span>
      </span>
      {#if title.tier === 'Premium'}<span class="tag">Premium</span>{/if}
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
