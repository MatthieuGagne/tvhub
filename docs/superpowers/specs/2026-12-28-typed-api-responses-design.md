# Typed API responses shared with the frontend (#210)

## Problem

Routes return raw `dict(row)` / `asdict(...)` results typed `-> dict`; `frontend/src/lib/api.ts` re-types ~40 shapes by hand. Nothing checks agreement, and they drift: SQLite booleans arrive as `0/1`, nullable columns are typed non-null in TS, new columns leak into responses, and diary PATCH/DELETE have no client.

## Decisions

- TS types are **generated** from the backend schema (not hand-checked, not a generated client).
- Conversion lives in **core**: core returns Pydantic models, routes return them.
- CI runs the drift check **and** the existing backend/frontend checks.
- Diary PATCH/DELETE clients are added in this issue.

## Backend

- New `src/tvhub/schemas.py`: one Pydantic response model per entity that reaches the phone, matching today's `api.ts` shapes. Fields are named explicitly; booleans are `bool`; nullable columns are `X | None` (e.g. `letterboxd_slug: str | None`); envelopes are typed (generic `Paged[T]` for `{items, offset, total}`).
- Row-backed models expose `from_row(row)` reading an explicit field list, so a new DB column does not change any response until added to the model. `0/1` → `bool` conversion happens only here.
- Dataclass results (`core.py` `asdict` sites) convert via `Model.model_validate(obj, from_attributes=True)`.
- `core.py` returns models / lists of models instead of dicts; `_my_entry`'s ad-hoc bool conversion is removed.
- `api.py` route return annotations become the models, so FastAPI uses them as `response_model` and OpenAPI describes every response. `_launch_response` returns a `LaunchResponse` model.
- CLI and tests that consume core results move from `x["field"]` to attribute access.

## Schema export and TS generation

- New CLI command `tvhub openapi` writes `app.openapi()` to `frontend/openapi.json` (committed). It builds the app without a database or real config.
- `openapi-typescript` is added as a frontend devDependency; npm script `gen:api` generates `frontend/src/lib/api.gen.ts` (committed).
- `api.ts` interfaces become aliases of generated schemas (`export type DiaryEntry = components["schemas"]["DiaryEntry"]`), keeping exported names stable for screens. Fetch wrappers remain hand-written, typed by those aliases.
- New clients: `updateDiaryEntry(id, body)` (PATCH `/api/diary/{id}`) and `deleteDiaryEntry(id)` (DELETE).
- Screens are fixed where the corrected types require it: `nowPlaying.ts` `manual === 1` → `manual`, `Diary.svelte` drops `!!entry.rewatch`, and every newly nullable field svelte-check flags is handled.

## CI

New `.github/workflows/check.yml`, on `pull_request` and push to `main`:

- **backend** job: install with uv, `pytest`, then drift check: `tvhub openapi`, `npm ci && npm run gen:api` in `frontend/`, `git diff --exit-code frontend/openapi.json frontend/src/lib/api.gen.ts`.
- **frontend** job: `npm ci`, `npm run check`, `npm test`.

## Error handling

Unchanged. A response that fails model validation is a server bug and surfaces as a 500 naming the field.

## Testing

- Model unit tests: `0/1` row value becomes `bool`; `NULL` slug becomes `None`; an extra row column does not appear in the model output.
- API test via `TestClient`: diary entry response has boolean `rewatch`; playlist summary includes `source` and `remove_when_watched`.
- Existing tests updated for attribute access.
- Runtime acceptance: debug APK in the emulator (`pwsh frontend/scripts/emulator.ps1 -Apk frontend/android/app/build/outputs/apk/debug/app-debug.apk`), exercising diary, now-playing and playlists screens.

## Out of scope

Reco v3 internals beyond the response shapes their routes return; other #116 items not caused by response drift.
