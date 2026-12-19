<script lang="ts">
  import { onMount } from 'svelte';
  import { api, describe, type DiaryEntry, type LetterboxdStatus } from './api';

  let { onopen }: { onopen: (filmId: number) => void } = $props();

  let entries = $state<DiaryEntry[] | null>(null);
  let status = $state<LetterboxdStatus | null>(null);
  let error = $state<string | null>(null);
  let busy = $state(false);

  const waiting = $derived((status?.counts.pending ?? 0) + (status?.counts.failed ?? 0));
  const changes = $derived((status?.counts.dirty ?? 0) + (status?.counts.deleted ?? 0));

  async function load() {
    try {
      const [list, lb] = await Promise.all([api.diary(), api.letterboxdStatus()]);
      entries = list;
      status = lb;
      error = null;
    } catch (e) {
      error = describe(e);
    }
  }

  onMount(load);

  async function syncNow() {
    busy = true;
    try {
      await api.letterboxdSync();
      await load();
    } catch (e) {
      error = describe(e);
    } finally {
      busy = false;
    }
  }
</script>

{#if status && (waiting > 0 || changes > 0 || status.enabled)}
  <div class="card">
    {#if waiting > 0}
      <div>{waiting} waiting for Letterboxd · copied when the PC syncs</div>
    {/if}
    {#if changes > 0}
      <div>{changes} changes not copied to Letterboxd</div>
    {/if}
    {#if status.enabled}
      <button class="primary" onclick={syncNow} disabled={busy}>{busy ? 'Syncing…' : 'Sync now'}</button>
    {/if}
  </div>
{/if}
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
