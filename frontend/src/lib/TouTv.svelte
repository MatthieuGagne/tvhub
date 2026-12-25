<script lang="ts">
  import { onMount } from 'svelte';
  import { api, describe, type TouTvKind, type TouTvTitle } from './api';
  import { tv } from './tv';
  import FilmCard from './FilmCard.svelte';
  import FilmPanel from './FilmPanel.svelte';
  import { filmOpenFromToutv, type FilmOpen, type FilmOrigin } from './filmOrigin';
  import type { PanelKind } from './filmCard';
  import InfiniteSentinel from './InfiniteSentinel.svelte';
  import PullToRefresh from './PullToRefresh.svelte';
  import { toutvFilmList, toutvSerieList } from './listCache.svelte';

  let {
    tvDown = false,
    onopen,
  }: { tvDown?: boolean; onopen: (open: FilmOpen, origin: FilmOrigin) => void } = $props();

  let kind = $state<TouTvKind>('film');
  const listFor = (k: TouTvKind) => (k === 'film' ? toutvFilmList : toutvSerieList);
  let current = $derived(listFor(kind));
  let query = $state('');
  let error = $state<string | null>(null);
  let busy = $state(false);
  /** The title last sent to the TV; stays until dismissed or the TV goes Home. */
  let playing = $state<TouTvTitle | null>(null);
  let keyError = $state<string | null>(null);
  let panel = $state<{ filmId: number; kind: PanelKind; title: string } | null>(null);

  function normalize(text: string): string {
    return text.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
  }

  let filtered = $derived(
    (current.items ?? []).filter(
      (title) => !query.trim() || normalize(title.title).includes(normalize(query.trim())),
    ),
  );

  async function load(k: TouTvKind) {
    void listFor(k).loadInitial();
  }
  onMount(() => load('film'));

  /** Re-reads the stored catalogue; the Refresh button re-scrapes TOU.TV instead. */
  async function reload() {
    current.reset();
    await current.loadInitial();
  }

  function selectKind(k: TouTvKind) {
    kind = k;
    void load(k);
  }

  function search(event: SubmitEvent) {
    event.preventDefault();
  }

  async function refresh() {
    error = null;
    query = '';
    busy = true;
    try {
      await api.toutvRefresh();
      toutvFilmList.reset();
      toutvSerieList.reset();
      void load(kind);
    } catch (e) {
      error = describe(e);
    } finally {
      busy = false;
    }
  }

  async function launch(title: TouTvTitle) {
    if (tvDown) return;
    error = null;
    keyError = null;
    busy = true;
    try {
      await tv.toutvLaunch(title.kind, title.slug);
      playing = title;
    } catch (e) {
      error = describe(e);
    } finally {
      busy = false;
    }
  }

  async function showPanel(title: TouTvTitle, kind: PanelKind) {
    error = null;
    try {
      const d = await api.film(`tmdb:${title.tmdb_id}`, { title: title.title, year: title.year });
      panel = { filmId: d.film.id, kind, title: title.title };
    } catch (e) {
      error = describe(e);
    }
  }

  /** Roku has no Stop key: Back leaves the player in TOU.TV; Home leaves the app. */
  async function press(key: 'Back' | 'Home') {
    keyError = null;
    try {
      await tv.press(key);
      playing = null;
    } catch (e) {
      keyError = describe(e);
    }
  }
</script>

<PullToRefresh onrefresh={reload}>
{#if error || current.error}<div class="card error">{error ?? current.error}</div>{/if}

<div class="row">
  <button class:primary={kind === 'film'} onclick={() => selectKind('film')}>Films</button>
  <button class:primary={kind === 'serie'} onclick={() => selectKind('serie')}>Séries</button>
</div>

<form class="row" onsubmit={search}>
  <input class="grow" placeholder="Search TOU.TV {kind === 'film' ? 'films' : 'series'}" bind:value={query} />
  <button class="primary" type="submit" disabled={busy}>Search</button>
  <button type="button" onclick={refresh} disabled={busy}>Refresh</button>
</form>

{#if playing}
  <div class="card playing">
    <div class="row">
      <div class="grow">
        <div class="muted">Playing on TV</div>
        <strong>{playing.title}</strong>
      </div>
      <button type="button" aria-label="Dismiss" onclick={() => (playing = null)}>✕</button>
    </div>
    {#if keyError}<p class="error">{keyError}</p>{/if}
    <div class="row">
      <button type="button" disabled={tvDown} onclick={() => press('Back')}>Stop</button>
      <button type="button" disabled={tvDown} onclick={() => press('Home')}>Home</button>
    </div>
  </div>
{/if}

{#if current.items === null}
  {#if !error && !current.error}<p class="muted">Loading…</p>{/if}
{:else if filtered.length === 0}
  <div class="card">
    <p class="muted">No {kind === 'film' ? 'films' : 'series'} found</p>
    {#if query.trim()}<button type="button" onclick={() => (query = '')}>Clear search</button>{/if}
  </div>
{:else}
  {#each filtered as title (title.slug)}
    {#if title.tmdb_id !== null}
      <FilmCard
        title={title.title}
        year={title.year}
        posterUrl={title.poster_url || title.image_url || null}
        meta={title.info.split('|').map((part) => part.trim())}
        tag={title.tier === 'Premium' ? 'Premium' : null}
        menu={[
          { label: 'Add to playlist', action: () => showPanel(title, 'playlist') },
          { label: 'Log / rate', action: () => showPanel(title, 'log') },
        ]}
        onclick={() => onopen(filmOpenFromToutv(title), { kind: 'toutv' })}
      />
    {:else}
      <FilmCard
        title={title.title}
        posterUrl={title.image_url || null}
        wide
        meta={title.info.split('|').map((part) => part.trim())}
        tag={title.tier === 'Premium' ? 'Premium' : null}
        disabled={busy || tvDown}
        onclick={() => launch(title)}
      />
    {/if}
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
