<script lang="ts">
  import { describe, type Session } from './api';
  import { clock } from './nowPlaying';
  import { nowPlaying } from './nowPlayingStore.svelte';
  import { resumeSession } from './resume';

  let busyId = $state<number | null>(null);
  let error = $state<string | null>(null);

  const list = $derived(nowPlaying.sessions?.continue_watching ?? []);

  async function resume(s: Session) {
    busyId = s.id;
    error = null;
    try {
      error = await resumeSession(s);
    } catch (e) {
      error = describe(e);
    } finally {
      busyId = null;
    }
  }
</script>

{#if list.length > 0}
  <h2>Continue watching</h2>
  {#if error}<div class="card error">{error}</div>{/if}
  <div class="card">
    {#each list as s (s.id)}
      <div class="row">
        {#if s.poster_url}<img class="poster" src={s.poster_url} alt="" />{/if}
        <span class="grow">
          <strong>{s.title}</strong>
          {#if s.last_position_s !== null}
            <span class="muted">Stopped at {clock(s.last_position_s)}{#if s.duration_s} of {clock(s.duration_s)}{/if}</span>
          {/if}
        </span>
        <button
          class="primary"
          disabled={busyId === s.id || nowPlaying.tvDown}
          onclick={() => resume(s)}>
          {busyId === s.id ? 'Resuming…' : 'Resume'}
        </button>
      </div>
    {/each}
  </div>
{/if}

<style>
  h2 { font-size: 1.1rem; margin: 0.5rem 0 0; }
  .poster { width: 44px; aspect-ratio: 2 / 3; object-fit: cover; border-radius: 4px; }
</style>
