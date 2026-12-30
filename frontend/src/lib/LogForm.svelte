<script lang="ts">
  import { untrack } from 'svelte';
  import { describe, type LogBody, type LogResult } from './api';
  import Sheet from './Sheet.svelte';

  let {
    title,
    defaultDate,
    submit,
    ondone,
    onclose,
  }: {
    title: string;
    defaultDate: string;
    /** `key` stays the same while a failed body is resubmitted unchanged (#285). */
    submit: (body: LogBody, key: string) => Promise<LogResult>;
    /** Saved. */
    ondone: () => void;
    /** Closed without saving. */
    onclose: () => void;
  } = $props();

  const RATINGS = [0.5, 1, 1.5, 2, 2.5, 3, 3.5, 4, 4.5, 5];
  let watchedDate = $state(untrack(() => defaultDate));
  let rating = $state<number | null>(null);
  let review = $state('');
  let liked = $state(false);
  let rewatch = $state(false);
  let tags = $state('');
  let error = $state<string | null>(null);
  let busy = $state(false);
  let attempt: { body: string; key: string } | null = null;
  // getRandomValues, not randomUUID: randomUUID needs a secure context, and the app may be served over LAN http.
  const newKey = () => Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, '0')).join('');
  const dirty = $derived(
    watchedDate !== defaultDate || rating !== null || review.trim() !== '' || liked || rewatch || tags.trim() !== '',
  );

  async function onSubmit(event: SubmitEvent) {
    event.preventDefault();
    busy = true;
    error = null;
    try {
      const body: LogBody = {
        watched_date: watchedDate,
        rating,
        review: review.trim() || null,
        liked,
        rewatch,
        tags: tags.split(',').map((t) => t.trim()).filter(Boolean),
      };
      const json = JSON.stringify(body);
      if (attempt?.body !== json) attempt = { body: json, key: newKey() };
      await submit(body, attempt.key);
      ondone();
    } catch (e) {
      error = describe(e);
    } finally {
      busy = false;
    }
  }
</script>

<Sheet title="Log “{title}”" {dirty} {onclose}>
  {#snippet children(close)}
<form class="log-form" onsubmit={onSubmit}>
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
  <div class="row actions">
    <button type="button" onclick={close}>Cancel</button>
    <button class="primary" type="submit" disabled={busy}>{busy ? 'Saving…' : 'Save to diary'}</button>
  </div>
</form>
  {/snippet}
</Sheet>

<style>
  .log-form { display: grid; gap: 0.75rem; min-width: 0; }
  .actions { justify-content: flex-end; }
</style>
