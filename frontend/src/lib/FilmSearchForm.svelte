<script lang="ts">
  import type { Snippet } from 'svelte';
  import type { SearchHit } from './api';
  import type { FilmSearch } from './films.svelte';

  let {
    search,
    placeholder,
    onsubmit,
    actions,
    hit,
    stale = false,
    card = true,
    hideResults = false,
    more,
    loading,
  }: {
    search: FilmSearch;
    placeholder: string;
    onsubmit: (event: SubmitEvent) => void;
    /** The Find/Cancel button row. */
    actions: Snippet;
    /** One result card. */
    hit: Snippet<[hit: SearchHit]>;
    /** Dim the results when they no longer match what is in the search box. */
    stale?: boolean;
    /** True renders the form and its empty state as standalone cards (Lookup); false renders a plain nested form (Now Playing). */
    card?: boolean;
    /** Suppress the results, empty and loading region (Lookup shows a film card instead). */
    hideResults?: boolean;
    /** Optional pagination ("More results"). */
    more?: Snippet;
    /** Optional loading state while the first page is fetching. */
    loading?: Snippet;
  } = $props();
</script>

<form class:card class:plain={!card} onsubmit={onsubmit} novalidate>
  <div class="row">
    <input
      class="grow"
      {placeholder}
      bind:value={search.query}
      enterkeyhint="search"
      oninput={() => (search.queryError = null)}
    />
    {#if search.query}
      <button type="button" class="clear" aria-label="Clear search" onclick={() => search.clearQuery()}>×</button>
    {/if}
  </div>
  <div class="row">
    {@render actions()}
  </div>
  {#if search.queryError}<p class="error">{search.queryError}</p>{/if}
  {#if search.error}<p class="error">{search.error}</p>{/if}
</form>

{#if !hideResults}
  {#if search.results.items !== null}
    {#if search.results.items.length === 0}
      {#if card}
        <div class="card" class:stale><p class="muted">No films found</p></div>
      {:else}
        <p class="muted">No films found</p>
      {/if}
    {:else}
      <div class="list" class:stale>
        {#each search.results.items as result (result.tmdb_id)}
          {@render hit(result)}
        {/each}
      </div>
      {#if more}{@render more()}{/if}
    {/if}
  {:else if search.searching}
    {#if loading}{@render loading()}{/if}
  {/if}
{/if}

<style>
  .clear { padding: 0 0.5rem; flex-shrink: 0; }
  .stale { opacity: 0.5; transition: opacity 0.15s; }
  .plain { display: grid; gap: 0.5rem; min-width: 0; }
</style>
