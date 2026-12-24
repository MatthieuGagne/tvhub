<script lang="ts">
  import { api, describe, type YouTubeVideo } from './api';
  import { tv } from './tv';

  let { tvDown }: { tvDown: boolean } = $props();

  let query = $state('');
  let searchedQuery = $state('');
  let busy = $state(false);
  let error = $state('');
  let results = $state<YouTubeVideo[] | null>(null);
  let playing = $state<YouTubeVideo | null>(null);
  let next = $state<string | null>(null);
  let hasMore = $state(false);

  async function search(e: Event) {
    e.preventDefault();
    const q = query.trim();
    if (!q) return;
    searchedQuery = q;
    busy = true;
    error = '';
    playing = null;
    try {
      const page = await api.youtubeSearch(q);
      results = page.items;
      next = page.next;
      hasMore = page.has_more;
    } catch (err) {
      error = describe(err);
      results = null;
      next = null;
      hasMore = false;
    } finally {
      busy = false;
    }
  }

  async function loadMore() {
    if (!hasMore || busy) return;
    busy = true;
    error = '';
    try {
    const page = await api.youtubeSearch(searchedQuery, next);
    const seen = new Set((results ?? []).map((v) => v.video_id));
    const fresh = page.items.filter((v) => !seen.has(v.video_id));
    results = [...(results ?? []), ...fresh];
    next = page.next;
    hasMore = page.has_more;
    } catch (err) {
      error = describe(err);
    } finally {
      busy = false;
    }
  }

  async function play(video: YouTubeVideo) {
    if (tvDown || busy) return;
    error = '';
    busy = true;
    try {
      await tv.youtubeLaunch(video.video_id);
      playing = video;
    } catch (err) {
      error = describe(err);
    } finally {
      busy = false;
    }
  }
</script>

{#if error}<div class="card error">{error}</div>{/if}

<form class="row" onsubmit={search}>
  <input class="grow" placeholder="Search YouTube" bind:value={query} />
  <button class="primary" type="submit" disabled={busy}>Search</button>
</form>

{#if playing}
  <div class="card playing">
    <div class="row">
      <strong>{playing.title}</strong>
    </div>
    <p class="muted">Pick your profile on the TV (or the Remote tab) to start playback.</p>
  </div>
{/if}

{#if results === null}
  {#if !error}<p class="muted">Type a query to search YouTube.</p>{/if}
{:else if results.length === 0}
  <div class="card"><p class="muted">No videos found</p></div>
{:else}
  <div class="list">
    {#each results as video (video.video_id)}
      <button type="button" class="card video" disabled={busy || tvDown} onclick={() => play(video)}>
        {#if video.thumbnail_url}
          <img src={video.thumbnail_url} alt="" loading="lazy" />
        {:else}
          <span class="thumb" aria-hidden="true"></span>
        {/if}
        <span class="meta">
          <strong>{video.title}</strong>
          <span class="muted">{video.channel}</span>
        </span>
      </button>
    {/each}
  </div>
  {#if hasMore}
    <button class="primary" onclick={loadMore} disabled={busy}>More results</button>
  {/if}
{/if}

<style>
  .playing { border-color: var(--accent); }
  .video { display: flex; gap: 0.75rem; align-items: center; width: 100%; text-align: left; }
  .video img, .thumb { width: 120px; aspect-ratio: 16 / 9; object-fit: cover; border-radius: 6px; background: var(--surface); flex: none; }
  .meta { display: flex; flex-direction: column; gap: 0.2rem; min-width: 0; }
</style>
