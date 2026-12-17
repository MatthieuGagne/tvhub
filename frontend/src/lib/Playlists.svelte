<script lang="ts">
  import { onMount } from 'svelte';
  import { api, describe, type PlaylistDetail, type PlaylistSummary } from './api';

  let { onplay }: { onplay: (slug: string) => void } = $props();

  let imported = $state<boolean | null>(null);
  let playlists = $state<PlaylistSummary[]>([]);
  let detail = $state<PlaylistDetail | null>(null);
  let file = $state<File | null>(null);
  let error = $state<string | null>(null);
  let busy = $state(false);

  async function load() {
    try {
      const status = await api.importStatus();
      imported = status.imported;
      playlists = imported ? await api.playlists() : [];
    } catch (e) {
      error = describe(e);
    }
  }
  onMount(load);

  async function importZip(event: SubmitEvent) {
    event.preventDefault();
    if (!file) return;
    error = null;
    busy = true;
    try {
      await api.importExport(file);
      detail = null;
      await load();
    } catch (e) {
      error = describe(e);
    } finally {
      busy = false;
    }
  }

  async function open(id: number) {
    error = null;
    try {
      detail = await api.playlist(id);
    } catch (e) {
      error = describe(e);
    }
  }
</script>

{#if error}<div class="card error">{error}</div>{/if}

{#if detail}
  <button onclick={() => (detail = null)}>← Playlists</button>
  <div class="card">
    <h2>{detail.playlist.name}</h2>
    {#if detail.playlist.description}<p class="muted">{detail.playlist.description}</p>{/if}
    {#if detail.entries.length === 0}
      <p class="muted">No films in this playlist.</p>
    {:else}
      {#each detail.entries as entry (entry.id)}
        <button class="entry" onclick={() => onplay(entry.letterboxd_slug)}>
          {#if entry.poster_url}
            <img src={entry.poster_url} alt="" />
          {:else}
            <div class="thumb" aria-hidden="true"></div>
          {/if}
          <span>
            <strong>{entry.title}</strong>
            <span class="muted">{entry.year ?? ''}</span>
          </span>
        </button>
      {/each}
    {/if}
  </div>
{:else if imported === false}
  <form class="card" onsubmit={importZip}>
    <strong>Import from Letterboxd</strong>
    <p class="muted">Upload the export ZIP from letterboxd.com/settings/data. This runs once.</p>
    <div class="row">
      <input class="grow" type="file" accept=".zip,application/zip" onchange={(e) => (file = e.currentTarget.files?.[0] ?? null)} />
      <button class="primary" type="submit" disabled={!file || busy}>{busy ? 'Importing…' : 'Import'}</button>
    </div>
  </form>
{:else if imported}
  {#if playlists.length === 0}
    <div class="card"><p class="muted">No playlists yet.</p></div>
  {/if}
  {#each playlists as playlist (playlist.id)}
    <button class="playlist" onclick={() => open(playlist.id)}>
      <span>
        <strong>{playlist.name}</strong>
        <span class="muted">{playlist.film_count} {playlist.film_count === 1 ? 'film' : 'films'}</span>
      </span>
      {#if playlist.poster_url}<img src={playlist.poster_url} alt="" />{/if}
    </button>
  {/each}
{/if}

<style>
  h2 { font-size: 1.1rem; margin: 0; }
  .playlist, .entry {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 0.75rem;
    text-align: left;
  }
  .playlist img { width: 40px; border-radius: 4px; }
  .entry { width: 100%; display: grid; grid-template-columns: 48px 1fr; justify-content: start; }
  .entry img, .entry .thumb { width: 48px; border-radius: 4px; }
  .entry .thumb { aspect-ratio: 2 / 3; background: var(--border); }
  .playlist span, .entry span { display: grid; gap: 0.15rem; }
</style>
