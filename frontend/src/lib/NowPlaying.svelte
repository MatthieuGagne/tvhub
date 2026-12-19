<script lang="ts">
  import { onMount } from 'svelte';
  import type { NowPlaying } from './api';
  import { tv } from './tv';

  let { full = false, tvDown = false }: { full?: boolean; tvDown?: boolean } = $props();

  const POLL_MS = 2000;
  const STATE_LABEL: Record<string, string> = { play: 'Playing', pause: 'Paused', buffer: 'Buffering' };

  let np = $state<NowPlaying | null>(null);

  function clock(s: number): string {
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    const sec = String(s % 60).padStart(2, '0');
    return h ? `${h}:${String(m).padStart(2, '0')}:${sec}` : `${m}:${sec}`;
  }

  async function poll() {
    if (tvDown || document.hidden) {
      if (tvDown) np = null;
      return;
    }
    try {
      np = await tv.nowPlaying();
    } catch {
      np = null; // the header's TV status indicator reports why
    }
  }

  onMount(() => {
    poll();
    const timer = setInterval(poll, POLL_MS);
    document.addEventListener('visibilitychange', poll);
    return () => {
      clearInterval(timer);
      document.removeEventListener('visibilitychange', poll);
    };
  });

  const playing = $derived(np !== null && np.state in STATE_LABEL);
  const progress = $derived(
    np?.position_s != null && np.duration_s ? Math.min(1, np.position_s / np.duration_s) : null,
  );
</script>

{#if np?.app && (full || playing)}
  <div class="card nowplaying" class:mini={!full}>
    <div class="row">
      {#if full}{#await tv.iconUrl(np.app.id) then src}<img class="icon" {src} alt="" />{:catch}{/await}{/if}
      {#if np.film?.poster_url && full}<img class="poster" src={np.film.poster_url} alt="" />{/if}
      <div class="grow">
        <strong>{np.film?.title ?? np.app.name}</strong>
        <div class="muted">
          {#if np.film}{np.app.name} · {/if}{STATE_LABEL[np.state] ?? 'Open'}
          {#if np.position_s != null}· {clock(np.position_s)}{#if np.duration_s}{` / ${clock(np.duration_s)}`}{/if}{/if}
        </div>
      </div>
    </div>
    {#if progress !== null}<progress value={progress}></progress>{/if}
  </div>
{/if}

<style>
  .nowplaying.mini { padding: 0.5rem 0.75rem; gap: 0.4rem; }
  .icon { height: 40px; border-radius: 6px; }
  .poster { width: 48px; border-radius: 4px; }
  progress { width: 100%; height: 6px; accent-color: var(--accent); }
</style>
