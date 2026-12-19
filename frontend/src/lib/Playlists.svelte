<script lang="ts">
  import { onMount } from 'svelte';
  import { api, describe, type PlaylistDetail, type PlaylistSummary } from './api';
  import FilmCard from './FilmCard.svelte';
  import FilmPanel from './FilmPanel.svelte';
  import type { PanelKind } from './filmCard';

  let { onopen }: { onopen: (id: number) => void } = $props();

  let playlists = $state<PlaylistSummary[] | null>(null);
  let detail = $state<PlaylistDetail | null>(null);
  let error = $state<string | null>(null);
  let panel = $state<{ filmId: number; kind: PanelKind } | null>(null);

  async function load() {
    try {
      playlists = await api.playlists();
    } catch (e) {
      error = describe(e);
    }
  }
  onMount(load);

  async function open(id: number) {
    error = null;
    try {
      detail = await api.playlist(id);
    } catch (e) {
      error = describe(e);
    }
  }

  async function remove(filmId: number) {
    if (!detail) return;
    error = null;
    try {
      const id = detail.playlist.id;
      await api.removeFromPlaylist(id, filmId);
      [detail, playlists] = await Promise.all([api.playlist(id), api.playlists()]);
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
        <FilmCard
          title={entry.title}
          year={entry.year}
          posterUrl={entry.poster_url}
          onclick={() => onopen(entry.id)}
          menu={[
            { label: 'Add to playlist', action: () => (panel = { filmId: entry.id, kind: 'playlist' }) },
            { label: 'Log / rate', action: () => (panel = { filmId: entry.id, kind: 'log' }) },
            { label: 'Remove from playlist', action: () => remove(entry.id) },
          ]}
        >
          {#if panel?.filmId === entry.id}
            <FilmPanel kind={panel.kind} filmId={entry.id} title={entry.title} ondone={() => (panel = null)} />
          {/if}
        </FilmCard>
      {/each}
    {/if}
  </div>
{:else if playlists === null}
  {#if !error}<p class="muted">Loading…</p>{/if}
{:else if playlists.length === 0}
  <div class="card"><p class="muted">No playlists yet.</p></div>
{:else}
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
  .playlist {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 0.75rem;
    text-align: left;
  }
  .playlist img { width: 40px; border-radius: 4px; }
  .playlist span { display: grid; gap: 0.15rem; }
</style>
