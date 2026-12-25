<script lang="ts">
  import type { Snippet } from 'svelte';
  import { PULL_THRESHOLD_PX, pullOffset } from './gestures';

  // Pulling down while the page is scrolled to the top runs `onrefresh`; a spinner shows until it settles.
  let { onrefresh, children }: { onrefresh: () => Promise<unknown>; children: Snippet } = $props();

  let startY: number | null = null;
  let pull = $state(0);
  let refreshing = $state(false);

  function start(e: TouchEvent) {
    // A bottom sheet locks body scroll; gestures inside it are not a pull.
    if (refreshing || window.scrollY > 0 || document.body.style.overflow === 'hidden') return;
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

<!-- Touch-only gesture; every action it offers also has an explicit Refresh control. -->
<!-- svelte-ignore a11y_no_static_element_interactions -->
<div class="ptr" ontouchstart={start} ontouchmove={move} ontouchend={end} ontouchcancel={end}>
  {#if refreshing || pull > 0}
    <div class="ptr-indicator" style:height="{refreshing ? PULL_THRESHOLD_PX / 1.5 : pull}px" role="status" aria-label={refreshing ? 'Refreshing' : 'Pull to refresh'}>
      <span class="spinner" class:ready={pull >= PULL_THRESHOLD_PX} class:still={!refreshing} style:transform={refreshing ? undefined : `rotate(${pull * 4}deg)`} aria-hidden="true"></span>
    </div>
  {/if}
  {@render children()}
</div>

<style>
  .ptr { display: grid; gap: 1rem; }
  .ptr-indicator { display: flex; align-items: center; justify-content: center; overflow: hidden; margin-bottom: -1rem; }
  .spinner.still { animation: none; }
  .spinner.ready { border-color: var(--accent); border-top-color: transparent; }
</style>
