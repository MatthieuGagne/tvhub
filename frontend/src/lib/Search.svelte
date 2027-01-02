<script lang="ts">
  import { api, describe, type SearchHit, type TouTvTitle } from './api';
  import FilmCard from './FilmCard.svelte';
  import FilmPanel from './FilmPanel.svelte';
  import FilmSearchForm from './FilmSearchForm.svelte';
  import RecentSearchList from './RecentSearchList.svelte';
  import TouTvTitleCard from './TouTvTitleCard.svelte';
  import type { PanelKind } from './filmCard';
  import { filmByTmdb } from './films.svelte';
  import { filmOpenFromHit, filmOpenFromToutv, type FilmOpen, type FilmOrigin } from './filmOrigin';
  import { toutvFilmList, toutvSerieList } from './listCache.svelte';
  import { lookup } from './lookupState.svelte';
  import { chipOptions, filterByService, mergeResults, reconcileSelection, type MergedRow } from './mergeSearch';
  import type { SearchView } from './navTabs';
  import { runSearch } from './searchRun';
  import { titleMatches } from './textMatch';
  import { loadToutvCatalog } from './toutvCatalog';

  let {
    onopenfilm,
    onupdate,
    tvDown = false,
    switchSegment,
  }: {
    onopenfilm: (open: FilmOpen, origin: FilmOrigin) => void;
    onupdate: () => void;
    tvDown?: boolean;
    switchSegment: (next: SearchView) => void;
  } = $props();

  const search = lookup.search;
  const busy = $derived(lookup.busy || search.searching);
  let selectedService = $state<string | null>(null);
  let toutvPanel = $state<{ filmId: number; kind: PanelKind; title: string } | null>(null);

  const tmdbHits = $derived(search.results.items ?? []);
  const toutvMatches = $derived(
    search.submittedQuery.trim()
      ? [...(toutvFilmList.items ?? []), ...(toutvSerieList.items ?? [])].filter((t) =>
          titleMatches(t.title, search.submittedQuery),
        )
      : [],
  );

  const rows = $derived(mergeResults(tmdbHits, toutvMatches));
  const options = $derived(chipOptions(rows));
  const visible = $derived(selectedService ? filterByService(rows, selectedService) : rows);

  const isTmdb = (r: MergedRow): r is { kind: 'tmdb'; hit: SearchHit } => r.kind === 'tmdb';
  const isToutv = (r: MergedRow): r is { kind: 'toutv'; title: TouTvTitle } => r.kind === 'toutv';
  const visibleTmdb = $derived(visible.filter(isTmdb));
  const visibleToutv = $derived(visible.filter(isToutv));

  // A selected service that left the current results is cleared, so a filter never shows a silently-empty list.
  $effect(() => {
    selectedService = reconcileSelection(selectedService, options);
  });

  // "All" merges the TOU.TV catalogue, so drain it whenever there is a submitted query to merge against
  // (covers arriving at "All" after a TMDB search). Cached: a repeat visit re-reads nothing.
  $effect(() => {
    if (search.submittedQuery.trim()) void loadToutvCatalog();
  });

  const emptyBox = $derived(!search.query.trim() && search.results.items === null);

  function submit(event: SubmitEvent) {
    event.preventDefault();
    void runSearch('all', onupdate);
  }

  async function rerun(query: string, segment: 'all' | 'lookup') {
    search.query = query;
    if (segment !== 'all') await switchSegment(segment);
    await runSearch(segment, onupdate);
  }

  function openHit(hit: SearchHit) {
    onopenfilm(filmOpenFromHit(hit), { kind: 'results' });
  }

  async function showHitPanel(hit: SearchHit, kind: PanelKind) {
    lookup.error = null;
    try {
      const d = await filmByTmdb(hit);
      lookup.hitPanel = { tmdbId: hit.tmdb_id, filmId: d.film.id, kind };
    } catch (e) {
      lookup.error = describe(e);
    }
  }

  async function showToutvPanel(title: TouTvTitle, kind: PanelKind) {
    lookup.error = null;
    try {
      const d = await filmByTmdb(title);
      toutvPanel = { filmId: d.film.id, kind, title: title.title };
    } catch (e) {
      lookup.error = describe(e);
    }
  }

  /** Retry a failed/empty TOU.TV catalogue read; never touches the global offline state. */
  async function retryToutv() {
    await loadToutvCatalog();
    onupdate();
  }
</script>

{#if lookup.error}<div class="card error">{lookup.error}</div>{/if}

<FilmSearchForm search={search} placeholder="Search films and series" onsubmit={submit} stale={lookup.stale} hideResults>
  {#snippet actions()}
    <button class="primary" type="submit" disabled={busy}>
      {#if search.searching}<span class="spinner" aria-hidden="true"></span>{/if}
      {search.searching ? 'Searching…' : 'Find'}
    </button>
  {/snippet}
  {#snippet hit()}{/snippet}
</FilmSearchForm>

{#if emptyBox}
  <RecentSearchList onpick={rerun} />
{:else}
  {#if toutvFilmList.loading || toutvSerieList.loading}
    <div class="card loading" role="status"><span class="spinner" aria-hidden="true"></span> Loading TOU.TV…</div>
  {/if}

  {#if toutvFilmList.error !== null || toutvSerieList.error !== null}
    <div class="card error">
      <span>TOU.TV unavailable</span>
      <button type="button" onclick={() => void retryToutv()}>Retry</button>
    </div>
  {/if}

  {#if options.length}
    <div class="row chips">
      {#each options as name (name)}
        <button type="button" class:primary={selectedService === name} onclick={() => (selectedService = selectedService === name ? null : name)}>
          {name}
        </button>
      {/each}
    </div>
  {/if}

  <div class="list" class:stale={lookup.stale}>
    {#each visibleTmdb as row (row.hit.tmdb_id)}
      <FilmCard
        title={row.hit.title}
        year={row.hit.year}
        posterUrl={row.hit.poster_url}
        meta={[row.hit.seen && '✓ Seen', row.hit.rating !== null && `★ ${row.hit.rating}`, row.hit.liked && '♥']}
        availability={row.hit.available}
        disabled={busy}
        onclick={() => openHit(row.hit)}
        menu={[
          { label: 'Add to playlist', action: () => showHitPanel(row.hit, 'playlist') },
          { label: 'Log / rate', action: () => showHitPanel(row.hit, 'log') },
        ]}
      >
        {#if lookup.hitPanel?.tmdbId === row.hit.tmdb_id}
          <FilmPanel kind={lookup.hitPanel.kind} filmId={lookup.hitPanel.filmId} title={row.hit.title} ondone={() => (lookup.hitPanel = null)} onclose={() => (lookup.hitPanel = null)} />
        {/if}
      </FilmCard>
    {/each}

    {#if search.results.hasMore}
      <button class="primary" onclick={() => void search.loadMore()} disabled={busy || search.results.loadingMore}>
        More results
      </button>
    {/if}

    {#if visibleToutv.length}
      <h2 class="toutv-heading">On TOU.TV</h2>
    {/if}

    {#each visibleToutv as row (row.title.slug)}
      <TouTvTitleCard
        title={row.title}
        {tvDown}
        onopen={(t) => onopenfilm(filmOpenFromToutv(t), { kind: 'toutv' })}
        onpanel={showToutvPanel}
      />
    {/each}

    {#if visibleTmdb.length === 0 && visibleToutv.length === 0 && !search.searching}
      <p class="muted">No films found</p>
    {/if}
  </div>
{/if}

{#if toutvPanel}
  <FilmPanel kind={toutvPanel.kind} filmId={toutvPanel.filmId} title={toutvPanel.title} ondone={() => (toutvPanel = null)} onclose={() => (toutvPanel = null)} />
{/if}

<style>
  .chips { flex-wrap: wrap; }
  .stale { opacity: 0.5; transition: opacity 0.15s; }
  .toutv-heading { font-size: 1rem; margin: 1rem 0 0.25rem; }
</style>
