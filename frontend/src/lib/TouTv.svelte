<script lang="ts">
  import { onMount } from 'svelte';
  import { api, describe, type TouTvKind, type TouTvTitle } from './api';
  import FilmPanel from './FilmPanel.svelte';
  import { filmOpenFromToutv, type FilmOpen, type FilmOrigin } from './filmOrigin';
  import type { PanelKind } from './filmCard';
  import { filmByTmdb } from './films.svelte';
  import InfiniteSentinel from './InfiniteSentinel.svelte';
  import PullToRefresh from './PullToRefresh.svelte';
  import { toutvFilmList, toutvSerieList } from './listCache.svelte';
  import { lookup } from './lookupState.svelte';
  import { titleMatches } from './textMatch';
  import { toutvPlay } from './toutvPlay.svelte';
  import TouTvTitleCard from './TouTvTitleCard.svelte';

  let {
    tvDown = false,
    onopen,
  }: { tvDown?: boolean; onopen: (open: FilmOpen, origin: FilmOrigin) => void } = $props();

  let kind = $state<TouTvKind>('film');
  const listFor = (k: TouTvKind) => (k === 'film' ? toutvFilmList : toutvSerieList);
  let current = $derived(listFor(kind));
  let error = $state<string | null>(null);
  let busy = $state(false);
  let panel = $state<{ filmId: number; kind: PanelKind; title: string } | null>(null);

  const search = lookup.search;

  let filtered = $derived(
    (current.items ?? []).filter((title) => titleMatches(title.title, search.query)),
  );

  const load = (k: TouTvKind) => listFor(k).loadInitial();
  onMount(() => void load('film'));

  function selectKind(k: TouTvKind) {
    kind = k;
    void load(k);
  }

  function submit(event: SubmitEvent) {
    event.preventDefault();
  }

  /** Pull-to-refresh: re-scrapes TOU.TV, then reloads the tab on screen. */
  async function refresh() {
    error = null;
    search.clearQuery();
    busy = true;
    try {
      await api.toutvRefresh();
      toutvFilmList.reset();
      toutvSerieList.reset();
      await load(kind);
    } catch (e) {
      // A timed-out scrape is server_unreachable, which describe() leaves empty because the global
      // offline banner normally owns it; TOU.TV refresh is markOffline:false, so own the message here.
      error = describe(e) || 'Could not reach TOU.TV.';
    } finally {
      busy = false;
    }
  }

  async function showPanel(title: TouTvTitle, kind: PanelKind) {
    error = null;
    try {
      const d = await filmByTmdb(title);
      panel = { filmId: d.film.id, kind, title: title.title };
    } catch (e) {
      error = describe(e);
    }
  }
</script>

<PullToRefresh onrefresh={refresh}>
{#if error || toutvPlay.error || current.error !== null}
  <div class="card error">{error ?? toutvPlay.error ?? (current.error || 'Could not reach TOU.TV.')}</div>
{/if}

<div class="row">
  <button class:primary={kind === 'film'} onclick={() => selectKind('film')}>Films</button>
  <button class:primary={kind === 'serie'} onclick={() => selectKind('serie')}>Séries</button>
</div>

<form class="row" onsubmit={submit}>
  <input class="grow" placeholder="Search TOU.TV {kind === 'film' ? 'films' : 'series'}" bind:value={search.query} />
  <button class="primary" type="submit" disabled={busy}>Search</button>
</form>

{#if toutvPlay.playing}
  <div class="card playing">
    <div class="row">
      <div class="grow">
        <div class="muted">Playing on TV</div>
        <strong>{toutvPlay.playing.title}</strong>
      </div>
      <button type="button" aria-label="Dismiss" onclick={() => toutvPlay.dismiss()}>✕</button>
    </div>
    {#if toutvPlay.keyError}<p class="error">{toutvPlay.keyError}</p>{/if}
    <div class="row">
      <button type="button" disabled={tvDown} onclick={() => toutvPlay.press('Back')}>Stop</button>
      <button type="button" disabled={tvDown} onclick={() => toutvPlay.press('Home')}>Home</button>
    </div>
  </div>
{/if}

{#if current.items === null}
  {#if !error && current.error === null}<p class="muted">Loading…</p>{/if}
{:else if filtered.length === 0}
  <div class="card">
    <p class="muted">No {kind === 'film' ? 'films' : 'series'} found</p>
    {#if search.query.trim()}<button type="button" onclick={() => search.clearQuery()}>Clear search</button>{/if}
  </div>
{:else}
  {#each filtered as title (title.slug)}
    <TouTvTitleCard
      {title}
      {tvDown}
      onopen={(t) => onopen(filmOpenFromToutv(t), { kind: 'toutv' })}
      onpanel={showPanel}
    />
  {/each}
{/if}

{#if current.hasMore}
  <InfiniteSentinel onNearEnd={() => current.loadMore()} loading={current.loadingMore} />
{/if}
</PullToRefresh>

{#if panel}
  <FilmPanel kind={panel.kind} filmId={panel.filmId} title={panel.title}
    ondone={() => (panel = null)} onclose={() => (panel = null)} />
{/if}

<style>
  .playing { border-color: var(--accent); }
</style>
