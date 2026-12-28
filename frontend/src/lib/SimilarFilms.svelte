<script lang="ts">
  import { api, type FilmSimilar } from './api';
  import FilmCard from './FilmCard.svelte';
  import { filmOpenFromSimilar, type FilmOpen } from './filmOrigin';

  let {
    filmId,
    tmdbId,
    onopen,
  }: {
    filmId: number | null;
    tmdbId: number | null;
    onopen: (open: FilmOpen) => void;
  } = $props();

  let data = $state<FilmSimilar | null>(null);
  let loading = $state(false);

  // Loaded after the film page: the page renders immediately and this fills in when the request returns.
  $effect(() => {
    const id = filmId;
    const tmdb = tmdbId;
    let cancelled = false;
    data = null;
    loading = id !== null || tmdb !== null;
    void (async () => {
      try {
        const result =
          id !== null
            ? await api.filmSimilar(id)
            : tmdb !== null
              ? await api.filmSimilarByTmdb(tmdb)
              : null;
        if (!cancelled) data = result;
      } catch {
        // Similar films are optional: never break the film page if the lookup fails.
      } finally {
        if (!cancelled) loading = false;
      }
    })();
    return () => {
      cancelled = true;
    };
  });
</script>

{#if loading}
  <div class="loading similar-loading"><span class="spinner" aria-hidden="true"></span> Finding similar films…</div>
{/if}

{#if data?.similar.length}
  <section class="similar-block similar-watch">
    <h2>{data.seen ? 'If you liked this, you could also watch…' : 'If you like this, you could also watch…'}</h2>
    <div class="list">
      {#each data.similar as film (film.tmdb_id)}
        <FilmCard
          title={film.title}
          year={film.year}
          posterUrl={film.poster_url}
          availability={film.available}
          onclick={() => onopen(filmOpenFromSimilar(film))}
        />
      {/each}
    </div>
  </section>
{/if}

{#if data && !data.seen && data.loved.length}
  <section class="similar-block similar-loved">
    <h2>You'd like this because you loved…</h2>
    <div class="list">
      {#each data.loved as film (film.tmdb_id)}
        <FilmCard
          title={film.title}
          year={film.year}
          posterUrl={film.poster_url}
          meta={[`★ ${film.rating}`]}
          onclick={() => onopen(filmOpenFromSimilar(film))}
        />
      {/each}
    </div>
  </section>
{/if}

<style>
  h2 { font-size: 1.1rem; margin: 0.75rem 0 0.25rem; }
  .similar-loading { margin-top: 0.75rem; }
</style>
