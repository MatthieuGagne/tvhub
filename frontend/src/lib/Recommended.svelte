<script lang="ts">
  import { onDestroy } from 'svelte';
  import type { RecommendationItem } from './api';
  import ContinueWatching from './ContinueWatching.svelte';
  import LogForm from './LogForm.svelte';
  import PullToRefresh from './PullToRefresh.svelte';
  import FilmCard from './FilmCard.svelte';
  import FilmPanel from './FilmPanel.svelte';
  import { SLOT_LABEL, scoreLine } from './filmCard';
  import { filmOpenFromRecommendation, type FilmOpen, type FilmOrigin } from './filmOrigin';
  import { canHover } from './platform';
  import { REASONS, recommended } from './recommendedState.svelte';

  const hover = canHover();

  let { onopen }: { onopen: (open: FilmOpen, origin: FilmOrigin) => void } = $props();

  const today = () => new Date().toLocaleDateString('en-CA');

  // Start synchronously during init so the first render already has the reset fields (and no stale
  // list flashes when the cache was cleared while the screen was closed); the cleanup runs on destroy.
  onDestroy(recommended.start());
</script>

{#snippet card(item: RecommendationItem, inMaybeLater: boolean)}
  <FilmCard
    variant="detailed"
    title={item.title}
    year={item.year}
    posterUrl={item.poster_url}
    tag={item.slot ? SLOT_LABEL[item.slot] : null}
    meta={[scoreLine(item)]}
    availability={item.available ? item.available.split(', ') : []}
    onclick={() => onopen(filmOpenFromRecommendation(item), { kind: 'recommended' })}
    menu={recommended.menuFor(item, inMaybeLater)}
  >
    {#if item.reason}<p>{item.reason}</p>{/if}
    {#if recommended.logging?.id === item.id}
      <LogForm title={item.title} filmId={item.film_id} defaultDate={today()} submit={recommended.submitLog} ondone={recommended.logged} onclose={() => (recommended.logging = null)} />
    {/if}
    {#if recommended.panel?.itemId === item.id}
      <FilmPanel kind={recommended.panel.kind} filmId={item.film_id} title={item.title} ondone={() => (recommended.panel = null)} onclose={() => (recommended.panel = null)} />
    {/if}
    {#snippet actions()}
      <button class="primary" onclick={() => (recommended.logging = item)}>Seen: rate it</button>
    {/snippet}
  </FilmCard>
{/snippet}

<!-- A build takes minutes: the pull lets go at once and the card below shows progress. -->
<PullToRefresh onrefresh={() => void recommended.refresh()} refreshLabel="Build a batch">
{#if recommended.error}<div class="card error">{recommended.error}</div>{/if}

<ContinueWatching />

<div class="card mood">
  {#if recommended.mood}
    <div class="chip">
      <button class="mood-toggle" aria-expanded={recommended.moodExpanded} onclick={() => (recommended.moodExpanded = !recommended.moodExpanded)}>
        Mood: <strong>{recommended.mood.prompt}</strong>
        {#if recommended.moodBusy}· finding films…{/if}
        {#if recommended.mood.status === 'error'}· {recommended.mood.error ?? 'failed'}{/if}
        {#if recommended.mood.loosened.length}· {recommended.mood.loosened.join(', ')}{/if}
      </button>
      <button class="ghost" aria-label="Clear mood" onclick={recommended.clearMood}>✕</button>
    </div>
    {#if recommended.moodExpanded && recommended.mood.parsed}
      <p class="muted">
        {#if recommended.mood.parsed.anchors.length}like {recommended.mood.parsed.anchors.join(', ')}{/if}
        {#if recommended.mood.parsed.genres.length} · {recommended.mood.parsed.genres.join(', ')}{/if}
        {#if recommended.mood.parsed.era} · {recommended.mood.parsed.era[0] ?? ''}–{recommended.mood.parsed.era[1] ?? ''}{/if}
        {#if recommended.mood.parsed.vibe} · {recommended.mood.parsed.vibe}{/if}
      </p>
    {/if}
  {:else if recommended.moodOpen}
    <input placeholder="Mood (e.g. horror like Land of the Dead)" bind:value={recommended.moodPrompt} />
    <label><input type="checkbox" bind:checked={recommended.moodOnce} /> Just one set</label>
    <button class="primary" disabled={!recommended.moodPrompt.trim() || recommended.building} onclick={() => void recommended.submitMood()}>Go</button>
    <button class="ghost" onclick={() => (recommended.moodOpen = false)}>Cancel</button>
  {:else}
    <button class="ghost" onclick={() => (recommended.moodOpen = true)}>Set a mood</button>
  {/if}
</div>

<div class="card">
  <div class="row">
    <strong>Recommended</strong>
    {#if recommended.data?.batch}
      <span class="muted">Generated {new Date(recommended.data.batch.created_at).toLocaleString()}</span>
    {/if}
    {#if recommended.data?.queue_size}
      <span class="muted">{recommended.data.queue_size} films in your queue</span>
    {/if}
  </div>
  {#if recommended.building}
    <p class="muted rebuild" role="status" aria-live="polite">
      <span class="spinner" aria-hidden="true"></span>
      {recommended.rebuilding ? 'Showing previous recommendations while rebuilding…' : 'Building recommendations…'}
      {#if recommended.elapsed}{' '}{recommended.elapsed}{/if}
    </p>
  {/if}
  {#if recommended.gaveUp && recommended.data?.status === 'running'}
    <p class="muted" role="status">Still finding films.{hover ? '' : ' Pull to refresh.'}</p>
  {/if}
  {#if recommended.data?.last_error && recommended.data.items.length > 0}
    <p class="error">Last refresh failed: {recommended.data.last_error}</p>
  {/if}
  {#if recommended.data?.batch?.note}<p class="muted">{recommended.data.batch.note}</p>{/if}
</div>

{#if recommended.why}
  <div class="card why" role="group" aria-label="Why not interested">
    <span class="muted">Why not {recommended.why.item.title}?</span>
    <div class="row">
      {#each REASONS as [value, label] (value)}
        <button type="button" onclick={() => recommended.giveReason(value)}>{label}</button>
      {/each}
    </div>
  </div>
{/if}

{#if recommended.data === null}
  <div class="card loading" role="status">
    <span class="spinner" aria-hidden="true"></span>
    Loading recommendations…
  </div>
{:else if recommended.data.items.length === 0}
  {#if recommended.data.status !== 'running'}
    <div class="card">
      {#if recommended.data.last_error}
        <p class="error">Recommendations are unavailable: {recommended.data.last_error}</p>
      {:else}
        <p class="muted">No recommendations yet.{hover ? '' : ' Pull down to build a batch.'}</p>
      {/if}
    </div>
  {/if}
{:else}
  {#each [...recommended.data.items].sort((a, b) => b.score - a.score) as item (item.id)}
    {@render card(item, false)}
  {/each}
{/if}

{#if recommended.data?.maybe_later?.length}
  <h2>Maybe later</h2>
  {#each recommended.data.maybe_later as item (item.id)}
    {@render card(item, true)}
  {/each}
{/if}
</PullToRefresh>

<style>
  p { margin: 0; }
  h2 { font-size: 1.1rem; margin: 0.5rem 0 0; }
  .why .row { flex-wrap: wrap; gap: 0.5rem; }
  .rebuild { margin: 0; display: flex; align-items: center; gap: 0.5rem; flex-wrap: wrap; }
  .mood .chip { display: flex; align-items: center; justify-content: space-between; gap: 0.5rem; }
  .mood-toggle { flex: 1; text-align: left; }
</style>
