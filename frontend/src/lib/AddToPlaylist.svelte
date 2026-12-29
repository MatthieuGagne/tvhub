<script lang="ts">
  import { onMount } from 'svelte';
  import { api, describe, type PlaylistSummary } from './api';

  let { filmId, ondone }: { filmId: number; ondone?: () => void } = $props();

  let playlists = $state<PlaylistSummary[]>([]);
  let selected = $state<number | null>(null);
  let message = $state<string | null>(null);
  let error = $state<string | null>(null);
  let busy = $state(false);
  let newName = $state('');
  let createOpen = $state(false);

  onMount(async () => {
    try {
      playlists = await api.playlists();
      selected = playlists[0]?.id ?? null;
    } catch (e) {
      error = describe(e);
    }
  });

  async function add(event: SubmitEvent) {
    event.preventDefault();
    const playlist = playlists.find((p) => p.id === selected);
    if (!playlist) return;
    error = null;
    message = null;
    busy = true;
    try {
      const { added } = await api.addToPlaylist(playlist.id, filmId);
      message = added ? `Added to ${playlist.name}` : `Already in ${playlist.name}`;
      if (added) ondone?.();
    } catch (e) {
      error = describe(e);
    } finally {
      busy = false;
    }
  }

  async function createAndAdd(event: SubmitEvent) {
    event.preventDefault();
    const name = newName.trim();
    if (!name || busy) return;
    error = null;
    message = null;
    busy = true;
    try {
      const playlist = await api.createPlaylist({ name });
      playlists = [...playlists, { ...playlist, film_count: 0, poster_url: null }];
      selected = playlist.id;
      newName = '';
      createOpen = false;
      const { added } = await api.addToPlaylist(playlist.id, filmId);
      message = added ? `Added to ${playlist.name}` : `Already in ${playlist.name}`;
      if (added) ondone?.();
    } catch (e) {
      error = describe(e);
    } finally {
      busy = false;
    }
  }
</script>

{#if playlists.length}
  <form class="row" onsubmit={add}>
    <select class="grow" bind:value={selected} aria-label="Playlist">
      {#each playlists as playlist (playlist.id)}
        <option value={playlist.id}>{playlist.name}</option>
      {/each}
    </select>
    <button type="submit" disabled={busy}>Add to playlist</button>
  </form>
{/if}
{#if createOpen}
  <form class="row" onsubmit={createAndAdd}>
    <input class="grow" placeholder="Playlist name" bind:value={newName} enterkeyhint="done" aria-label="Playlist name" />
    <button class="primary" type="submit" disabled={busy || !newName.trim()}>Create & add</button>
  </form>
  <button type="button" class="cancel" onclick={() => (createOpen = false)}>Cancel</button>
{:else}
  <div class="row">
    <button type="button" onclick={() => (createOpen = true)}>＋ New playlist</button>
  </div>
{/if}
{#if message}<p class="muted">{message}</p>{/if}
{#if error}<p class="error">{error}</p>{/if}
