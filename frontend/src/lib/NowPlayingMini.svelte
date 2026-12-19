<script lang="ts">
  import { onMount } from 'svelte';
  import { AD_LABEL, clock, STATE_LABEL } from './nowPlaying';
  import { nowPlaying } from './nowPlayingStore.svelte';
  import { tv } from './tv';

  let { onopen }: { onopen: () => void } = $props();

  let failed = $state(false);
  const v = $derived(nowPlaying.view);
  const title = $derived(v.matched && v.open ? v.open.title : (v.tv?.app?.name ?? v.open?.title ?? ''));

  onMount(() => nowPlaying.start());

  async function toggle(event: MouseEvent) {
    event.stopPropagation(); // the strip itself opens the tab
    failed = false;
    try {
      await tv.press('Play');
      await nowPlaying.pollTv();
    } catch {
      failed = true;
    }
  }
</script>

{#if v.media || v.open}
  <div
    class="card mini"
    role="button"
    tabindex="0"
    onclick={onopen}
    onkeydown={(e) => {
      if (e.currentTarget !== e.target) return;
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        onopen();
      }
    }}
  >
    <div class="row">
      <div class="grow">
        <strong>{title}</strong>{#if v.open}<span class="badge" title="A session is open">●</span>{/if}
        <div class="muted">
          {#if v.media && v.tv}
            {v.ad ? AD_LABEL : STATE_LABEL[v.tv.state]}{#if v.remaining_s !== null}{` · ${clock(v.remaining_s)} left`}{/if}
          {:else}
            Not playing
          {/if}
        </div>
      </div>
      {#if v.media}
        <button type="button" title="Play / pause" class:error={failed} onclick={toggle}>⏯</button>
      {/if}
    </div>
  </div>
{/if}

<style>
  .mini { padding: 0.5rem 0.75rem; cursor: pointer; }
  .badge { color: var(--accent); margin-left: 0.4rem; font-size: 0.7rem; vertical-align: middle; }
</style>
