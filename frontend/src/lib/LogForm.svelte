<script lang="ts">
  import { onMount } from 'svelte';
  import { api, ApiError, describe, type FilmLogBody, type LogBody, type LogResult, type MyEntry } from './api';
  import Sheet from './Sheet.svelte';

  let {
    title,
    filmId,
    defaultDate,
    submit,
    ondone,
    onclose,
  }: {
    title: string;
    filmId: number;
    defaultDate: string;
    /** `key` stays the same while a failed body is resubmitted unchanged (#285). */
    submit: (body: FilmLogBody, key: string) => Promise<LogResult>;
    /** Saved. */
    ondone: () => void;
    /** Closed without saving. */
    onclose: () => void;
  } = $props();

  const RATINGS = [0.5, 1, 1.5, 2, 2.5, 3, 3.5, 4, 4.5, 5];

  /** The film's latest diary entry, or null for a first log; undefined while it loads. */
  let existing = $state<MyEntry | null | undefined>(undefined);
  let loadError = $state<string | null>(null);
  let choice = $state<'edit' | 'rewatch' | null>(null);

  let watchedDate = $state('');
  let rating = $state<number | null>(null);
  let review = $state('');
  let liked = $state(false);
  let tags = $state('');
  let initial = $state<{ watchedDate: string; rating: number | null; review: string; liked: boolean; tags: string } | null>(null);

  let error = $state<string | null>(null);
  let stale = $state(false);
  let busy = $state(false);
  /** The fields the user changed before a stale save, re-applied after a reload (#307). */
  let draft = $state<Partial<{ watchedDate: string; rating: number | null; review: string; liked: boolean; tags: string }> | null>(null);
  let attempt: { body: string; key: string } | null = null;
  // getRandomValues, not randomUUID: randomUUID needs a secure context, and the app may be served over LAN http.
  const newKey = () => Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, '0')).join('');

  async function load() {
    loadError = null;
    existing = undefined;
    choice = null;
    initial = null;
    stale = false;
    try {
      existing = await api.filmEntry(filmId);
      if (existing === null) {
        watchedDate = defaultDate;
        rating = null;
        review = '';
        liked = false;
        tags = '';
        initial = { watchedDate: defaultDate, rating: null, review: '', liked: false, tags: '' };
      }
    } catch (e) {
      loadError = describe(e) || 'Could not load your diary entry.';
    }
  }
  onMount(() => void load());

  function choose(c: 'edit' | 'rewatch') {
    if (!existing) return;
    choice = c;
    const prefill = {
      watchedDate: c === 'rewatch' ? defaultDate : existing.watched_date,
      rating: existing.rating,
      review: existing.review_text ?? '',
      liked: existing.liked,
      tags: existing.tags ?? '',
    };
    watchedDate = prefill.watchedDate;
    rating = prefill.rating;
    review = prefill.review;
    liked = prefill.liked;
    tags = prefill.tags;
    initial = { ...prefill };
    // Re-apply the user's edits from before a stale save, so they are not lost on reload.
    if (draft) {
      if ('watchedDate' in draft) watchedDate = draft.watchedDate!;
      if ('rating' in draft) rating = draft.rating!;
      if ('review' in draft) review = draft.review!;
      if ('liked' in draft) liked = draft.liked!;
      if ('tags' in draft) tags = draft.tags!;
      draft = null;
    }
  }

  /** The entry's fields as loaded, sent back so the server can detect a change made elsewhere (#307). */
  const base = (): LogBody | undefined =>
    existing
      ? {
          watched_date: existing.watched_date,
          rating: existing.rating,
          review: existing.review_text,
          liked: existing.liked,
          rewatch: false,
          tags: existing.tags ? existing.tags.split(',') : [],
        }
      : undefined;

  const dirty = $derived(
    initial !== null &&
      (watchedDate !== initial.watchedDate ||
        rating !== initial.rating ||
        review.trim() !== initial.review ||
        liked !== initial.liked ||
        tags.trim() !== initial.tags),
  );

  /** The fields that differ from what the form loaded — the user's edits — as a partial draft. */
  function changedFields(): Partial<{ watchedDate: string; rating: number | null; review: string; liked: boolean; tags: string }> {
    if (!initial) return {};
    const d: Partial<{ watchedDate: string; rating: number | null; review: string; liked: boolean; tags: string }> = {};
    if (watchedDate !== initial.watchedDate) d.watchedDate = watchedDate;
    if (rating !== initial.rating) d.rating = rating;
    if (review.trim() !== initial.review) d.review = review;
    if (liked !== initial.liked) d.liked = liked;
    if (tags.trim() !== initial.tags) d.tags = tags;
    return d;
  }

  function reload() {
    stale = false;
    error = null;
    void load();
  }

  async function onSubmit(event: SubmitEvent) {
    event.preventDefault();
    busy = true;
    error = null;
    stale = false;
    try {
      const body: FilmLogBody = {
        watched_date: watchedDate,
        rating,
        review: review.trim() || null,
        liked,
        rewatch: choice === 'rewatch',
        tags: tags.split(',').map((t) => t.trim()).filter(Boolean),
        entry_choice: choice ?? undefined,
        entry_id: existing?.id,
        base: base(),
      };
      const json = JSON.stringify(body);
      if (attempt?.body !== json) attempt = { body: json, key: newKey() };
      await submit(body, attempt.key);
      ondone();
    } catch (e) {
      if (e instanceof ApiError && e.code === 'conflict') {
        // The entry changed while the form was open: keep the user's edits, offer to reload.
        draft = changedFields();
        stale = true;
        error = 'This entry changed since you opened it. Reload to see the latest version.';
      } else {
        error = describe(e);
      }
    } finally {
      busy = false;
    }
  }
</script>

<Sheet title="Log “{title}”" {dirty} {onclose}>
  {#snippet children(close)}
    {#if loadError}
      <div class="card error">
        <p>{loadError}</p>
        <div class="row actions">
          <button type="button" onclick={() => void load()}>Retry</button>
          <button type="button" onclick={close}>Cancel</button>
        </div>
      </div>
    {:else if existing === undefined}
      <div class="card loading" role="status"><span class="spinner" aria-hidden="true"></span> Loading your diary entry…</div>
    {:else if existing && choice === null}
      <div class="choice">
        <p>You already logged “{title}”.</p>
        <button class="primary" type="button" onclick={() => choose('edit')}>Edit my entry</button>
        <button class="primary" type="button" onclick={() => choose('rewatch')}>I watched it again</button>
      </div>
    {:else}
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
        </div>
        {#if error}<p class="error">{error}{#if stale} <button type="button" onclick={reload}>Reload</button>{/if}</p>{/if}
        <div class="row actions">
          <button type="button" onclick={close}>Cancel</button>
          <button class="primary" type="submit" disabled={busy}>{busy ? 'Saving…' : 'Save to diary'}</button>
        </div>
      </form>
    {/if}
  {/snippet}
</Sheet>

<style>
  .log-form { display: grid; gap: 0.75rem; min-width: 0; }
  .actions { justify-content: flex-end; }
  .choice { display: grid; gap: 0.75rem; }
  .choice p { margin: 0; }
  .error button { margin-left: 0.5rem; }
</style>
