<script lang="ts">
  import { onMount } from 'svelte';
  import { api, describe, type PlaylistSort, type PlaylistSummary, type PlaylistView } from './api';
  import FilmCard from './FilmCard.svelte';
  import FilmPanel from './FilmPanel.svelte';
  import Sheet from './Sheet.svelte';
  import type { PanelKind } from './filmCard';
  import { filmOpenFromFilm, type FilmOpen, type FilmOrigin } from './filmOrigin';
  import InfiniteSentinel from './InfiniteSentinel.svelte';
  import PullToRefresh from './PullToRefresh.svelte';
  import { playlistEntriesList, playlistPages, playlistsCache } from './listCache.svelte';
  import { dropIndex, shiftFor, targetPosition } from './reorder';
  import { nowPlaying } from './nowPlayingStore.svelte';
  import { tv } from './tv';

  // `playlist` is the open playlist, owned by the app's back stack: Back closes it.
  let {
    playlist,
    onopen,
    onplaylist,
    onclose,
    onfind,
    onrecommended,
  }: {
    playlist: number | null;
    onopen: (open: FilmOpen, origin: FilmOrigin) => void;
    onplaylist: (id: number) => void;
    onclose: () => void;
    onfind: () => void;
    onrecommended: () => void;
  } = $props();

  let playlists = $state<PlaylistSummary[] | null>(playlistsCache.items);
  let error = $state<string | null>(null);
  let panel = $state<{ filmId: number; kind: PanelKind } | null>(null);
  let busy = $state(false);
  let createOpen = $state(false);
  let newName = $state('');
  let renameOpen = $state(false);
  let renameValue = $state('');
  let deleteOpen = $state(false);
  let actionsOpen = $state(false);
  let searchTimer: ReturnType<typeof setTimeout> | undefined;

  const summary = $derived(
    playlist === null ? null : (playlistsCache.items ?? []).find((p) => p.id === playlist) ?? null,
  );
  const pages = $derived(playlist === null ? null : playlistPages(playlist));
  const entries = $derived(pages?.list ?? null);
  const view = $derived(pages?.view ?? null);
  const query = $derived(view?.query.trim() ?? '');
  // Dragging only makes sense on the playlist's own order, unfiltered.
  const canMove = $derived(view?.sort === 'position' && !query);

  // Typing waits for a pause before refetching; a new sort refetches at once.
  function applyView(patch: Partial<PlaylistView>, delay = 0) {
    if (!pages) return;
    const { list, view } = pages;
    Object.assign(view, patch);
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => void list.refresh(), delay);
  }

  async function load() {
    try {
      const items = await api.playlists();
      playlists = items;
      playlistsCache.items = items;
    } catch (e) {
      error = describe(e);
    }
  }
  onMount(() => {
    if (playlistsCache.items === null) void load();
  });

  async function reload() {
    error = null;
    await Promise.all([load(), entries?.refresh()]);
  }

  $effect(() => {
    const id = playlist;
    panel = null;
    if (id === null) return;
    error = null;
    void playlistEntriesList(id).loadInitial();
    return () => clearTimeout(searchTimer);
  });

  async function remove(filmId: number) {
    if (playlist === null) return;
    error = null;
    const id = playlist;
    try {
      await api.removeFromPlaylist(id, filmId);
      const [items] = await Promise.all([api.playlists(), playlistEntriesList(id).refresh()]);
      playlistsCache.items = items;
      playlists = items;
    } catch (e) {
      error = describe(e);
    }
  }

  async function create(event: SubmitEvent) {
    event.preventDefault();
    const name = newName.trim();
    if (!name || busy) return;
    busy = true;
    error = null;
    try {
      await api.createPlaylist({ name });
      await load();
      newName = '';
      createOpen = false;
    } catch (e) {
      error = describe(e);
    } finally {
      busy = false;
    }
  }

  function openRename() {
    if (!summary) return;
    renameValue = summary.name;
    renameOpen = true;
  }

  async function rename(event: SubmitEvent) {
    event.preventDefault();
    if (playlist === null) return;
    const name = renameValue.trim();
    if (!name || busy) return;
    busy = true;
    error = null;
    try {
      await api.updatePlaylist(playlist, { name });
      await load();
      renameOpen = false;
    } catch (e) {
      error = describe(e);
    } finally {
      busy = false;
    }
  }

  async function confirmDelete() {
    if (playlist === null) return;
    busy = true;
    error = null;
    try {
      await api.deletePlaylist(playlist);
      playlistEntriesList(playlist).reset();
      deleteOpen = false;
      await load();
      onclose();
    } catch (e) {
      error = describe(e);
    } finally {
      busy = false;
    }
  }

  /** Edge band (px) where a held drag scrolls the page. */
  const AUTO_SCROLL_EDGE = 64;
  const AUTO_SCROLL_STEP = 12;

  let listEl: HTMLElement | undefined = $state();
  // `dy` is the dragged card's offset; `saving` keeps the dropped order on screen until the reload lands.
  let drag = $state<{
    from: number; to: number; dy: number; h: number; centres: number[];
    startY: number; scroll0: number; clientY: number; saving: boolean;
  } | null>(null);
  let scrollFrame = 0;

  function offsetFor(i: number): number {
    if (!drag) return 0;
    return i === drag.from ? drag.dy : shiftFor(i, drag.from, drag.to, drag.h);
  }

  function track() {
    if (!drag || drag.saving) return;
    drag.dy = drag.clientY - drag.startY + window.scrollY - drag.scroll0;
    drag.to = dropIndex(drag.centres, drag.from, drag.centres[drag.from] + drag.dy);
  }

  function autoScroll() {
    if (!drag || drag.saving) return;
    const y = drag.clientY;
    const step = y < AUTO_SCROLL_EDGE ? -AUTO_SCROLL_STEP : y > window.innerHeight - AUTO_SCROLL_EDGE ? AUTO_SCROLL_STEP : 0;
    if (step) {
      window.scrollBy(0, step);
      track();
    }
    scrollFrame = requestAnimationFrame(autoScroll);
  }

  function dragStart(e: PointerEvent, from: number) {
    if (!listEl || drag || e.button !== 0) return;
    const cards = [...listEl.querySelectorAll<HTMLElement>(':scope > .reorder-item')];
    const rects = cards.map((c) => c.getBoundingClientRect());
    const centres = rects.map((r) => r.top + window.scrollY + r.height / 2);
    // One slot = distance between neighbouring cards, so margins are included.
    const h = rects.length > 1 ? (centres.at(-1)! - centres[0]) / (rects.length - 1) : rects[0].height;
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    e.preventDefault();
    drag = { from, to: from, dy: 0, h, centres, startY: e.clientY, scroll0: window.scrollY, clientY: e.clientY, saving: false };
    scrollFrame = requestAnimationFrame(autoScroll);
  }

  function dragMove(e: PointerEvent) {
    if (!drag || drag.saving) return;
    drag.clientY = e.clientY;
    track();
  }

  async function dragEnd() {
    cancelAnimationFrame(scrollFrame);
    if (!drag || drag.saving) return;
    const items = entries?.items;
    const target = playlist === null || !items ? null : targetPosition(items, drag.from, drag.to);
    if (target === null || playlist === null || !items) {
      drag = null;
      return;
    }
    const id = playlist;
    drag.saving = true;
    drag.dy = (drag.to - drag.from) * drag.h;
    error = null;
    try {
      await api.moveFilm(id, items[drag.from].id, target);
    } catch (e) {
      error = describe(e);
    }
    try {
      await playlistEntriesList(id).refresh();
    } finally {
      drag = null;
    }
  }

  async function playFilm(filmId: number) {
    error = null;
    try {
      const d = await api.filmById(filmId);
      if (d.plans.length === 0) {
        error = 'Not streaming on your services.';
        return;
      }
      await tv.play(filmId, d.plans[0], () => {});
      await nowPlaying.refreshSessions();
    } catch (e) {
      error = describe(e);
    }
  }
</script>

{#if error}<div class="card error">{error}</div>{/if}

{#if createOpen}
  <Sheet title="New playlist" onclose={() => (createOpen = false)}>
    {#snippet children(close)}
      <form class="row" onsubmit={create}>
        <input class="grow" placeholder="Playlist name" bind:value={newName} enterkeyhint="done" />
        <button class="primary" type="submit" disabled={busy || !newName.trim()}>Create</button>
      </form>
      <button type="button" onclick={close}>Cancel</button>
    {/snippet}
  </Sheet>
{/if}

{#if renameOpen}
  <Sheet title="Rename playlist" onclose={() => (renameOpen = false)}>
    {#snippet children(close)}
      <form class="row" onsubmit={rename}>
        <input class="grow" placeholder="Playlist name" bind:value={renameValue} enterkeyhint="done" />
        <button class="primary" type="submit" disabled={busy || !renameValue.trim()}>Save</button>
      </form>
      <button type="button" onclick={close}>Cancel</button>
    {/snippet}
  </Sheet>
{/if}

{#if actionsOpen}
  <Sheet title={summary?.name ?? 'Playlist'} onclose={() => (actionsOpen = false)}>
    {#snippet children(close)}
      <div class="film-card-menu">
        <button type="button" onclick={() => { close(); openRename(); }}>Rename</button>
        <button type="button" onclick={() => { close(); deleteOpen = true; }}>Delete</button>
        <button type="button" class="cancel" onclick={close}>Cancel</button>
      </div>
    {/snippet}
  </Sheet>
{/if}

{#if deleteOpen}
  <Sheet title="Delete playlist?" onclose={() => (deleteOpen = false)}>
    {#snippet children(close)}
      <p class="muted">This removes the playlist and its films from tvhub. Letterboxd is not touched.</p>
      <div class="row">
        <button class="primary" type="button" disabled={busy} onclick={confirmDelete}>Delete</button>
        <button type="button" onclick={close}>Cancel</button>
      </div>
    {/snippet}
  </Sheet>
{/if}

<PullToRefresh onrefresh={reload}>
{#if playlist !== null}
  {#if summary && entries && view}
    {@const playlistName = summary.name}
    <div class="phead">
      <div class="row nowrap">
        <button type="button" class="icon" aria-label="Back to playlists" onclick={onclose}>←</button>
        <h2 class="grow">{playlistName}</h2>
        <span class="muted count">{entries.total ?? summary.film_count}</span>
        <button type="button" class="icon" aria-label="Playlist actions" aria-haspopup="dialog" onclick={() => (actionsOpen = true)}>⋯</button>
      </div>
      <div class="row nowrap">
        <input class="grow" type="search" placeholder="Search this playlist" aria-label="Search this playlist"
          value={view.query} oninput={(e) => applyView({ query: e.currentTarget.value }, 250)} enterkeyhint="search" />
        <select aria-label="Sort" value={view.sort}
          onchange={(e) => applyView({ sort: e.currentTarget.value as PlaylistSort })}>
          <option value="position">Playlist order</option>
          <option value="added">Recently added</option>
          <option value="title">Title</option>
          <option value="year">Newest</option>
        </select>
      </div>
    </div>
    <div class="card">
      {#if summary.description}<p class="muted">{summary.description}</p>{/if}
      {#if entries.error}<p class="error">{entries.error}</p>{/if}
      {#if entries.items?.length === 0 && query}
        <p class="muted">No films match “{query}”.</p>
      {:else if entries.items?.length === 0}
        <p class="muted">No films in this playlist.</p>
        <div class="row">
          <button onclick={onfind}>Find films</button>
          <button onclick={onrecommended}>Browse Recommended</button>
        </div>
      {:else if entries.items}
        <div class="reorder-list" bind:this={listEl}>
        {#each entries.items as entry, i (entry.id)}
          <div class="reorder-item" class:dragging={drag?.from === i}
            class:animate={drag !== null && (drag.from !== i || drag.saving)}
            style:transform={drag ? `translateY(${offsetFor(i)}px)` : null}>
          <FilmCard
            title={entry.title}
            year={entry.year}
            posterUrl={entry.poster_url}
            onclick={() => onopen(filmOpenFromFilm(entry), { kind: 'playlist', name: playlistName })}
            menu={[
              { label: 'Play', action: () => playFilm(entry.id) },
              { label: 'Add to playlist', action: () => (panel = { filmId: entry.id, kind: 'playlist' }) },
              { label: 'Log / rate', action: () => (panel = { filmId: entry.id, kind: 'log' }) },
              { label: 'Remove from playlist', action: () => void remove(entry.id) },
            ]}
          >
            {#snippet handle()}
              {#if canMove}
                <span class="drag-handle" role="button" tabindex="-1" aria-label="Drag to reorder"
                  ontouchstart={(e) => e.stopPropagation()}
                  onpointerdown={(e) => dragStart(e, i)} onpointermove={dragMove}
                  onpointerup={dragEnd} onpointercancel={dragEnd}>⠿</span>
              {/if}
            {/snippet}
            {#if panel?.filmId === entry.id}
              <FilmPanel kind={panel.kind} filmId={entry.id} title={entry.title} ondone={() => (panel = null)} onclose={() => (panel = null)} />
            {/if}
          </FilmCard>
          </div>
        {/each}
        </div>
        {#if entries.hasMore}
          <InfiniteSentinel onNearEnd={() => void entries.loadMore()} loading={entries.loadingMore} />
        {/if}
      {:else}
        <p class="muted">Loading…</p>
      {/if}
    </div>
  {:else if !error}
    <p class="muted">Loading…</p>
  {/if}
{:else if playlists === null}
  {#if !error}<p class="muted">Loading…</p>{/if}
{:else if playlists.length === 0}
  <div class="card">
    <p class="muted">No playlists yet.</p>
    <div class="row"><button onclick={() => (createOpen = true)}>＋ New playlist</button></div>
  </div>
{:else}
  <div class="row"><button onclick={() => (createOpen = true)}>＋ New playlist</button></div>
  {#each playlists as item (item.id)}
    <button class="playlist" onclick={() => onplaylist(item.id)}>
      <span>
        <strong>{item.name}</strong>
        <span class="muted">{item.film_count} {item.film_count === 1 ? 'film' : 'films'}</span>
      </span>
      {#if item.poster_url}<img src={item.poster_url} alt="" />{/if}
    </button>
  {/each}
{/if}
</PullToRefresh>

<style>
  .reorder-item { position: relative; }
  .reorder-item.animate { transition: transform 150ms ease; }
  .reorder-item.dragging { z-index: 5; opacity: 0.9; }
  .drag-handle {
    flex-shrink: 0;
    min-width: 32px;
    align-self: stretch;
    display: grid;
    place-items: center;
    font-size: 1.25rem;
    color: var(--muted, inherit);
    cursor: grab;
    touch-action: none;
    user-select: none;
  }
  h2 { font-size: 1.1rem; margin: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .phead {
    position: sticky;
    top: var(--below-topbar);
    z-index: 10;
    display: grid;
    gap: 0.5rem;
    padding: 0.5rem 0;
    background: var(--bg);
  }
  .icon { flex-shrink: 0; min-width: 2.75rem; }
  .count { flex-shrink: 0; }
  .playlist {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 0.75rem;
    text-align: left;
  }
  .playlist img { width: 40px; border-radius: 4px; }
  .playlist span { display: grid; gap: 0.15rem; }
</style>
