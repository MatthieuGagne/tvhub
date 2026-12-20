<script lang="ts">
  import { onMount } from 'svelte';
  import { api, describe, type DiaryEntry, type LetterboxdStatus } from './api';
  import FilmCard from './FilmCard.svelte';
  import FilmPanel from './FilmPanel.svelte';
  import type { PanelKind } from './filmCard';
  import { backCloses } from './backCloses.svelte';
  import { filmOpenFromDiaryEntry, type FilmOpen, type FilmOrigin } from './filmOrigin';
  import { diaryCache } from './listCache.svelte';

  let { onopen }: { onopen: (open: FilmOpen, origin: FilmOrigin) => void } = $props();

  let entries = $state<DiaryEntry[] | null>(diaryCache.entries);
  let status = $state<LetterboxdStatus | null>(diaryCache.status);
  let error = $state<string | null>(null);
  let busy = $state(false);
  let panel = $state<{ entryId: number; kind: PanelKind } | null>(null);
  backCloses(() => panel !== null, () => (panel = null));

  const waiting = $derived((status?.counts.pending ?? 0) + (status?.counts.failed ?? 0));
  const changes = $derived((status?.counts.dirty ?? 0) + (status?.counts.deleted ?? 0));

  async function load() {
    try {
      const [list, lb] = await Promise.all([api.diary(), api.letterboxdStatus()]);
      entries = list;
      status = lb;
      diaryCache.entries = list;
      diaryCache.status = lb;
      error = null;
    } catch (e) {
      error = describe(e);
    }
  }

  onMount(() => {
    if (diaryCache.entries === null) void load();
  });

  async function panelDone() {
    panel = null;
    await load();
  }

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
    <FilmCard
      title={entry.title}
      year={entry.year}
      posterUrl={entry.poster_url}
      meta={[entry.watched_date, entry.rating !== null && `★ ${entry.rating}`, !!entry.rewatch && 'rewatch']}
      onclick={() => onopen(filmOpenFromDiaryEntry(entry), { kind: 'diary' })}
      menu={[
        { label: 'Add to playlist', action: () => (panel = { entryId: entry.id, kind: 'playlist' }) },
        { label: 'Log / rate', action: () => (panel = { entryId: entry.id, kind: 'log' }) },
      ]}
    >
      {#if entry.review_text}<p>{entry.review_text}</p>{/if}
      {#if entry.tags}<div class="muted">{entry.tags}</div>{/if}
      {#if panel?.entryId === entry.id}
        <FilmPanel kind={panel.kind} filmId={entry.film_id} title={entry.title} ondone={panelDone} />
      {/if}
    </FilmCard>
  {/each}
{/if}

<style>
  p { margin: 0; white-space: pre-wrap; }
</style>
