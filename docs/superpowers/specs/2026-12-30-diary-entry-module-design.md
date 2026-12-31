# One diary-entry module (#262)

## Problem

The editable fields of a **Diary entry** are written, read back and compared in five places:

- `syncstate.EDITABLE_COLUMNS` names the columns; `syncstate.edit_applied` compares them; `syncstate.edited` makes a synced entry dirty.
- `library.insert_diary_entry` and `library.update_diary_entry` each encode a `LogRequest` into those columns (tags as `",".join(tags) or None`); `update_diary_entry` then calls `syncstate.edited`.
- Two converters decode a row back into a `LogRequest` and disagree on tags: `library.diary_log_request` keeps `""` from `"a,,b"`; `lbsync.request_from_row` drops it.
- Three request builders clean tags by hand: `cli/common.split_tags`, `api.LogBody.to_request`, and `FeedbackBody`'s inline copy in the `recommendation_feedback` route (#116 item 6), which also repeats `LogBody`'s review cleanup.

## Decision

A new module `src/tvhub/diary_entry.py` owns the **Diary entry**'s editable record, as `identity.py` and `syncstate.py` own theirs (ADR 0005):

- `EDITABLE_COLUMNS`, moved from `syncstate`.
- `clean_tags(tags: Iterable[str]) -> tuple[str, ...]`: the one tag rule, strip each tag and drop empty ones.
- `from_row(row) -> LogRequest`: decode a `diary_entry` row (or a row that selects `d.*`) with `clean_tags(row["tags"].split(","))`.
- `insert(conn, film_id, req, origin) -> int` and `update(conn, entry_id, req) -> bool`: the only SQL that writes the editable columns, sharing one private `LogRequest` → column-values encoder. `update` applies the dirty transition (a `synced`/`syncing` entry becomes `dirty`) in the same module, so "edit an entry" is one call and nobody chains the UPDATE and the transition.

Callers only build or consume `LogRequest`:

| Today | After |
|---|---|
| `library.insert_diary_entry` | `diary_entry.insert` |
| `library.update_diary_entry` + `syncstate.edited` | `diary_entry.update` |
| `library.diary_log_request`, `lbsync.request_from_row` | `diary_entry.from_row` |
| `syncstate.EDITABLE_COLUMNS` | `diary_entry.EDITABLE_COLUMNS` (read by `syncstate.edit_applied`) |
| `cli/common.split_tags` body | `diary_entry.clean_tags(value.split(","))` |
| `LogBody.to_request`, `recommendation_feedback` inline build | one shared conversion (below) |

**API.** A private pydantic base in `api.py` carries the shared fields (`rating`, `review`, `liked`, `rewatch`, `tags`) and one `log_request(watched_date) -> LogRequest` (review: strip, empty → `None`; tags: `clean_tags`). `LogBody` adds the required `watched_date`; `FeedbackBody` adds `status` and the optional `watched_date`, and the route calls `body.log_request(body.watched_date or date.today())`. The base is never a field type, so the OpenAPI document and `frontend/src/lib/api.gen.ts` stay unchanged (ADR 0004); the build checks that by regenerating.

**Import direction.** `diary_entry` imports neither `syncstate` nor `library`; `syncstate` imports `diary_entry` for `EDITABLE_COLUMNS`. No cycle.

## Behaviour changes

- A stored `tags` value with an empty or blank segment (`"a,,b"`, `"a, b"`) now reads back as `("a", "b")` on every path. Before, `Hub.edit_diary` (CLI `diary edit`) re-saved `""` tags, so editing an entry's rating could rewrite `"a,,b"` unchanged while Letterboxd got `("a", "b")`. Rows written by tvhub never contain empty segments, since every writer already cleaned them; Letterboxd-imported rows are the only plausible source.
- Nothing else: same columns, same SQL, same states.

## Non-goals

- Diary reads (`library.list_diary`, `get_diary_entry`, `latest_diary_entry`, `count_diary`) and `library.delete_diary_entry` stay in `library.py`. They don't touch the editable-record rules; moving them is a separate shrink of `library.py` under ADR 0005.
- `syncstate.edit_applied` stays in `syncstate`: it is the sync-side transition (`dirty` → `synced`) and only reads the column list.
- Tags containing a comma (the storage separator) and the CLI's unstripped `--review` are unchanged.
- No schema change (ADR 0003 not touched).

## ADRs relied on

- **0005** A concept's module owns its tables' SQL: `diary_entry.py` joins `OWNERS` in `tests/test_sql_ownership.py`.
- **0004** The backend's schemas are the app contract: the API refactor keeps the schema byte-identical.
- **0001** Hub is the one object routes and commands call: `core.Hub` calls `diary_entry`, routes and CLI keep calling the Hub.
- **0007** (and CLAUDE.md design rule, "row → `LogRequest`" #262): a rule written twice is extracted.

No ADR is contradicted.

## Tests

- `clean_tags` and `from_row` on `"a,,b"`, `" a , b "`, `None`, `""`: the tag rule.
- `update` on a `synced` entry leaves it `dirty`; on a `deleted` entry returns `False` (existing `test_lbsync` / `test_syncstate` cases move to the new names).
- `Hub.edit_diary` on an entry stored with `"a,,b"` saves `"a,b"` (the behaviour change above).
- API: a feedback `seen` and a log request with blank tags and a whitespace review produce the same `LogRequest` (existing route tests cover the wiring).
- `test_sql_ownership` passes with `diary_entry.py` in `OWNERS`.
- Callers' tests migrate from `library.insert_diary_entry` / `update_diary_entry` to `diary_entry.insert` / `update` (clean cutover, no aliases).
