<script lang="ts">
  import { onMount } from 'svelte';
  import { api, describe, type DiaryEntry } from './api';

  let { onopen }: { onopen: (filmId: number) => void } = $props();

  let entries = $state<DiaryEntry[] | null>(null);
  let error = $state<string | null>(null);

  onMount(async () => {
    try {
      entries = await api.diary();
    } catch (e) {
      error = describe(e);
    }
  });
</script>

{#if error}<div class="card error">{error}</div>{/if}
{#if entries === null}
  {#if !error}<p class="muted">Loading…</p>{/if}
{:else if entries.length === 0}
  <div class="card"><p class="muted">No diary entries yet.</p></div>
{:else}
  {#each entries as entry (entry.id)}
    <div class="card">
      <div class="row">
        <button class="title" onclick={() => onopen(entry.film_id)}>{entry.title}</button>
        <span class="muted">{entry.year ?? ''}</span>
        {#if entry.rating !== null}<span>★ {entry.rating}</span>{/if}
        {#if entry.rewatch}<span class="muted">rewatch</span>{/if}
      </div>
      <div class="muted">{entry.watched_date}</div>
      {#if entry.review_text}<p>{entry.review_text}</p>{/if}
      {#if entry.tags}<div class="muted">{entry.tags}</div>{/if}
    </div>
  {/each}
{/if}

<style>
  p { margin: 0; white-space: pre-wrap; }
  .title { border: 0; background: none; padding: 0; min-height: 0; font-weight: 700; text-align: left; }
</style>
