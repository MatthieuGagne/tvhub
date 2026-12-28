# One module records a watch (#206)

## Problem

"The user watched this film" is written in three places in scope (`Hub.log`, `Hub.log_film`, `seen_session.answer`), each with a different set of related writes. The playlist-leave rule and the rewatch overwrite are hidden inside `library.add_diary_entry`. `seen_session.answer` takes a raw connection and is reachable only from the CLI, so its tests fake the CLI.

`recommend.feedback` is out of scope until the reco v3 epic (#187) settles.

## Decision: consistent write set

Every logged watch performs the same writes, whatever its origin. The only differences between origins are the writes specific to each one. This is a deliberate behaviour change:

- `Hub.log` and seen-session `seen`/`abandoned` answers now add a `seen_film` row (`source = 'diary'`).
- Seen-session answers now finish the film's playing and unfinished sessions.
- `Hub.log` now also finishes the film's other *playing* sessions, not only its unfinished ones.

## Module: `src/tvhub/watch.py`

```python
@dataclass(frozen=True)
class FromSession:
    session_id: int

@dataclass(frozen=True)
class Manual: ...

@dataclass(frozen=True)
class SeenAnswer: ...

Origin = FromSession | Manual | SeenAnswer

def record_watch(conn: sqlite3.Connection, film_id: int, req: LogRequest, origin: Origin, now: str) -> int
```

`record_watch` returns the diary entry id. It does not open or commit a transaction; the caller owns it.

Writes, in order:

1. **Diary entry.** If `req.rewatch` and the film has a diary entry, its latest entry is overwritten (`update_diary_entry`, which leaves its sync state `dirty`; #138). Otherwise a new row is inserted with `origin = 'app'` (the column records which side wrote the entry, not the watch origin).
2. **Seen film.** `add_seen_film(film_id, "diary", now)`, for abandoned watches too.
3. **Playlists.** Unless `"abandoned"` is in `req.tags`, the film leaves every playlist (`remove_watched_from_playlists`).
4. **Sessions.**
   - `FromSession(id)`: that session is closed as `finished` with `diary_entry_id` set; every other `playing` or `unfinished` session of the film is finished.
   - `Manual`, `SeenAnswer`: every `playing` or `unfinished` session of the film is finished (`finish_film_sessions`).

`SeenAnswer` writes the same set as `Manual`. It stays a separate type so call sites name their origin and later origins (recommendation feedback) slot in.

## Library changes

- New `library.insert_diary_entry(conn, film_id, req, origin) -> int`: a plain INSERT. The rewatch branch and the playlist rule move into `record_watch`, which calls `insert_diary_entry` and `remove_watched_from_playlists`.
- `library.add_diary_entry` stays as it is for `recommend.feedback` (`recommend.py:380`), which is out of scope until #187. It remains a second copy of the rewatch/playlist rule until then, and is deleted when feedback moves to `record_watch`. Keeping it also leaves the existing test seeds (`library.add_diary_entry` in ten test files) untouched.
- `library.close_unfinished_sessions` becomes unused: `record_watch` uses `close_session(target, "finished", now, entry_id)` before `finish_film_sessions`, which works because a finished target is excluded by `finish_film_sessions`' status filter. Delete `close_unfinished_sessions` and its two tests (`tests/test_library.py:230-248`).

## Callers

- **`Hub.log(session_id, req)`** validates that the session exists and is playing (`_open_session`), then calls `record_watch(..., FromSession(session_id))`, then `log_result`.
- **`Hub.log_film(film_id, req)`** checks that the film exists, then calls `record_watch(..., Manual())`, then `log_result`.
- **`Hub.answer_seen(tmdb_id, status, *, rating=None, review=None, liked=False) -> dict`** is new. It replaces `seen_session.answer`, uses `self.tmdb` and `self.now()`, and keeps the same validation and return shape (`film_id`, `title`, `status`, `diary_entry_id`):
  - It resolves the film by TMDB id, or creates it from TMDB details.
  - `seen` (requires a rating) and `abandoned` (tag `abandoned`): `record_watch(..., SeenAnswer())`, with `watched_date` set to today.
  - `vague`: `add_seen_film(film_id, "session", now)`.
  - `want`: adds the film to the local watchlist.
  - Every status: `record_session_answer`.
- **`seen_session`** keeps candidate discovery only (`candidates`, `_discover`, constants). `answer` and `_film` move to the hub.
- **`cli/films.py`** `_answer` builds `wiring.hub(config, sandbox=args.sandbox)` and calls `hub.answer_seen(args.tmdb_id, args.status, rating=..., review=..., liked=...)`. `check_rating` and the `want` playlist field stay in the CLI. `_seen_candidates` keeps using a raw connection for `seen_session.candidates`.

## Testing

`tests/test_watch.py` runs against a temporary SQLite file with the real schema. Each test asserts the full post-conditions: the diary row and its sync state, the `seen_film` row, playlist membership and every session's status.

- `FromSession`:
  - The target session is finished and linked.
  - Another `playing` session and an `unfinished` session of the same film are finished.
  - Another film's sessions are untouched.
- `Manual`: a new entry is written, the film is marked seen, it leaves its playlists, and its sessions are finished.
- `SeenAnswer`: same post-conditions as `Manual`.
- A rewatch with a prior entry overwrites that entry (same id, `dirty`).
- A rewatch without a prior entry inserts a new one.
- An `abandoned` tag keeps the film in its playlists and still marks it seen.

`tests/test_seen_session.py`: the answer tests drive `Hub.answer_seen` against a temporary database, with no CLI monkeypatches, and cover each status. The existing `Hub.log`, `log_film` and `seen_session` tests are updated where the new behaviour changes their expected post-conditions (`Hub.log` and seen answers now add a seen mark, seen answers finish sessions).

## Risks

- Finishing other *playing* sessions on `Hub.log` closes a concurrent session of the same film on another device. This is accepted: the film was just logged as watched.
- Two copies of the rewatch/playlist rule exist until #187: `record_watch` and the legacy `library.add_diary_entry` used by `recommend.feedback`. The issue keeps feedback out of scope.
- `add_seen_film` upserts `source` and `added_at`, so a film answered `vague` (`source = 'session'`) and later logged becomes `source = 'diary'` with the later timestamp. Unchanged from today's `log_film` behaviour.
