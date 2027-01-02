<script lang="ts">
  import type { TouTvTitle } from './api';
  import FilmCard from './FilmCard.svelte';
  import type { PanelKind } from './filmCard';
  import { toutvPlay } from './toutvPlay.svelte';

  let {
    title,
    tvDown,
    onopen,
    onpanel,
  }: {
    title: TouTvTitle;
    tvDown: boolean;
    onopen: (title: TouTvTitle) => void;
    onpanel: (title: TouTvTitle, kind: PanelKind) => void;
  } = $props();
</script>

{#if title.tmdb_id !== null}
  <FilmCard
    title={title.title}
    year={title.year}
    posterUrl={title.poster_url || title.image_url || null}
    meta={title.info.split('|').map((part) => part.trim())}
    tag={title.tier === 'Premium' ? 'Premium' : null}
    menu={[
      { label: 'Add to playlist', action: () => onpanel(title, 'playlist') },
      { label: 'Log / rate', action: () => onpanel(title, 'log') },
    ]}
    onclick={() => onopen(title)}
  />
{:else}
  <FilmCard
    title={title.title}
    posterUrl={title.image_url || null}
    wide
    meta={title.info.split('|').map((part) => part.trim())}
    tag={title.tier === 'Premium' ? 'Premium' : null}
    disabled={toutvPlay.busy || tvDown}
    onclick={() => toutvPlay.launch(title, tvDown)}
  />
{/if}
