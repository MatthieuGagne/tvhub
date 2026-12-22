<script lang="ts">
  import { onMount, untrack } from 'svelte';
  import { api, describe, type PlaylistDetail, type PlaylistSummary } from './api';
  import FilmCard from './FilmCard.svelte';
  import FilmPanel from './FilmPanel.svelte';
  import type { PanelKind } from './filmCard';
  import { filmOpenFromFilm, type FilmOpen, type FilmOrigin } from './filmOrigin';
  import { playlistDetailCache, playlistsCache } from './listCache.svelte';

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
  let fetched = $state<PlaylistDetail | null>(null);
  let error = $state<string | null>(null);
  let panel = $state<{ filmId: number; kind: PanelKind } | null>(null);

  // Prefer the detail just fetched in this session; otherwise reuse the cache from before the film step.
  const detail = $derived(
    playlist === null
      ? null
      : fetched?.playlist.id === playlist
        ? fetched
        : (playlistDetailCache.details[playlist] ?? null),
  );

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
    const cached = untrack(() => playlistDetailCache.details[id]);
    if (cached) return;
    api.playlist(id).then(
      (d) => {
        playlistDetailCache.details[id] = d;
        if (playlist !== id) return;
        fetched = d;
      },
      (e) => {
        if (playlist === id) error = describe(e);
      },
    );
  });

  async function remove(filmId: number) {
    if (!detail) return;
    error = null;
    try {
      const id = detail.playlist.id;
      await api.removeFromPlaylist(id, filmId);
      const [d, items] = await Promise.all([api.playlist(id), api.playlists()]);
      playlistDetailCache.details[id] = d;
      playlistsCache.items = items;
      fetched = d;
      playlists = items;
    } catch (e) {
      error = describe(e);
    }
  }
</script>

{#if error}<div class="card error">{error}</div>{/if}

{#if playlist !== null && detail === null}
  <button onclick={onclose}>← Playlists</button>
  {#if !error}<p class="muted">Loading…</p>{/if}
{:else if detail}
  {@const playlistName = detail.playlist.name}
  <button onclick={onclose}>← Playlists</button>
  <div class="card">
    <h2>{detail.playlist.name}</h2>
    {#if detail.playlist.description}<p class="muted">{detail.playlist.description}</p>{/if}
    {#if detail.entries.length === 0}
      <p class="muted">No films in this playlist.</p>
      <div class="row">
        <button onclick={onfind}>Find films</button>
        <button onclick={onrecommended}>Browse Recommended</button>
      </div>
    {:else}
      {#each detail.entries as entry (entry.id)}
        <FilmCard
          title={entry.title}
          year={entry.year}
          posterUrl={entry.poster_url}
          onclick={() => onopen(filmOpenFromFilm(entry), { kind: 'playlist', name: playlistName })}
          menu={[
            { label: 'Add to playlist', action: () => (panel = { filmId: entry.id, kind: 'playlist' }) },
            { label: 'Log / rate', action: () => (panel = { filmId: entry.id, kind: 'log' }) },
            { label: 'Remove from playlist', action: () => remove(entry.id) },
          ]}
        >
          {#if panel?.filmId === entry.id}
            <FilmPanel kind={panel.kind} filmId={entry.id} title={entry.title} ondone={() => (panel = null)} onclose={() => (panel = null)} />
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
