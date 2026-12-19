<script lang="ts">
  import { api } from './api';
  import AddToPlaylist from './AddToPlaylist.svelte';
  import LogForm from './LogForm.svelte';
  import type { PanelKind } from './filmCard';

  let { kind, filmId, title, ondone }: { kind: PanelKind; filmId: number; title: string; ondone: () => void } =
    $props();

  const today = () => new Date().toLocaleDateString('en-CA');
</script>

{#if kind === 'playlist'}
  <AddToPlaylist {filmId} {ondone} />
{:else}
  <LogForm {title} defaultDate={today()} submit={(body) => api.logFilm(filmId, body)} {ondone} />
{/if}
