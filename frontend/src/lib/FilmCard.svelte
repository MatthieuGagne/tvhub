<script lang="ts">
  import type { Snippet } from 'svelte';
  import { availabilityBadge, initials, metaLine, type MenuItem } from './filmCard';
  import Sheet from './Sheet.svelte';
  import { longPress } from './gestures';

  let {
    title,
    year = null,
    posterUrl = null,
    meta = [],
    availability = null,
    tag = null,
    variant = 'compact',
    wide = false,
    onclick,
    disabled = false,
    menu = [],
    children,
    actions,
    handle,
  }: {
    title: string;
    year?: number | null;
    posterUrl?: string | null;
    meta?: (string | number | null | undefined | false)[];
    availability?: string[] | null;
    tag?: string | null;
    variant?: 'compact' | 'detailed';
    /** Landscape (16:9) art instead of a 2:3 poster. */
    wide?: boolean;
    onclick: () => void;
    disabled?: boolean;
    menu?: MenuItem[];
    children?: Snippet;
    actions?: Snippet;
    /** Rendered before the card's main button, e.g. a drag handle. */
    handle?: Snippet;
  } = $props();

  let menuOpen = $state(false);
  // One attachment per card: callers rebuild `menu` every render, so it is read at fire time.
  const pressMenu = longPress(() => (menuOpen = menu.length > 0));
  const line = $derived(metaLine(meta));
  const badge = $derived(availabilityBadge(availability));

  function choose(item: MenuItem) {
    menuOpen = false;
    item.action();
  }
</script>

<div class="card film-card {variant}" class:wide>
  <div class="film-card-head">
    {@render handle?.()}
    <button
      type="button"
      class="film-card-main"
      {disabled}
      {onclick}
      {@attach pressMenu}>
      {#if posterUrl}
        <img class="film-card-poster" src={posterUrl} alt="" />
      {:else}
        <span class="film-card-poster placeholder" aria-hidden="true">{initials(title)}</span>
      {/if}
      <span class="film-card-text">
        <span><strong>{title}</strong>{#if year}{' '}<span class="muted">({year})</span>{/if}</span>
        {#if line}<span class="muted film-card-meta">{line}</span>{/if}
        {#if tag}<span class="film-card-tag">{tag}</span>{/if}
      </span>
      {#if badge}<span class="film-card-badge" class:ok={badge.ok}>{badge.text}</span>{/if}
    </button>
    {#if menu.length}
      <button
        type="button"
        class="film-card-more"
        aria-label="More actions"
        aria-haspopup="dialog"
        onclick={() => (menuOpen = true)}>⋯</button>
    {/if}
  </div>
  {#if menuOpen}
    <Sheet title={year ? `${title} (${year})` : title} onclose={() => (menuOpen = false)}>
      {#snippet children(close)}
        <div class="film-card-menu">
          {#each menu as item (item.label)}
            <button type="button" onclick={() => choose(item)}>{item.label}</button>
          {/each}
          <button type="button" class="cancel" onclick={close}>Cancel</button>
        </div>
      {/snippet}
    </Sheet>
  {/if}
  {@render children?.()}
  {#if actions}<div class="row">{@render actions()}</div>{/if}
</div>
