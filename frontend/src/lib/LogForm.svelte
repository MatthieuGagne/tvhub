<script lang="ts">
  import { untrack } from 'svelte';
  import { describe, type LogBody, type LogResult } from './api';

  let {
    title,
    defaultDate,
    submit,
    ondone,
  }: {
    title: string;
    defaultDate: string;
    submit: (body: LogBody) => Promise<LogResult>;
    ondone: () => void;
  } = $props();

  const RATINGS = [0.5, 1, 1.5, 2, 2.5, 3, 3.5, 4, 4.5, 5];
  let watchedDate = $state(untrack(() => defaultDate));
  let rating = $state<number | null>(null);
  let review = $state('');
  let liked = $state(false);
  let rewatch = $state(false);
  let tags = $state('');
  let result = $state<LogResult | null>(null);
  let error = $state<string | null>(null);
  let busy = $state(false);

  async function onSubmit(event: SubmitEvent) {
    event.preventDefault();
    busy = true;
    error = null;
    try {
      result = await submit({
        watched_date: watchedDate,
        rating,
        review: review.trim() || null,
        liked,
        rewatch,
        tags: tags.split(',').map((t) => t.trim()).filter(Boolean),
      });
      if (result.lb_sync_state === 'synced') ondone();
    } catch (e) {
      error = describe(e);
    } finally {
      busy = false;
    }
  }
</script>

<form class="card" onsubmit={onSubmit}>
  <strong>Log “{title}”</strong>
  <div class="row">
    <label>Watched <input type="date" bind:value={watchedDate} required /></label>
    <label>
      Rating
      <select bind:value={rating}>
        <option value={null}>No rating</option>
        {#each RATINGS as r}<option value={r}>{r} ★</option>{/each}
      </select>
    </label>
  </div>
  <textarea placeholder="Review (optional)" bind:value={review}></textarea>
  <input placeholder="Tags, comma-separated" bind:value={tags} />
  <div class="row">
    <label><input type="checkbox" bind:checked={liked} /> Like</label>
    <label><input type="checkbox" bind:checked={rewatch} /> Rewatch</label>
  </div>
  {#if error}<p class="error">{error}</p>{/if}
  {#if result?.lb_sync_state === 'pending'}
    <p class="error">Saved locally, but posting to Letterboxd failed: {result.error}. It will be retried when the server restarts.</p>
    <button type="button" onclick={ondone}>OK</button>
  {:else}
    <button class="primary" type="submit" disabled={busy}>{busy ? 'Posting…' : 'Post to Letterboxd'}</button>
  {/if}
</form>
