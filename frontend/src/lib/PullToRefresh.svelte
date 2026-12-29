<script lang="ts">
  import type { Snippet } from 'svelte';
  import { OWN_GESTURE_ATTR, PULL_REST_PX, PULL_THRESHOLD_PX, pullOffset } from './gestures';
  import { sheets } from './Sheet.svelte';

  // Pulling down while the page is scrolled to the top runs `onrefresh`; a spinner shows until a returned
  // promise settles.
  let { onrefresh, children }: { onrefresh: () => unknown; children: Snippet } = $props();

  let startY: number | null = null;
  let pull = $state(0);
  let refreshing = $state(false);
  const height = $derived(refreshing ? PULL_REST_PX : pull);

  function start(e: TouchEvent) {
    if (refreshing || window.scrollY > 0 || sheets.open > 0) return;
    if ((e.target as Element).closest(`[${OWN_GESTURE_ATTR}]`)) return;
    startY = e.touches[0].clientY;
  }

  function move(e: TouchEvent) {
    if (startY === null) return;
    pull = pullOffset(e.touches[0].clientY - startY);
  }

  async function end() {
    if (startY === null) return;
    startY = null;
    const triggered = pull >= PULL_THRESHOLD_PX;
    pull = 0;
    if (!triggered) return;
    refreshing = true;
    try {
      await onrefresh();
    } finally {
      refreshing = false;
    }
  }
</script>

<!-- Touch-only gesture, and the only refresh control on TOU.TV and Recommended (the app runs on a phone). -->
<!-- svelte-ignore a11y_no_static_element_interactions -->
<div class="ptr" ontouchstart={start} ontouchmove={move} ontouchend={end} ontouchcancel={end}>
  {#if height > 0}
    <div class="ptr-indicator" style:height="{height}px" role="status" aria-label={refreshing ? 'Refreshing' : 'Pull to refresh'}>
      <span
        class="spinner"
        class:still={!refreshing}
        class:ready={pull >= PULL_THRESHOLD_PX}
        style:transform={refreshing ? undefined : `rotate(${pull * 4}deg)`}
        aria-hidden="true"></span>
    </div>
  {/if}
  {@render children()}
</div>

<style>
  /* Takes over the page's grid (main in app.css) one level down; the indicator cancels its own gap. */
  .ptr { display: grid; grid-template-columns: inherit; gap: inherit; }
  .ptr > :global(*) { min-width: 0; }
  .ptr-indicator { display: flex; align-items: center; justify-content: center; overflow: hidden; margin-bottom: -1rem; }
  .spinner.still { animation: none; }
  .spinner.ready { border-color: var(--accent); border-top-color: transparent; }
</style>
