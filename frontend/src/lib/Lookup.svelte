<script lang="ts">
  import { api, describe, type Plan, type RentalApp, type SearchHit, type Session } from './api';
  import AddToPlaylist from './AddToPlaylist.svelte';
  import FilmCard from './FilmCard.svelte';
  import FilmInfo from './FilmInfo.svelte';
  import FilmPanel from './FilmPanel.svelte';
  import FilmSearchForm from './FilmSearchForm.svelte';
  import LogForm from './LogForm.svelte';
  import RecentSearchList from './RecentSearchList.svelte';
  import SimilarFilms from './SimilarFilms.svelte';
  import type { PanelKind } from './filmCard';
  import { metaLine, rentalAction, rentalLine } from './filmCard';
  import { filmOpenFromHit, originLabel, type FilmOpen, type FilmOrigin } from './filmOrigin';
  import { filmByTmdb } from './films.svelte';
  import { lookup } from './lookupState.svelte';
  import { reconcileSelection, serviceOptions } from './mergeSearch';
  import type { SearchView } from './navTabs';
  import { nowPlaying } from './nowPlayingStore.svelte';
  import { openOnPhone } from './openOnPhone';
  import { isNative } from './platform';
  import { runSearch } from './searchRun';
  import { tv } from './tv';
  import { RokuControlDisabled, RokuUnreachable } from './roku';

  let {
    onback,
    onopenfilm,
    onupdate,
    ontvproblem,
    switchSegment,
  }: {
    onback: () => void;
    onopenfilm: (open: FilmOpen, origin: FilmOrigin) => void;
    onupdate: () => void;
    ontvproblem: (state: 'unreachable' | 'control_disabled') => void;
    switchSegment: (next: SearchView) => void;
  } = $props();

  const backLabel = $derived(originLabel(lookup.film?.origin));

  const search = lookup.search;
  const busy = $derived(lookup.busy || search.searching);
  let detailPanel = $state<{ filmKey: string; kind: PanelKind } | null>(null);

  // Service filter chips: union of available services, cleared when one leaves the results (shared rule).
  let selectedService = $state<string | null>(null);
  const options = $derived(serviceOptions(search.results.items ?? []));
  const hitVisible = (hit: SearchHit) => !selectedService || hit.available.includes(selectedService);
  $effect(() => {
    selectedService = reconcileSelection(selectedService, options);
  });

  async function detailPanelDone(filmKey: string) {
    detailPanel = null;
    if (lookup.film?.key === filmKey) await lookup.refreshFilm(filmKey);
  }

  async function submit(event: SubmitEvent) {
    event.preventDefault();
    await runSearch('lookup', onupdate);
  }

  async function rerun(query: string, segment: 'all' | 'lookup') {
    search.query = query;
    if (segment !== 'lookup') await switchSegment(segment);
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

  async function onTv(action: () => Promise<unknown>) {
    lookup.error = null;
    lookup.busy = true;
    try {
      await action();
    } catch (e) {
      if (e instanceof RokuUnreachable) {
        ontvproblem('unreachable');
      } else if (e instanceof RokuControlDisabled) {
        ontvproblem('control_disabled');
      }
      lookup.error = describe(e);
    } finally {
      lookup.busy = false;
    }
  }

  const play = (filmId: number, plan: Plan) => onTv(() => tv.play(filmId, plan, (s) => (lookup.current = s)));
  const rentOnYouTube = (videoId: string) => onTv(() => tv.youtubeLaunch(videoId));
  const rentOnTv = (app: RentalApp) => onTv(() => tv.rentalLaunch(app.service_id, app.content_id));
  // Only the phone offers "Open on phone", and only once a poll has answered that the TV can't be used:
  // unreachable (no answer) or standby (screen off, still wakeable). Never while the status is unknown,
  // not_set, control_disabled, nor while the TV is on (connected).
  const openOnPhoneReady = $derived(
    isNative() && (nowPlaying.tvStatus === 'unreachable' || nowPlaying.tvStatus === 'standby'),
  );
  const openPhone = (url: string) => onTv(() => openOnPhone(url));

  async function close(session: Session, status: 'unfinished' | 'not_watched') {
    try {
      await api.close(session.id, status);
      if (lookup.current?.id === session.id) lookup.current = null;
      await nowPlaying.refreshSessions();
    } catch (e) {
      lookup.error = describe(e);
    }
  }

  async function logged() {
    if (lookup.current?.id === lookup.logging?.id) lookup.current = null;
    lookup.logging = null;
    await nowPlaying.refreshSessions();
  }
</script>

{#if lookup.error}<div class="card error">{lookup.error}</div>{/if}

{#if lookup.logging}
  {@const activeLog = lookup.logging}
  <LogForm
    title={activeLog.title}
    filmId={activeLog.film_id}
    defaultDate={new Date(activeLog.started_at).toLocaleDateString('en-CA')}
    submit={(body, key) => api.logFilm(activeLog.film_id, { ...body, session_id: activeLog.id }, key)}
    ondone={logged}
    onclose={() => (lookup.logging = null)}
  />
{/if}

{#if backLabel}
  <button type="button" class="back" onclick={onback}>{backLabel}</button>
{/if}

{#if options.length && !lookup.film}
  <div class="row chips">
    {#each options as name (name)}
      <button type="button" class:primary={selectedService === name} onclick={() => (selectedService = selectedService === name ? null : name)}>
        {name}
      </button>
    {/each}
  </div>
{/if}

<FilmSearchForm search={search} placeholder="Search films by title" onsubmit={submit} stale={lookup.stale} hideResults={lookup.film !== null}>
  {#snippet actions()}
    <button class="primary" type="submit" disabled={busy}>
      {#if search.searching}<span class="spinner" aria-hidden="true"></span>{/if}
      {search.searching ? 'Searching…' : 'Find'}
    </button>
  {/snippet}
  {#snippet hit(hit)}
    {#if hitVisible(hit)}
      <FilmCard
        title={hit.title}
        year={hit.year}
        posterUrl={hit.poster_url}
        meta={[hit.seen && '✓ Seen', hit.rating !== null && `★ ${hit.rating}`, hit.liked && '♥']}
        availability={hit.available}
        disabled={busy}
        onclick={() => openHit(hit)}
        menu={[
          { label: 'Add to playlist', action: () => showHitPanel(hit, 'playlist') },
          { label: 'Log / rate', action: () => showHitPanel(hit, 'log') },
        ]}
      >
        {#if lookup.hitPanel?.tmdbId === hit.tmdb_id}
          <FilmPanel kind={lookup.hitPanel.kind} filmId={lookup.hitPanel.filmId} title={hit.title} ondone={() => (lookup.hitPanel = null)} onclose={() => (lookup.hitPanel = null)} />
        {/if}
      </FilmCard>
    {/if}
  {/snippet}
  {#snippet more()}
    {#if search.results.hasMore}
      <button class="primary" onclick={() => void search.loadMore()} disabled={busy || search.results.loadingMore}>
        More results
      </button>
    {/if}
  {/snippet}
  {#snippet loading()}
    <div class="card loading" role="status">
      <span class="spinner" aria-hidden="true"></span>
      Searching films…
    </div>
  {/snippet}
</FilmSearchForm>

{#if !search.query.trim() && search.results.items === null && !lookup.film}
  <RecentSearchList onpick={rerun} />
{/if}

{#if lookup.film}
  {@const film = lookup.film}
  {@const shown = film.detail?.film ?? film.preview}
  {@const meta = metaLine([shown.year, shown.director, shown.runtime ? `${shown.runtime} min` : null])}
  <div class="card" class:stale={lookup.stale}>
    <div class="film">
      {#if shown.poster_url}<img src={shown.poster_url} alt="" />{:else}<div class="poster-placeholder" aria-hidden="true"></div>{/if}
      <div>
        <strong>{shown.title}</strong>
        <div class="muted">{meta}</div>
      </div>
    </div>
    {#if film.detail}
      {@const detail = film.detail}
      {#key detail.film.id}<FilmInfo {detail} />{/key}
      <button type="button" onclick={() => (detailPanel = { filmKey: film.key, kind: 'log' })}>Log / rate</button>
      {#if detailPanel?.filmKey === film.key}
        <FilmPanel
          kind={detailPanel.kind}
          filmId={detail.film.id}
          title={shown.title}
          ondone={() => detailPanelDone(film.key)}
          onclose={() => (detailPanel = null)}
        />
      {/if}
      {#if detail.where_to_watch.length}
        <div>
          <span class="muted">Where to watch</span>
          <ul class="where">
            {#each detail.where_to_watch as option (option.service_name)}
              <li class:mine={option.subscribed}>{option.vf ? `${option.service_name} VF` : option.service_name}</li>
            {/each}
          </ul>
        </div>
      {/if}
      {#if detail.plans.length === 0}
        <p class="muted">Not streaming on your services.</p>
        <!-- `?.`: screens saved before rentals existed are restored from localStorage without them. -->
        <!-- YouTube beats every store; else the backend's first-ranked rental, when its store's app is on the TV. -->
        {@const rentals = detail.rentals ?? []}
        {@const first = rentals[0]}
        {@const store = !detail.youtube_rental && first?.tv ? { ...first, tv: first.tv } : null}
        {#if detail.youtube_rental}
          <button type="button" class="primary" disabled={lookup.busy || nowPlaying.tvDown} onclick={() => rentOnYouTube(detail.youtube_rental!)}>
            Rent on YouTube
          </button>
        {:else if store}
          <button type="button" class="primary" disabled={lookup.busy || nowPlaying.tvDown} onclick={() => rentOnTv(store.tv)}>
            {rentalAction(store)}
          </button>
        {/if}
        {@const others = store ? rentals.slice(1) : rentals}
        {#if others.length}
          <details>
            <summary class="muted">Other stores</summary>
            <ul class="rentals">
              {#each others as rental (`${rental.service_id}:${rental.kind}`)}
                <li>{rentalLine(rental)}</li>
              {/each}
            </ul>
          </details>
        {/if}
      {:else}
        {#each detail.plans as plan, i}
          {#if openOnPhoneReady && plan.target_url}
            <button type="button" class:primary={i === 0} disabled={lookup.busy} onclick={() => openPhone(plan.target_url!)}>
              Open on phone
            </button>
          {:else}
            <button type="button" class:primary={i === 0} disabled={lookup.busy || nowPlaying.tvDown} onclick={() => play(detail.film.id, plan)}>
              {plan.kind === 'deep_link' ? 'Play' : 'Open'} on {plan.service_name}
            </button>
          {/if}
        {/each}
      {/if}
      {#key detail.film.id}<AddToPlaylist filmId={detail.film.id} />{/key}
      {#key detail.film.id}
        <SimilarFilms
          filmId={detail.film.id}
          onopen={(open) => onopenfilm(open, { kind: 'similar', name: detail.film.title })}
        />
      {/key}
    {:else if film.loading}
      <div class="loading"><span class="spinner" aria-hidden="true"></span> Loading details…</div>
    {/if}
  </div>
{/if}

{#if lookup.current}
  {@const current = lookup.current}
  <div class="card">
    {#if current.launch_check === 'pending'}
      <span>Starting {current.title}… checking the TV.</span>
    {:else if current.launch_check === 'ok'}
      <span>Playing {current.title} ✓</span>
    {:else}
      <span class="error">Didn't start? Try another option above, or start it with the remote.</span>
    {/if}
    <div class="row">
      <button onclick={() => (lookup.logging = current)}>Finished: log it</button>
      <button onclick={() => close(current, 'unfinished')}>Didn't finish</button>
    </div>
  </div>
{/if}

<style>
  .back { justify-self: start; }
  .stale { opacity: 0.5; transition: opacity 0.15s; }
  .chips { flex-wrap: wrap; }
</style>
