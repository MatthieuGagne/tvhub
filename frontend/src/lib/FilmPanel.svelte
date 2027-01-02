<script lang="ts">
  import { api } from './api';
  import AddToPlaylist from './AddToPlaylist.svelte';
  import LogForm from './LogForm.svelte';
  import Sheet from './Sheet.svelte';
  import type { PanelKind } from './filmCard';

  let {
    kind,
    filmId,
    title,
    ondone,
    onclose,
  }: { kind: PanelKind; filmId: number; title: string; ondone: () => void; onclose: () => void } = $props();

  const today = () => new Date().toLocaleDateString('en-CA');
</script>

{#if kind === 'playlist'}
  <Sheet title="Add “{title}” to a playlist" {onclose}>
    {#snippet children(close)}
      <AddToPlaylist {filmId} {ondone} />
      <button type="button" onclick={close}>Cancel</button>
    {/snippet}
  </Sheet>
{:else}
  <LogForm {title} {filmId} defaultDate={today()} submit={(body, key) => api.logFilm(filmId, body, key)} {ondone} {onclose} />
{/if}
