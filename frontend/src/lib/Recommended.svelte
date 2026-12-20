<script lang="ts">
  import { onMount } from 'svelte';
  import { api, describe, type LogBody, type LogResult, type RecommendationItem, type RecommendationSlot, type Recommendations } from './api';
  import LogForm from './LogForm.svelte';
  import FilmCard from './FilmCard.svelte';
  import FilmPanel from './FilmPanel.svelte';
  import type { MenuItem, PanelKind } from './filmCard';
  import { backCloses } from './backCloses.svelte';
  import { filmOpenFromRecommendation, type FilmOpen, type FilmOrigin } from './filmOrigin';
  import { recommendedCache } from './listCache.svelte';

  let { onopen }: { onopen: (open: FilmOpen, origin: FilmOrigin) => void } = $props();

  const SLOT_LABEL: Record<RecommendationSlot, string> = { new: 'New', gem: 'Gem', classic: 'Classic' };
  function scoreLine(i: RecommendationItem): string {
    const parts = [`${Math.round(i.score)}`];
    if (i.taste_score !== null) parts.push(`taste ${Math.round(i.taste_score)}`);
    if (i.director_boost) parts.push('+fav');
    if (i.llm_rank_score !== null) parts.push(`AI ${Math.round(i.llm_rank_score)}`);
    if (i.vote_average !== null) parts.push(`★${i.vote_average.toFixed(1)}`);
    return parts.join(' · ');
  }
  let data = $state<Recommendations | null>(recommendedCache.data);
  let error = $state<string | null>(null);
  let busy = $state(false);
  let logging = $state<RecommendationItem | null>(null);
  let panel = $state<{ itemId: number; kind: PanelKind } | null>(null);
  backCloses(() => logging !== null, () => (logging = null));
  backCloses(() => panel !== null, () => (panel = null));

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
  }

  async function waitUntilDone() {
    for (let i = 0; i < 160; i++) {
      await load();
      if (data?.status !== 'running') return;
      await new Promise((r) => setTimeout(r, 1500));
    }
  }

  onMount(async () => {
    try {
      if (recommendedCache.data === null) await load();
      if (data?.status === 'running') await waitUntilDone();
    } catch (e) {
      error = describe(e);
    }
  });

  async function refresh() {
    error = null;
    busy = true;
    try {
      await api.recommendationsRefresh();
      await waitUntilDone();
    } catch (e) {
      error = describe(e);
    } finally {
      busy = false;
    }
  }

  async function mark(item: RecommendationItem, status: 'not_seen' | 'dismissed') {
    error = null;
    try {
      await api.recommendationFeedback(item.id, { status });
      await load();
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
</script>

{#if error}<div class="card error">{error}</div>{/if}

<div class="card">
  <div class="row">
    <strong>Recommended</strong>
    {#if data?.batch}
      <span class="muted">Generated {new Date(data.batch.created_at).toLocaleString()}</span>
    {/if}
    <span class="grow"></span>
    <button class="primary" onclick={refresh} disabled={busy || data?.status === 'running'}>
      {data?.status === 'running' ? 'Building…' : 'Refresh'}
    </button>
  </div>
  {#if data?.last_error}<p class="error">Last refresh failed: {data.last_error}</p>{/if}
  {#if data?.batch?.note}<p class="muted">{data.batch.note}</p>{/if}
</div>

{#snippet card(item: RecommendationItem, inMaybeLater: boolean)}
  <FilmCard
    variant="detailed"
    title={item.title}
    year={item.year}
    posterUrl={item.poster_url}
    meta={[...(item.slot ? [SLOT_LABEL[item.slot]] : []), scoreLine(item)]}
    availability={item.available ? item.available.split(', ') : []}
    onclick={() => onopen(filmOpenFromRecommendation(item), { kind: 'recommended' })}
    menu={menuFor(item, inMaybeLater)}
  >
    {#if item.reason}<p>{item.reason}</p>{/if}
    {#if logging?.id === item.id}
      <LogForm title={item.title} defaultDate={today()} submit={submitLog} ondone={logged} />
    {/if}
    {#if panel?.itemId === item.id}
      <FilmPanel kind={panel.kind} filmId={item.film_id} title={item.title} ondone={() => (panel = null)} />
    {/if}
    {#snippet actions()}
      <button class="primary" onclick={() => (logging = item)}>Seen: rate it</button>
    {/snippet}
  </FilmCard>
{/snippet}

{#if data === null}
  <p class="muted">Loading…</p>
{:else if data.items.length === 0}
  <div class="card">
    <p class="muted">
      {data.status === 'running'
        ? 'Building recommendations…'
        : 'No recommendations yet. Press Refresh to build a batch.'}
    </p>
  </div>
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

<style>
  p { margin: 0; }
  h2 { font-size: 1.1rem; margin: 0.5rem 0 0; }
</style>
