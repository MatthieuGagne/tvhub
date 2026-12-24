<script lang="ts">
  import { onMount } from 'svelte';
  import { api, describe, type PlaylistSummary } from './api';
  import FilmCard from './FilmCard.svelte';
  import FilmPanel from './FilmPanel.svelte';
  import type { PanelKind } from './filmCard';
  import { filmOpenFromFilm, type FilmOpen, type FilmOrigin } from './filmOrigin';
  import InfiniteSentinel from './InfiniteSentinel.svelte';
  import { playlistEntriesList, playlistsCache } from './listCache.svelte';

  // `playlist` is the open playlist, owned by the app's back stack: Back closes it.
  let {
    playlist,
    onopen,
    onplaylist,
    onclose,
    onfind,
    onrecommended,
  }: {
    playlist: number | null;
    onopen: (open: FilmOpen, origin: FilmOrigin) => void;
    onplaylist: (id: number) => void;
    onclose: () => void;
    onfind: () => void;
    onrecommended: () => void;
  } = $props();

  let playlists = $state<PlaylistSummary[] | null>(playlistsCache.items);
  let error = $state<string | null>(null);
  let panel = $state<{ filmId: number; kind: PanelKind } | null>(null);

  const summary = $derived(
    playlist === null ? null : (playlistsCache.items ?? []).find((p) => p.id === playlist) ?? null,
  );
  const entries = $derived(playlist === null ? null : playlistEntriesList(playlist));

  async function load() {
    try {
      const items = await api.playlists();
      playlists = items;
      playlistsCache.items = items;
    } catch (e) {
      error = describe(e);
    }
  }
  onMount(() => {
    if (playlistsCache.items === null) void load();
  });

  $effect(() => {
    const id = playlist;
    panel = null;
    if (id === null) return;
    error = null;
    void playlistEntriesList(id).loadInitial();
  });

  async function remove(filmId: number) {
    if (playlist === null) return;
    error = null;
    const id = playlist;
    try {
      await api.removeFromPlaylist(id, filmId);
      const list = playlistEntriesList(id);
      list.reset();
      const [items] = await Promise.all([api.playlists(), list.loadInitial()]);
      playlistsCache.items = items;
      playlists = items;
    } catch (e) {
      error = describe(e);
    }
  }
</script>

{#if error}<div class="card error">{error}</div>{/if}

{#if playlist !== null}
  <button onclick={onclose}>← Playlists</button>
  {#if summary && entries}
    {@const playlistName = summary.name}
    <div class="card">
      <h2>{playlistName}</h2>
      {#if summary.description}<p class="muted">{summary.description}</p>{/if}
      {#if entries.error}<p class="error">{entries.error}</p>{/if}
      {#if entries.items && entries.items.length === 0}
        <p class="muted">No films in this playlist.</p>
        <div class="row">
          <button onclick={onfind}>Find films</button>
          <button onclick={onrecommended}>Browse Recommended</button>
        </div>
      {:else if entries.items}
        {#each entries.items as entry (entry.id)}
          <FilmCard
            title={entry.title}
            year={entry.year}
            posterUrl={entry.poster_url}
            onclick={() => onopen(filmOpenFromFilm(entry), { kind: 'playlist', name: playlistName })}
            menu={[
              { label: 'Add to playlist', action: () => (panel = { filmId: entry.id, kind: 'playlist' }) },
              { label: 'Log / rate', action: () => (panel = { filmId: entry.id, kind: 'log' }) },
              { label: 'Remove from playlist', action: () => void remove(entry.id) },
            ]}
          >
            {#if panel?.filmId === entry.id}
              <FilmPanel kind={panel.kind} filmId={entry.id} title={entry.title} ondone={() => (panel = null)} onclose={() => (panel = null)} />
            {/if}
          </FilmCard>
        {/each}
        {#if entries.hasMore}
          <InfiniteSentinel onNearEnd={() => void entries.loadMore()} loading={entries.loadingMore} />
        {/if}
      {:else}
        <p class="muted">Loading…</p>
      {/if}
    </div>
  {:else if !error}
    <p class="muted">Loading…</p>
  {/if}
{:else if playlists === null}
  {#if !error}<p class="muted">Loading…</p>{/if}
{:else if playlists.length === 0}
  <div class="card"><p class="muted">No playlists yet.</p></div>
{:else}
  {#each playlists as item (item.id)}
    <button class="playlist" onclick={() => onplaylist(item.id)}>
      <span>
        <strong>{item.name}</strong>
        <span class="muted">{item.film_count} {item.film_count === 1 ? 'film' : 'films'}</span>
      </span>
      {#if item.poster_url}<img src={item.poster_url} alt="" />{/if}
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
