<script lang="ts">
  import { api, type FilmSimilar } from './api';
  import FilmCard from './FilmCard.svelte';
  import { filmOpenFromSimilar, type FilmOpen } from './filmOrigin';

  let {
    filmId,
    onopen,
  }: {
    filmId: number | null;
    onopen: (open: FilmOpen) => void;
  } = $props();

  // undefined = loading, null = failed/none, object = loaded.
  let data = $state<FilmSimilar | null | undefined>(undefined);
  const loading = $derived(data === undefined);

  // Loaded after the film page: the page renders immediately and this fills in when the request returns.
  $effect(() => {
    const id = filmId;
    let cancelled = false;
    data = id === null ? null : undefined;
    if (id === null) {
      return () => {
        cancelled = true;
      };
    }
    void (async () => {
      try {
        const result = await api.filmSimilar(id);
        if (!cancelled) data = result;
      } catch {
        // Similar films are optional: never break the film page if the lookup fails.
        if (!cancelled) data = null;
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
