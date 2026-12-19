<script lang="ts">
  import { onMount } from 'svelte';
  import { api, describe, type PlaylistSummary } from './api';

  let { filmId, ondone }: { filmId: number; ondone?: () => void } = $props();

  let playlists = $state<PlaylistSummary[]>([]);
  let selected = $state<number | null>(null);
  let message = $state<string | null>(null);
  let error = $state<string | null>(null);
  let busy = $state(false);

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
  {#if message}<p class="muted">{message}</p>{/if}
{/if}
{#if error}<p class="error">{error}</p>{/if}
