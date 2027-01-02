<script lang="ts">
  import { recentSearches } from './recentSearches.svelte';

  let { onpick }: { onpick: (query: string, segment: 'all' | 'lookup') => void } = $props();
</script>

{#if recentSearches.items.length}
  <div class="card">
    <div class="row">
      <strong class="grow">Recent searches</strong>
      <button type="button" onclick={() => recentSearches.clear()}>Clear</button>
    </div>
    {#each recentSearches.items as r (r.query)}
      <div class="row">
        <button type="button" class="grow" onclick={() => onpick(r.query, r.segment)}>{r.query}</button>
        <button type="button" aria-label="Dismiss" onclick={() => recentSearches.dismiss(r.query)}>×</button>
      </div>
    {/each}
  </div>
{/if}
