<script lang="ts">
  import { onMount } from 'svelte';
  import { api, describe, type PlaylistSummary } from './api';
  import FilmCard from './FilmCard.svelte';
  import FilmPanel from './FilmPanel.svelte';
  import Sheet from './Sheet.svelte';
  import type { PanelKind } from './filmCard';
  import { filmOpenFromFilm, type FilmOpen, type FilmOrigin } from './filmOrigin';
  import InfiniteSentinel from './InfiniteSentinel.svelte';
  import PullToRefresh from './PullToRefresh.svelte';
  import { playlistEntriesList, playlistsCache } from './listCache.svelte';
  import { nowPlaying } from './nowPlayingStore.svelte';
  import { tv } from './tv';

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
  let busy = $state(false);
  let createOpen = $state(false);
  let newName = $state('');
  let renameOpen = $state(false);
  let renameValue = $state('');
  let deleteOpen = $state(false);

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

  async function reload() {
    error = null;
    if (playlist === null) return load();
    const list = playlistEntriesList(playlist);
    list.reset();
    await Promise.all([load(), list.loadInitial()]);
  }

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

  async function create(event: SubmitEvent) {
    event.preventDefault();
    const name = newName.trim();
    if (!name || busy) return;
    busy = true;
    error = null;
    try {
      await api.createPlaylist({ name });
      await load();
      newName = '';
      createOpen = false;
    } catch (e) {
      error = describe(e);
    } finally {
      busy = false;
    }
  }

  function openRename() {
    if (!summary) return;
    renameValue = summary.name;
    renameOpen = true;
  }

  async function rename(event: SubmitEvent) {
    event.preventDefault();
    if (playlist === null) return;
    const name = renameValue.trim();
    if (!name || busy) return;
    busy = true;
    error = null;
    try {
      await api.updatePlaylist(playlist, { name });
      await load();
      renameOpen = false;
    } catch (e) {
      error = describe(e);
    } finally {
      busy = false;
    }
  }

  async function confirmDelete() {
    if (playlist === null) return;
    busy = true;
    error = null;
    try {
      await api.deletePlaylist(playlist);
      playlistEntriesList(playlist).reset();
      deleteOpen = false;
      await load();
      onclose();
    } catch (e) {
      error = describe(e);
    } finally {
      busy = false;
    }
  }

  async function move(filmId: number, delta: number) {
    if (playlist === null || !entries?.items) return;
    const id = playlist;
    const entry = entries.items.find((e) => e.id === filmId);
    if (!entry) return;
    const total = entries.total ?? entries.items.length;
    const target = entry.position + delta;
    if (target < 0 || target >= total) return;
    error = null;
    try {
      await api.moveFilm(id, filmId, target);
      const list = playlistEntriesList(id);
      list.reset();
      await list.loadInitial();
    } catch (e) {
      error = describe(e);
    }
  }

  async function playFilm(filmId: number) {
    error = null;
    try {
      const d = await api.filmById(filmId);
      if (d.plans.length === 0) {
        error = 'Not streaming on your services.';
        return;
      }
      await tv.play(filmId, d.plans[0], () => {});
      await nowPlaying.refreshSessions();
    } catch (e) {
      error = describe(e);
    }
  }
</script>

{#if error}<div class="card error">{error}</div>{/if}

{#if createOpen}
  <Sheet title="New playlist" onclose={() => (createOpen = false)}>
    {#snippet children(close)}
      <form class="row" onsubmit={create}>
        <input class="grow" placeholder="Playlist name" bind:value={newName} enterkeyhint="done" />
        <button class="primary" type="submit" disabled={busy || !newName.trim()}>Create</button>
      </form>
      <button type="button" onclick={close}>Cancel</button>
    {/snippet}
  </Sheet>
{/if}

{#if renameOpen}
  <Sheet title="Rename playlist" onclose={() => (renameOpen = false)}>
    {#snippet children(close)}
      <form class="row" onsubmit={rename}>
        <input class="grow" placeholder="Playlist name" bind:value={renameValue} enterkeyhint="done" />
        <button class="primary" type="submit" disabled={busy || !renameValue.trim()}>Save</button>
      </form>
      <button type="button" onclick={close}>Cancel</button>
    {/snippet}
  </Sheet>
{/if}

{#if deleteOpen}
  <Sheet title="Delete playlist?" onclose={() => (deleteOpen = false)}>
    {#snippet children(close)}
      <p class="muted">This removes the playlist and its films from tvhub. Letterboxd is not touched.</p>
      <div class="row">
        <button class="primary" type="button" disabled={busy} onclick={confirmDelete}>Delete</button>
        <button type="button" onclick={close}>Cancel</button>
      </div>
    {/snippet}
  </Sheet>
{/if}

<PullToRefresh onrefresh={reload}>
{#if playlist !== null}
  <button onclick={onclose}>← Playlists</button>
  {#if summary && entries}
    {@const playlistName = summary.name}
    <div class="card">
      <h2>{playlistName}</h2>
      {#if summary.description}<p class="muted">{summary.description}</p>{/if}
      <div class="row">
        <button onclick={openRename}>Rename</button>
        <button onclick={() => (deleteOpen = true)}>Delete</button>
      </div>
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
              { label: 'Play', action: () => playFilm(entry.id) },
              ...(entry.position > 0 ? [{ label: 'Move up', action: () => move(entry.id, -1) }] : []),
              ...(entry.position < (entries.total ?? 0) - 1
                ? [{ label: 'Move down', action: () => move(entry.id, 1) }]
                : []),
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
  <div class="card">
    <p class="muted">No playlists yet.</p>
    <div class="row"><button onclick={() => (createOpen = true)}>＋ New playlist</button></div>
  </div>
{:else}
  <div class="row"><button onclick={() => (createOpen = true)}>＋ New playlist</button></div>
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
</PullToRefresh>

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
