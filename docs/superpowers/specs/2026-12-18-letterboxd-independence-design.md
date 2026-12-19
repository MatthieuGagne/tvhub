# tvhub — work without Letterboxd

Date: 2026-12-18
Status: approved in brainstorming; awaiting written-spec review
Issue: #54 (blocks #55, Android app)

## 1. Purpose

tvhub must work end to end without Letterboxd. If Letterboxd blocks us,
changes its site, or shuts down, everything except the copy to Letterboxd
keeps working.

- The tvhub database (Turso) is the source of truth for films, the diary and
  reviews.
- Letterboxd is a copy: diary entries are synced to it.
- Search, film lookup, play, logging, the diary and recommendations make no
  Letterboxd calls, on any device (PC, phone, Cloud Run).

Out of scope:
- syncing edits and deletions to Letterboxd (follow-up issue, after a spike);
- tuning the recommendation pools (follow-up issue);
- reading anything back from Letterboxd.

## 2. Evidence (spike, 2026-12-18)

- The diary has 465 films; 124 had a `tmdb_id`. TMDB `/search/movie` by
  title and year matched 464 of 465.
- `lbd recs` is not a Letterboxd recommendation feature (Letterboxd has none).
  It browses the public `/films/` pages by rating, removes watched films, and
  boosts films sharing cast or directors with the user's top-rated films
  (`letterboxd_cli/cli.py`, `recommend_films`).
- TMDB *For you* (`/movie/{id}/recommendations` from 30 five-star films) and
  TMDB *Acclaimed* (`/movie/top_rated` plus `/discover/movie?with_people=`
  for the favourites' directors and cast) produced a usable blended list. Weak
  spots seen:
  - *For you* drifts to sequels;
  - *Acclaimed* lets in new or animated titles with inflated votes;
  - films seen but never logged are not excluded.
- `lbd` creates diary entries through Letterboxd's internal web API
  (`POST /api/v0/production-log-entries`). It has no command to edit or delete
  an entry.
- The official Letterboxd API is not available to personal, recommendation or
  LLM projects (letterboxd.com/api-beta/access).
- The GitHub repository is public, so Actions minutes are free.

## 3. Film identity and data model

### 3.1 Identity

- `film.id` (tvhub's own INTEGER primary key) is the only film identity.
- Every reference to a film uses `film_id`. `recommendation_item` and
  `recommendation_exclusion` move from Letterboxd slugs to `film_id`.

### 3.2 External references on `film`

All three are optional, and each is unique when present.

| Column | Filled by | Used for |
|---|---|---|
| `tmdb_id` | search results, the migration | film details, recommendations, matching |
| `justwatch_id` | JustWatch matching (unchanged) | offers, posters |
| `letterboxd_slug` | the Letterboxd sync, when it posts | sync only |

### 3.3 Creating films

- `library.find_or_create_film` is the only way a film row is created.
- It matches on `tmdb_id`, then `letterboxd_slug`, then `justwatch_id`, and
  inserts only if none match.
- An insert that fails on a unique constraint re-reads and returns the
  existing row.

### 3.4 Diary sync fields

`diary_entry` gains these columns:

| Column | Values |
|---|---|
| `lb_sync_state` | `pending`, `syncing`, `synced`, `failed`, `dirty`, `deleted` |
| `lb_entry_id` | Letterboxd's entry id; NULL until known |
| `lb_claimed_at` | set when a sync claims the entry |
| `lb_synced_at` | set when the sync succeeds |
| `lb_error` | last failure reason |

Deleting a diary entry in tvhub sets `deleted`. The row is kept and hidden
from the diary until deletions can be synced.

### 3.5 Migration

A single cut-over on the shared Turso database. The PC and the cloud backend
upgrade together. Steps:

1. Make `film.letterboxd_slug` nullable.
2. Backfill `film.tmdb_id` with TMDB search by title and year, taking the top
   result. The migration prints each match (tvhub title and year → TMDB title
   and year) and the films with no match, which keep `NULL`.
3. Rewrite the recommendation and exclusion tables to reference `film_id`.
   Exclusion rows whose slug has no film row get a minimal film row created
   through `find_or_create_film`.
4. Map the existing post state onto `lb_sync_state`: posted → `synced`,
   pending → `pending`.

## 4. Film details and lookup

| Need | Source | When the source is down |
|---|---|---|
| Search | JustWatch (unchanged) | `502 justwatch_error`; stored films still open |
| Title, year, runtime, director | TMDB `/movie/{id}` and `/movie/{id}/credits`, new `tmdb.py`, key `TMDB_API_KEY` | show stored details; new films keep JustWatch's title, year and poster |
| Poster, offers | JustWatch (unchanged) | unchanged |
| Letterboxd slug | the sync only | entry stays `pending` |

- `GET /api/films/{id}` opens a film by tvhub id.
- `GET /api/films?ref=` accepts these refs:
  - `tmdb:<id>` → `find_or_create_film`, then fetch TMDB details if the row
    is new or older than 7 days (the existing cache rule);
  - anything else → `400`. Letterboxd links are not accepted: the search box
    searches by title only (decided 2026-12-18 during M3 testing; opening only
    already-known films was not useful).
- The frontend opens films from Playlists, Recommended and the Diary by
  `film.id`. Search results keep sending `tmdb:<id>`.

## 5. Letterboxd sync

### 5.1 Boundary

- `lbsync.py` is the only module that calls Letterboxd.
- Everything else only writes `lb_sync_state`.

### 5.2 State changes

| Event | State |
|---|---|
| Log a film (session log, recommendation "seen") | `pending` |
| Edit an entry that is `synced` | `dirty` |
| Delete an entry | `deleted` |
| A sync claims the entry | `syncing`, `lb_claimed_at` set |
| Letterboxd accepted it | `synced`, `lb_synced_at` set |
| The sync failed | `failed`, `lb_error` set; retried by the next run |

### 5.3 Claiming

- A run claims an entry with
  `UPDATE … SET lb_sync_state='syncing', lb_claimed_at=? WHERE id=? AND lb_sync_state IN ('pending','failed')`.
  It proceeds only if exactly one row changed.
- At the start of each run, claims older than 10 minutes go back to `pending`.

### 5.4 Per entry

1. If the film has no `letterboxd_slug`, resolve it from `tmdb_id` with an
   anonymous GET of `letterboxd.com/tmdb/{id}/` and store it. No `tmdb_id`,
   or no match → `failed`, "film not on Letterboxd".
2. Post with `lbd log`. Store `lb_entry_id` if the response contains it.
3. Mark the entry `synced`.

Accepted gap: a crash after Letterboxd accepts an entry but before it is
marked `synced` posts it again on retry.

`dirty` and `deleted` entries are left untouched. `tvhub letterboxd status`
and the UI count them as "changes not copied to Letterboxd".

### 5.5 Triggers

| Trigger | Where |
|---|---|
| Weekly cron, Monday 13:00 UTC, plus manual `workflow_dispatch` | GitHub Actions workflow `letterboxd-sync`, `concurrency: lb-sync` |
| In the background after logging; at startup (replaces `retry_pending`); "Sync now" button | PC, only when `[letterboxd] sync = true` (default false) |
| None | phone and Cloud Run show "N entries waiting; copied to Letterboxd every Monday" |

- The workflow installs `lbd`, writes the `LBD_SESSION` secret to
  `~/.letterboxd-cli/session.json`, and runs `tvhub letterboxd sync` against
  Turso using `TURSO_AUTH_TOKEN`.
- It needs a `config.toml` holding the `[turso]` URL and `[letterboxd]` sync
  enabled.
- New CLI commands: `tvhub letterboxd sync [--dry-run]` and
  `tvhub letterboxd status`.
- New API routes: `POST /api/letterboxd/sync` (PC only; returns `409` when
  sync is disabled) and `GET /api/letterboxd/status`.
- GitHub disables scheduled workflows after 60 days without commits to a
  public repository and emails a warning first. A manual run or any commit
  re-enables it.

## 6. Recommendations

| Input | Before | After |
|---|---|---|
| Exclusions | database plus `lbd` caches | database only: diary, `seen_film`, dismissed recommendations, matched on `film_id`/`tmdb_id`; titles only for rows without `tmdb_id` |
| Taste profile | `lbd` ratings cache | diary ratings and likes |
| Candidate pool | `lbd recs` | TMDB *For you* + TMDB *Acclaimed* |
| LLM proposals | DeepSeek | unchanged |
| Streaming list | JustWatch popular | unchanged |
| Resolving a pick | JustWatch, then `lbd film` | JustWatch, then `find_or_create_film` by `tmdb_id` |

- `Source` becomes `llm | tmdb | both`. Batches already stored keep their
  `letterboxd` labels.
- Starting rules, to be tuned in the follow-up issue:
  - seed from up to 30 five-star films, liked ones first;
  - vote floor of 300 for *For you* and 1,500 for *Acclaimed*;
  - drop films in the same TMDB collection as a seed.
- If TMDB is unavailable, the batch is built from DeepSeek plus JustWatch, with
  a note on the batch. A missing DeepSeek key still returns
  `deepseek_unavailable`.
- Removed: the `lbd_pages` setting, `_lbd_candidates`, and the `cache_rows`
  and `recs` calls.

## 7. Removals

- `importer.py`, `/api/import`, `/api/import/status`, the import UI and their
  tests. Previously imported data stays.
- `Letterboxd.film`, `slug_for_tmdb`, `recs` and `cache_rows`. `letterboxd.py`
  keeps `log`; slug resolution moves to `lbsync.py`.
- `tvhub lb film` is removed. `tvhub lb log` is replaced by the
  `tvhub letterboxd` commands.
- `tvhub play` and `tvhub jw offers` take a film id, `tmdb:<id>` or a title
  search instead of a Letterboxd link.
- `LbdMissing` and `LbdNotFound` can no longer be raised by lookup routes; only
  the sync raises them.

## 8. Error handling

| Situation | Behaviour |
|---|---|
| TMDB unreachable or no key | stored details; new films use JustWatch data; recommendations skip the TMDB pools, with a note |
| JustWatch unreachable | `502 justwatch_error` on search; stored films open |
| `lbd` missing, session expired, Letterboxd blocked or gone | entries stay `pending` or become `failed` with the reason; the diary is unaffected; the GitHub job fails and GitHub emails the owner |
| Film not on Letterboxd | that entry is `failed`; the others continue |
| Migration finds no TMDB match | `tmdb_id` stays NULL; the count is printed |

## 9. Testing

All with stubs; no network.

- **Migration:** on a copy of the current schema, the slug becomes nullable,
  `tmdb_id` is backfilled from a stub, and recommendation and exclusion rows
  point to the right `film_id`.
- **`find_or_create_film`:** no duplicate, whichever external id arrives
  first.
- **Sync:**
  - every state transition;
  - two concurrent runs never post the same entry;
  - stale claims are released;
  - editing gives `dirty` and deleting gives `deleted`;
  - with sync disabled, `lbd` is never called.
- **Recommendations:** a refresh runs with a stub TMDB and no Letterboxd object
  at all.
- **Whole app:** the API suite runs with no `lbd` executable; search, film,
  play, log and diary all pass.

## 10. Effect on the Android app (#55)

After this lands, the Android spec and plan are revised:
- no `lbd` and no Letterboxd session in the Cloud Run container;
- `TMDB_API_KEY` is added as a Cloud Run secret;
- the "Letterboxd blocked on Cloud Run" gate is removed from milestone M2.

## 11. Risks

- **Letterboxd's internal web API can change.** That only affects the sync:
  entries fail and wait, and nothing else breaks.
- **The weekly cron can be disabled** after 60 days without commits (GitHub
  emails a warning first).
- **TMDB votes are more mainstream than Letterboxd's;** the pools need tuning
  (follow-up issue).
- **Wrong backfill matches.** A title search can pick the wrong film; the
  migration lists every film it matched so the owner can check them.
