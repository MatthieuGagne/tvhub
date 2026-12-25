<script lang="ts">
  import { onMount } from 'svelte';
  import { api, describe, type DiaryEntry, type LetterboxdStatus } from './api';
  import FilmCard from './FilmCard.svelte';
  import FilmPanel from './FilmPanel.svelte';
  import InfiniteSentinel from './InfiniteSentinel.svelte';
  import PullToRefresh from './PullToRefresh.svelte';
  import type { PanelKind } from './filmCard';
  import { filmOpenFromDiaryEntry, type FilmOpen, type FilmOrigin } from './filmOrigin';
  import { diaryList, diaryCache } from './listCache.svelte';

  let { onopen }: { onopen: (open: FilmOpen, origin: FilmOrigin) => void } = $props();

  let status = $state<LetterboxdStatus | null>(diaryCache.status);
  let error = $state<string | null>(null);
  let busy = $state(false);
  let panel = $state<{ entryId: number; kind: PanelKind } | null>(null);

  const entries = diaryList;

  // The Diary comes newest first, so a month's entries are consecutive.
  const months = $derived.by(() => {
    type Month = { key: string; label: string; items: DiaryEntry[] };
    const groups: Month[] = [];
    let current = null as Month | null;
    for (const entry of entries.items ?? []) {
      const key = entry.watched_date.slice(0, 7);
      if (current?.key !== key) {
        current = { key, label: monthLabel(key), items: [] };
        groups.push(current);
      }
      current.items.push(entry);
    }
    return groups;
  });

  function monthLabel(key: string): string {
    const [year, month] = key.split('-').map(Number);
    return new Date(year, month - 1, 1).toLocaleDateString('en-CA', { month: 'long', year: 'numeric' });
  }

  const waiting = $derived((status?.counts.pending ?? 0) + (status?.counts.failed ?? 0));
  const changes = $derived((status?.counts.dirty ?? 0) + (status?.counts.deleted ?? 0));

  async function load() {
    const list = entries.loadInitial();
    try {
      status = await api.letterboxdStatus();
      diaryCache.status = status;
      error = null;
    } catch (e) {
      error = describe(e);
    }
    await list;
  }

  onMount(() => {
    if (diaryCache.status === null) void load();
    else void entries.loadInitial();
  });

  async function reload() {
    entries.reset();
    await load();
  }

  async function panelDone() {
    panel = null;
    await reload();
  }

  async function syncNow() {
    busy = true;
    try {
      await api.letterboxdSync();
      await reload();
    } catch (e) {
      error = describe(e);
    } finally {
      busy = false;
    }
  }
</script>

<PullToRefresh onrefresh={reload}>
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
{#if error || entries.error}<div class="card error">{error ?? entries.error}</div>{/if}
{#if entries.items === null}
  {#if !error && !entries.error}<p class="muted">Loading…</p>{/if}
{:else if entries.items.length === 0}
  <div class="card"><p class="muted">No diary entries yet.</p></div>
{:else}
  {#each months as month (month.key)}
  <section class="month-group">
  <h2 class="month">{month.label}</h2>
  {#each month.items as entry (entry.id)}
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
        <FilmPanel kind={panel.kind} filmId={entry.film_id} title={entry.title} ondone={panelDone} onclose={() => (panel = null)} />
      {/if}
    </FilmCard>
  {/each}
  </section>
  {/each}
  {#if entries.hasMore}
    <InfiniteSentinel onNearEnd={() => entries.loadMore()} loading={entries.loadingMore} />
  {/if}
{/if}
</PullToRefresh>

<style>
  p { margin: 0; white-space: pre-wrap; }
  .month-group { display: grid; gap: inherit; }
  /* Pinned under the fixed top bar until its month ends. */
  .month {
    position: sticky;
    top: var(--below-topbar);
    z-index: 10;
    margin: 0;
    padding: 0.4rem 0;
    font-size: 1rem;
    background: var(--bg);
  }
</style>
