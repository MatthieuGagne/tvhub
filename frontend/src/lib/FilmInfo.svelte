<script lang="ts">
  import type { FilmDetail } from './api';
  import { metaLine } from './filmCard';
  import { countryNames, ratings, tmdbUrl, trailerEmbedUrl } from './filmDetails';

  let { detail }: { detail: FilmDetail } = $props();

  const d = $derived(detail.details);
  const genres = $derived(metaLine(d.genres));
  const countries = $derived(metaLine(countryNames(d.countries)));
  const scores = $derived(metaLine(ratings(d)));
  const mine = $derived(detail.my_entry);
  let playing = $state(false);
</script>

{#if d.french_title}<div class="muted">{d.french_title}</div>{/if}
{#if genres}<div class="muted">{genres}</div>{/if}
{#if countries}<div class="muted">{countries}</div>{/if}
{#if scores}<div>{scores}</div>{/if}
{#if d.overview}<p class="overview">{d.overview}</p>{/if}
{#if d.cast.length}<div><span class="muted">With</span> {d.cast.join(', ')}</div>{/if}
{#if mine}
  <div class="mine">
    <span class="muted">My diary</span>
    {metaLine([mine.watched_date, mine.rating !== null && `★ ${mine.rating}`, mine.liked && '♥'])}
    {#if mine.review_text}<p>{mine.review_text}</p>{/if}
  </div>
{/if}
{#if d.trailer_key}
  {#if playing}
    <iframe
      class="trailer"
      src={trailerEmbedUrl(d.trailer_key)}
      title="Trailer"
      allow="autoplay; encrypted-media; picture-in-picture; fullscreen"
      allowfullscreen
      referrerpolicy="strict-origin-when-cross-origin"
    ></iframe>
  {:else}
    <button type="button" onclick={() => (playing = true)}>▶ Trailer</button>
  {/if}
{/if}
{#if detail.film.tmdb_id !== null}
  <a class="muted" href={tmdbUrl(detail.film.tmdb_id)} target="_blank" rel="noopener noreferrer">View on TMDB ↗</a>
{/if}

<style>
  .overview { margin: 0; line-height: 1.45; }
  .mine p { margin: 0.25rem 0 0; }
  .trailer { width: 100%; aspect-ratio: 16 / 9; border: 0; border-radius: 8px; }
  a { justify-self: start; }
</style>
