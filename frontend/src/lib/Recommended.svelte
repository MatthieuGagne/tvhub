<script lang="ts">
  import { onMount } from 'svelte';
  import {
    api,
    describe,
    type LogBody,
    type LogResult,
    type NotInterestedReason,
    type RecommendationItem,
    type Recommendations,
  } from './api';
  import ContinueWatching from './ContinueWatching.svelte';
  import LogForm from './LogForm.svelte';
  import PullToRefresh from './PullToRefresh.svelte';
  import FilmCard from './FilmCard.svelte';
  import FilmPanel from './FilmPanel.svelte';
  import { SLOT_LABEL, scoreLine, type MenuItem, type PanelKind } from './filmCard';
  import { filmOpenFromRecommendation, type FilmOpen, type FilmOrigin } from './filmOrigin';
  import { recommendedCache } from './listCache.svelte';
  import { elapsedLabel } from './elapsed';
  import { waitUntilDone } from './waitUntilDone';

  let { onopen }: { onopen: (open: FilmOpen, origin: FilmOrigin) => void } = $props();

  let data = $state<Recommendations | null>(recommendedCache.data);
  let error = $state<string | null>(null);
  let busy = $state(false);
  let logging = $state<RecommendationItem | null>(null);
  let panel = $state<{ itemId: number; kind: PanelKind } | null>(null);
  let refreshStartedAt = $state<number | null>(null);
  let now = $state(Date.now());
  let moodOpen = $state(false);
  let moodPrompt = $state('');
  let moodOnce = $state(false);
  let moodExpanded = $state(false);
  let gaveUp = $state(false);

  const mood = $derived(data?.mood ?? null);
  const moodBusy = $derived(mood?.status === 'parsing' || mood?.status === 'filling');
  const building = $derived(busy || data?.status === 'running');
  const startedAt = $derived.by(() => {
    if (data?.status === 'running' && data.running_since) {
      const parsed = Date.parse(data.running_since);
      if (Number.isFinite(parsed)) return parsed;
    }
    return building ? refreshStartedAt : null;
  });
  const elapsed = $derived(startedAt === null ? '' : elapsedLabel(startedAt, now));
  const rebuilding = $derived(building && (data?.items.length ?? 0) > 0);

  $effect(() => {
    if (!building) return;
    now = Date.now();
    const timer = setInterval(() => (now = Date.now()), 1000);
    return () => clearInterval(timer);
  });

  const WHY_MS = 6000;
  const REASONS: [NotInterestedReason, string][] = [
    ['known', 'Already know it'],
    ['mood', 'Not in the mood'],
    ['weak', 'Looks weak'],
  ];
  let why = $state<{ item: RecommendationItem; timer: ReturnType<typeof setTimeout> } | null>(null);

  function askWhy(item: RecommendationItem) {
    if (why) clearTimeout(why.timer);
    why = { item, timer: setTimeout(() => (why = null), WHY_MS) };
  }

  async function giveReason(reason: NotInterestedReason) {
    if (!why) return;
    const item = why.item;
    clearTimeout(why.timer);
    why = null;
    error = null;
    try {
      await api.recommendationReason(item.id, reason);
      await load();
    } catch (e) {
      error = describe(e);
    }
  }

  function menuFor(item: RecommendationItem, inMaybeLater: boolean): MenuItem[] {
    const items: MenuItem[] = [{ label: 'Add to playlist', action: () => (panel = { itemId: item.id, kind: 'playlist' }) }];
    if (!inMaybeLater) items.push({ label: 'Maybe later', action: () => mark(item, 'not_seen') });
    items.push({ label: 'Not interested', action: () => mark(item, 'dismissed') });
    return items;
  }

  const today = () => new Date().toLocaleDateString('en-CA');

  async function load() {
    data = await api.recommendations();
    recommendedCache.data = data;
    if (data.status === 'running') {
      if (refreshStartedAt === null) refreshStartedAt = Date.now();
      now = Date.now();
    } else {
      refreshStartedAt = null;
    }
    return data;
  }

  async function waitForBuild() {
    gaveUp = false;
    gaveUp = (await waitUntilDone(load)) === 'gave_up';
  }

  onMount(async () => {
    try {
      if (recommendedCache.data === null) await load();
      if (data?.status === 'running') await waitForBuild();
    } catch (e) {
      error = describe(e);
    }
  });

  async function refresh() {
    if (building) {
      // After giving up, a pull resumes waiting for the running build instead of starting another.
      if (gaveUp) await waitForBuild().catch((e) => (error = describe(e)));
      return;
    }
    error = null;
    busy = true;
    refreshStartedAt = Date.now();
    now = refreshStartedAt;
    try {
      await api.recommendationsRefresh();
      await waitForBuild();
    } catch (e) {
      error = describe(e);
    } finally {
      busy = false;
      if (data?.status !== 'running') refreshStartedAt = null;
    }
  }

  async function mark(item: RecommendationItem, status: 'not_seen' | 'dismissed') {
    error = null;
    try {
      await api.recommendationFeedback(item.id, { status });
      await load();
      if (status === 'dismissed') askWhy(item);
    } catch (e) {
      error = describe(e);
    }
  }

  async function submitLog(body: LogBody): Promise<LogResult> {
    if (!logging) throw new Error('no film selected');
    return api.recommendationFeedback(logging.id, { status: 'seen', ...body });
  }

  async function logged() {
    logging = null;
    try {
      await load();
    } catch (e) {
      error = describe(e);
    }
  }

  async function submitMood() {
    const prompt = moodPrompt.trim();
    if (!prompt || building) return;
    error = null;
    try {
      await api.setMood(prompt, moodOnce);
      moodOpen = false;
      moodPrompt = '';
      moodExpanded = false;
      await waitForBuild();
    } catch (e) {
      error = describe(e);
    }
  }

  async function clearMood() {
    error = null;
    try {
      const r = await api.clearMood();
      moodExpanded = false;
      data = r;
      recommendedCache.data = r;
    } catch (e) {
      error = describe(e);
    }
  }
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
    menu={menuFor(item, inMaybeLater)}
  >
    {#if item.reason}<p>{item.reason}</p>{/if}
    {#if logging?.id === item.id}
      <LogForm title={item.title} defaultDate={today()} submit={submitLog} ondone={logged} onclose={() => (logging = null)} />
    {/if}
    {#if panel?.itemId === item.id}
      <FilmPanel kind={panel.kind} filmId={item.film_id} title={item.title} ondone={() => (panel = null)} onclose={() => (panel = null)} />
    {/if}
    {#snippet actions()}
      <button class="primary" onclick={() => (logging = item)}>Seen: rate it</button>
    {/snippet}
  </FilmCard>
{/snippet}

<!-- A build takes minutes: the pull lets go at once and the card below shows progress. -->
<PullToRefresh onrefresh={() => void refresh()}>
{#if error}<div class="card error">{error}</div>{/if}

<ContinueWatching />

<div class="card mood">
  {#if mood}
    <div class="chip">
      <button class="mood-toggle" aria-expanded={moodExpanded} onclick={() => (moodExpanded = !moodExpanded)}>
        Mood: <strong>{mood.prompt}</strong>
        {#if moodBusy}· finding films…{/if}
        {#if mood.status === 'error'}· {mood.error ?? 'failed'}{/if}
        {#if mood.loosened.length}· {mood.loosened.join(', ')}{/if}
      </button>
      <button class="ghost" aria-label="Clear mood" onclick={clearMood}>✕</button>
    </div>
    {#if moodExpanded && mood.parsed}
      <p class="muted">
        {#if mood.parsed.anchors.length}like {mood.parsed.anchors.join(', ')}{/if}
        {#if mood.parsed.genres.length} · {mood.parsed.genres.join(', ')}{/if}
        {#if mood.parsed.era} · {mood.parsed.era[0] ?? ''}–{mood.parsed.era[1] ?? ''}{/if}
        {#if mood.parsed.vibe} · {mood.parsed.vibe}{/if}
      </p>
    {/if}
  {:else if moodOpen}
    <input placeholder="Mood (e.g. horror like Land of the Dead)" bind:value={moodPrompt} />
    <label><input type="checkbox" bind:checked={moodOnce} /> Just one set</label>
    <button class="primary" disabled={!moodPrompt.trim() || building} onclick={() => void submitMood()}>Go</button>
    <button class="ghost" onclick={() => (moodOpen = false)}>Cancel</button>
  {:else}
    <button class="ghost" onclick={() => (moodOpen = true)}>Set a mood</button>
  {/if}
</div>

<div class="card">
  <div class="row">
    <strong>Recommended</strong>
    {#if data?.batch}
      <span class="muted">Generated {new Date(data.batch.created_at).toLocaleString()}</span>
    {/if}
    {#if data?.queue_size}
      <span class="muted">{data.queue_size} films in your queue</span>
    {/if}
  </div>
  {#if building}
    <p class="muted rebuild" role="status" aria-live="polite">
      <span class="spinner" aria-hidden="true"></span>
      {rebuilding ? 'Showing previous recommendations while rebuilding…' : 'Building recommendations…'}
      {#if elapsed}{' '}{elapsed}{/if}
    </p>
  {/if}
  {#if gaveUp && data?.status === 'running'}
    <p class="muted" role="status">Still finding films. Pull to refresh.</p>
  {/if}
  {#if data?.last_error}<p class="error">Last refresh failed: {data.last_error}</p>{/if}
  {#if data?.batch?.note}<p class="muted">{data.batch.note}</p>{/if}
</div>

{#if why}
  <div class="card why" role="group" aria-label="Why not interested">
    <span class="muted">Why not {why.item.title}?</span>
    <div class="row">
      {#each REASONS as [value, label] (value)}
        <button type="button" onclick={() => giveReason(value)}>{label}</button>
      {/each}
    </div>
  </div>
{/if}

{#if data === null}
  <div class="card loading" role="status">
    <span class="spinner" aria-hidden="true"></span>
    Loading recommendations…
  </div>
{:else if data.items.length === 0}
  {#if data.status !== 'running'}
    <div class="card">
      <p class="muted">No recommendations yet. Pull down to build a batch.</p>
    </div>
  {/if}
{:else}
  {#each [...data.items].sort((a, b) => b.score - a.score) as item (item.id)}
    {@render card(item, false)}
  {/each}
{/if}

{#if data?.maybe_later?.length}
  <h2>Maybe later</h2>
  {#each data.maybe_later as item (item.id)}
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
