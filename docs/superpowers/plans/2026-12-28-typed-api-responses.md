# Typed API Responses Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every JSON route returns a named Pydantic response model; the frontend's TS types are generated from the OpenAPI schema, and CI fails when the committed schema or generated types drift.

**Architecture:** A new `src/tvhub/schemas.py` holds response models. Row-backed models build with `Model.from_row(row)` (explicit field list = the model's fields; Pydantic lax mode turns SQLite `0/1` into `bool`). `core.Hub` returns models; `api.py` routes annotate them, so FastAPI emits them in OpenAPI. `tvhub openapi` writes `frontend/openapi.json`; `openapi-typescript` writes `frontend/src/lib/api.gen.ts`; `api.ts` re-exports aliases of the generated schemas.

**Tech Stack:** Python 3.13, FastAPI, Pydantic v2, pytest; Svelte 5 + TypeScript, svelte-check, vitest, openapi-typescript; GitHub Actions.

**Spec:** `docs/superpowers/specs/2026-12-28-typed-api-responses-design.md`

## Global Constraints

- Response models live only in `src/tvhub/schemas.py`. Request bodies stay in `api.py`.
- Row-backed models convert only through `from_row`; no `dict(row)` / `asdict(...)` may reach a route response.
- Booleans in responses are `bool`; nullable columns are `X | None`.
- CLI commands keep calling `wiring` directly (repo rule, #205): no per-command helpers.
- `frontend/openapi.json` and `frontend/src/lib/api.gen.ts` are committed and written with LF line endings.
- Tests your change breaks: update assertions from `x["k"]` to `x.k`; don't re-pin unrelated values.
- Run Python tests with `uv run pytest <file>`; frontend checks from `frontend/` with `npm run check` / `npm test`.

## File Map

- Create `src/tvhub/schemas.py`: all response models.
- Create `src/tvhub/cli/openapi.py`: `tvhub openapi`.
- Create `tests/test_schemas.py`: model and route-typing tests.
- Create `frontend/openapi.json`, `frontend/src/lib/api.gen.ts` (generated).
- Create `.github/workflows/check.yml`.
- Modify `src/tvhub/core.py`, `src/tvhub/api.py`, `src/tvhub/library.py:374-379`, `src/tvhub/cli/{__init__,common,diary,jw,play,playlist,recommend}.py`.
- Modify tests: `test_api.py`, `test_cli.py`, `test_core.py`, `test_identity.py`, `test_lookup.py`, `test_playback_start.py`, `test_remote_mode.py`.
- Modify frontend: `package.json`, `src/lib/api.ts`, `src/lib/nowPlaying.ts:58`, `src/lib/Diary.svelte:113`, plus anything svelte-check flags.

---

### Task 1: Schema foundation and diary

**Files:**
- Create: `src/tvhub/schemas.py`, `tests/test_schemas.py`
- Modify: `src/tvhub/core.py` (`_paged_local` :66-73, `_my_entry` :141-147, `log` :605, `log_film` :615, `diary` :774-778, `diary_entry` :780-785, `update_diary` :787-793, `edit_diary` :795-804), `src/tvhub/library.py:374-379` (`get_diary_entry`), `src/tvhub/api.py` (diary/log routes), `src/tvhub/cli/diary.py`, `src/tvhub/cli/play.py:71-72`

**Interfaces:**
- Produces: `Schema` (base, `from_row(row) -> Self`), `Page[T]` (`items, has_more, next, total`), `MyEntry`, `LogResult`, `DiaryEntry`, `DiaryPage`, `DiaryDeleted`; `core._paged_local(items: list[T], offset, total) -> dict` returning kwargs for a `Page` subclass.

- [ ] **Step 1: Write the failing tests** in `tests/test_schemas.py`

```python
import sqlite3
from datetime import date

from fastapi.testclient import TestClient

from hubs import build_hub
from tvhub import identity
from tvhub.api import create_app
from tvhub.models import LogRequest
from tvhub.schemas import DiaryEntry


def _row(**values) -> sqlite3.Row:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    cols = ", ".join(f"? AS {k}" for k in values)
    return conn.execute(f"SELECT {cols}", tuple(values.values())).fetchone()


DIARY = dict(
    id=1, film_id=2, watched_date="2026-12-01", rating=None, liked=1, rewatch=0, review_text=None,
    tags=None, origin="app", lb_sync_state="pending", lb_error=None, title="Arrival", year=2016,
    letterboxd_slug=None, poster_url=None,
)


def test_from_row_turns_sqlite_ints_into_bools():
    entry = DiaryEntry.from_row(_row(**DIARY))
    assert entry.liked is True and entry.rewatch is False


def test_from_row_keeps_null_slug_as_none():
    assert DiaryEntry.from_row(_row(**DIARY)).letterboxd_slug is None


def test_from_row_ignores_columns_the_model_does_not_declare():
    entry = DiaryEntry.from_row(_row(**DIARY, lb_claimed_at="x"))
    assert "lb_claimed_at" not in entry.model_dump()


def test_diary_route_sends_real_booleans(tmp_path):
    hub = build_hub(tmp_path / "t.db")
    hub.startup()
    with hub.database.connect() as conn:
        fid = identity.find_or_create(conn, title="Arrival", year=2016, tmdb_id=329865)
    hub.log_film(fid, LogRequest(watched_date=date(2026, 12, 1), rating=None,
                                 review=None, liked=True, rewatch=False, tags=()))
    item = TestClient(create_app(hub)).get("/api/diary").json()["items"][0]
    assert item["liked"] is True and item["rewatch"] is False
```

(Check `LogRequest`'s field names in `src/tvhub/models.py` before running; fix the constructor call to match.)

- [ ] **Step 2: Run** `uv run pytest tests/test_schemas.py -v`. Expected: FAIL, `ModuleNotFoundError: tvhub.schemas`.

- [ ] **Step 3: Create `src/tvhub/schemas.py`**

```python
"""HTTP response models: the one place a database row becomes what the phone receives.

Row-backed models convert with from_row, which reads exactly the model's fields, so a new
column changes no response until a model declares it, and SQLite 0/1 becomes bool.
"""

from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict


class Schema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    @classmethod
    def from_row(cls, row: Any) -> Self:
        return cls.model_validate({name: row[name] for name in cls.model_fields})


class Page[T](Schema):
    items: list[T]
    has_more: bool
    next: str | None
    total: int | None


class MyEntry(Schema):
    watched_date: str
    rating: float | None
    liked: bool
    review_text: str | None


class LogResult(Schema):
    diary_entry_id: int
    lb_sync_state: Literal["pending", "syncing", "synced", "failed", "dirty", "deleted"]


class DiaryEntry(Schema):
    id: int
    film_id: int
    watched_date: str
    rating: float | None
    liked: bool
    rewatch: bool
    review_text: str | None
    tags: str | None
    origin: str
    lb_sync_state: str
    lb_error: str | None
    title: str
    year: int | None
    letterboxd_slug: str | None
    poster_url: str | None


class DiaryPage(Page[DiaryEntry]):
    pass


class DiaryDeleted(Schema):
    deleted: int
```

- [ ] **Step 4: Convert core and library**
  - `library.get_diary_entry`: select `d.*, f.title, f.year, f.letterboxd_slug, f.poster_url`.
  - `_paged_local` keeps returning the four envelope keys; callers build the page: `DiaryPage(**_paged_local([DiaryEntry.from_row(r) for r in rows], offset, total))`. Retype it `def _paged_local(items: list, offset: int, total: int) -> dict[str, Any]`.
  - `_my_entry(entry) -> MyEntry | None`: `return None if entry is None else MyEntry.from_row(entry)`.
  - `diary -> DiaryPage`, `diary_entry -> DiaryEntry`, `edit_diary -> DiaryEntry` (both via `DiaryEntry.from_row(library.get_diary_entry(...))`).
  - `update_diary -> DiaryEntry`: replace the `SELECT * FROM diary_entry` with `library.get_diary_entry(conn, entry_id)` (one shape for every diary response).
  - `log`, `log_film -> LogResult`: `LogResult.model_validate(library.log_result(conn, entry_id))` at the return (keep `library.log_result` as is: `recommend.py` uses it).
- [ ] **Step 5: Routes** in `api.py`: `diary -> DiaryPage`, `update_diary -> DiaryEntry`, `delete_diary -> DiaryDeleted` returning `DiaryDeleted(deleted=entry_id)`, `log_session`/`log_film -> LogResult`.
- [ ] **Step 6: CLI.** `cli/diary.py` `_line(e: DiaryEntry)`: replace each `e["k"]` with `e.k`; `page.items`, `page.total`; `_show` iterates `hub.diary_entry(args.id).model_dump().items()`; `result.diary_entry_id`, `result.lb_sync_state`. `cli/play.py:72`: `result.diary_entry_id`, `result.lb_sync_state`.
- [ ] **Step 7: Migrate tests** that index these results: `test_core.py:674,679,695-699` (`result.lb_sync_state`, `result.diary_entry_id`, `hub.diary().items`), and any `my_entry["k"]` in `test_core.py:354,362` → attributes. Run `uv run pytest tests/test_schemas.py tests/test_core.py tests/test_cli.py tests/test_cli_manage.py tests/test_api.py -q`. Expected: PASS.
- [ ] **Step 8: Commit** `refactor: typed diary responses (#210)`.

---

### Task 2: Films, search and similar

**Files:**
- Modify: `src/tvhub/schemas.py`, `src/tvhub/core.py` (`search_paged` :301-308, `film` :392-478, `film_detail` :384-387, `similar` :389-390), `src/tvhub/api.py` (`film`, `film_by_id`, `film_similar`, `search`), `src/tvhub/cli/jw.py:20-26`, `src/tvhub/cli/play.py:34-44`
- Test: `tests/test_schemas.py`, migrate `test_core.py`, `test_cli.py:46,53,64,72`, `test_identity.py:112-113`, `test_lookup.py:30-66`, `test_api.py:166`, `test_remote_mode.py:31`

**Interfaces:**
- Consumes: `Schema`, `Page`, `MyEntry` (Task 1).
- Produces: `Film`, `FilmDetails`, `Plan`, `WatchOption`, `RentalOffer`, `FilmDetail`, `SearchHit`, `SearchPage`, `SimilarFilm`, `LovedFilm`, `FilmSimilar`.

- [ ] **Step 1: Failing test** (append to `tests/test_schemas.py`)

```python
from tvhub.schemas import Film


def test_film_slug_is_nullable():
    film = Film.from_row(_row(id=1, title="X", year=None, poster_url=None, runtime=None, director=None,
                              tmdb_id=None, justwatch_id=None, letterboxd_slug=None))
    assert film.letterboxd_slug is None
```

- [ ] **Step 2: Run** `uv run pytest tests/test_schemas.py -v`. Expected: FAIL, `ImportError: Film`.
- [ ] **Step 3: Add models**

```python
PlanKind = Literal["deep_link", "open"]


class Film(Schema):
    id: int
    title: str
    year: int | None
    poster_url: str | None
    runtime: int | None
    director: str | None
    tmdb_id: int | None
    justwatch_id: str | None
    letterboxd_slug: str | None


class Plan(Schema):
    service_id: str
    service_name: str
    kind: PlanKind
    channel_id: str
    content_id: str | None
    media_type: str | None
    post_launch_key: str | None
    link_source: Literal["manual", "auto"] | None


class WatchOption(Schema):
    service_name: str
    subscribed: bool
    vf: bool


class RentalOffer(Schema):
    service_id: str
    service_name: str
    kind: Literal["rent", "buy"]
    price: str
    qualities: list[str]
    vf: bool


class FilmDetails(Schema):
    overview: str | None
    cast: list[str]
    trailer_key: str | None
    french_title: str | None
    genres: list[str]
    countries: list[str]
    imdb_score: float | None
    imdb_votes: int | None
    tmdb_score: float | None
    jw_score: float | None


class FilmDetail(Schema):
    film: Film
    plans: list[Plan]
    where_to_watch: list[WatchOption]
    rentals: list[RentalOffer]
    youtube_rental: str | None
    details: FilmDetails
    my_entry: MyEntry | None


class SearchHit(Schema):
    title: str
    year: int | None
    poster_url: str | None
    tmdb_id: int | None
    justwatch_id: str
    available: list[str]
    seen: bool
    rating: float | None
    liked: bool


class SearchPage(Page[SearchHit]):
    pass


class SimilarFilm(Schema):
    film_id: int | None
    tmdb_id: int
    title: str
    year: int | None
    poster_url: str | None
    available: list[str] | None


class LovedFilm(Schema):
    film_id: int
    tmdb_id: int
    title: str
    year: int | None
    poster_url: str | None
    rating: float


class FilmSimilar(Schema):
    seen: bool
    similar: list[SimilarFilm]
    loved: list[LovedFilm]
```

(`SearchHit.tmdb_id` is `int | None` because tests build hits with `None`; the dataclass annotation is wrong there.)

- [ ] **Step 4: Core.** `Hub.film -> FilmDetail`: keep the internal `film` row for the logic that reads it (`_youtube_rental`, `film["tmdb_id"]`); build the return as `FilmDetail(film=Film.from_row(row), plans=[Plan.model_validate(p) for p in plans], where_to_watch=[WatchOption.model_validate(w) for w in ...], rentals=[RentalOffer.model_validate(r) for r in rentals], youtube_rental=..., details=FilmDetails(...same keys as today...), my_entry=_my_entry(entry))`. `film_detail -> FilmDetail`. `search_paged -> SearchPage` (`items=[SearchHit.model_validate(h) for h in hits]`). `similar -> FilmSimilar.model_validate(self.similar_service.for_film(...))` (keep whatever call is there now; validate its dict).
- [ ] **Step 5: Routes**: `film`, `film_by_id -> FilmDetail`, `film_similar -> FilmSimilar`, `search -> SearchPage`.
- [ ] **Step 6: CLI.** `jw.py`: `detail.film.title` etc. `play.py:34-44`: `detail.film`, `detail.plans`, `p.service_id`, `detail.where_to_watch`, `w.service_name`, `plan.kind`, `film.id`.
- [ ] **Step 7: Migrate tests** listed in Files (`["film"]["id"]` → `.film.id`, `["plans"]` → `.plans`, `p["service_id"]` → `p.service_id`, `["details"]["genres"]` → `.details.genres`, `["youtube_rental"]` → `.youtube_rental`, `["rentals"]` → `.rentals`, `["my_entry"]` → `.my_entry`). Where a test compares to a dict/tuple (e.g. `genres == ("Drama",)`), compare to a list. Run `uv run pytest tests/test_schemas.py tests/test_core.py tests/test_cli.py tests/test_identity.py tests/test_lookup.py tests/test_api.py tests/test_remote_mode.py tests/test_similar.py -q`. Expected: PASS.
- [ ] **Step 8: Commit** `refactor: typed film, search and similar responses (#210)`.

---

### Task 3: Sessions and launches

**Files:**
- Modify: `src/tvhub/schemas.py`, `src/tvhub/core.py` (`session` :492-497, `current_sessions` :499-521, `attach` :565-583, `record_progress` :585-589, `close` :599-603, `record_launch_check` :485-490), `src/tvhub/api.py` (`_launch_response`, session routes, three launch routes), `src/tvhub/cli/play.py:62-77`
- Test: `tests/test_schemas.py`, migrate `test_core.py` session lines, `test_cli.py:118,130`, `test_api.py:185`, `test_playback_start.py:55-91`, `test_remote_mode.py:69-101`

**Interfaces:**
- Consumes: `Plan`, `MyEntry` (Tasks 1-2).
- Produces: `Session`, `SessionLibrary`, `OpenSession`, `CurrentSessions`, `PostLaunch`, `EcpAction`, `LaunchResult.from_launch(launch: playback.Launch) -> LaunchResult`.

`playback.py` returns `Session` rows to core via `dict(row)` (`playback.py:267-273`); convert in core at the `Hub` method that returns it, not in `playback.py`.

- [ ] **Step 1: Failing test**

```python
from tvhub.schemas import Session

SESSION = dict(
    id=1, film_id=2, service_id=None, plan="open", status="playing", started_at="t", last_position_s=None,
    duration_s=None, launch_check="pending", diary_entry_id=None, manual=1, title="X", poster_url=None,
    backdrop_url=None, year=None, runtime=None, channel_id=None,
)


def test_session_manual_is_bool():
    assert Session.from_row(_row(**SESSION)).manual is True
```

- [ ] **Step 2: Run**: FAIL on import.
- [ ] **Step 3: Add models**

```python
class Session(Schema):
    id: int
    film_id: int
    service_id: str | None
    plan: str
    status: Literal["playing", "finished", "unfinished", "not_watched"]
    started_at: str
    last_position_s: int | None
    duration_s: int | None
    launch_check: Literal["pending", "ok", "failed"]
    diary_entry_id: int | None
    manual: bool
    title: str
    poster_url: str | None
    backdrop_url: str | None
    year: int | None
    runtime: int | None
    channel_id: str | None


class SessionLibrary(Schema):
    my_entry: MyEntry | None
    playlists: list[str]


class OpenSession(Session):
    library: SessionLibrary


class CurrentSessions(Schema):
    open: OpenSession | None
    continue_watching: list[Session]


class PostLaunch(Schema):
    key: str
    settle_s: float
    attempts: int
    retry_s: float


class EcpAction(Schema):
    channel_id: str
    params: dict[str, str] | None
    post_launch: PostLaunch | None
    verify_delay_s: float | None
    channel_timeout_s: float
    channel_poll_s: float
    player_poll_s: float


class LaunchResult(Schema):
    plan: Plan
    session_id: int | None
    action: EcpAction | None

    @classmethod
    def from_launch(cls, launch: Any) -> Self:
        return cls(plan=Plan.model_validate(launch.plan), session_id=launch.session_id,
                   action=None if launch.action is None else EcpAction.model_validate(launch.action))
```

- [ ] **Step 4: Core.** Every method listed returns `Session` via `Session.from_row(row)` (for `playback`-returned dicts, `Session.model_validate(d)`). `current_sessions -> CurrentSessions`: `OpenSession(**Session.from_row(row).model_dump(), library=SessionLibrary(my_entry=_my_entry(entry), playlists=names))`; set `open_session.backdrop_url = fetched` where the code replaces it today; `continue_watching=[Session.from_row(r) for r in keep]`.
- [ ] **Step 5: API.** Replace `_launch_response` body: `if launch.finish is not None: background.add_task(launch.finish)`; `return LaunchResult.from_launch(launch)`; annotate `-> LaunchResult` on it and on `play`, `toutv_launch`, `youtube_launch`. Session routes `-> Session`; `current_sessions -> CurrentSessions`.
- [ ] **Step 6: CLI** `play.py:62-77`: attribute access (`session.id`, `session.title`, ...).
- [ ] **Step 7: Migrate tests** (`s["status"]` → `s.status`; `session["manual"]` → `session.manual`, comparing to `True`/`False` instead of `1`/`0`; `launch.action["params"]` stays dict access because `Launch.action` is still the playback dict; `test_youtube_hub.py` reads HTTP JSON and needs no change). Run `uv run pytest tests/test_schemas.py tests/test_core.py tests/test_cli.py tests/test_api.py tests/test_playback_start.py tests/test_remote_mode.py tests/test_youtube_hub.py -q`. Expected: PASS.
- [ ] **Step 8: Commit** `refactor: typed session and launch responses (#210)`.

---

### Task 4: Playlists

**Files:**
- Modify: `src/tvhub/schemas.py`, `src/tvhub/core.py` (`playlists` :684-686, `playlist` :688-712, `add_to_playlist` :714-721, `remove_from_playlist` :730-736, `create_playlist` :738-747, `update_playlist` :749-759, `move_playlist_entry` :766-772), `src/tvhub/api.py` (playlist routes), `src/tvhub/cli/common.py:81-85`, `src/tvhub/cli/playlist.py:66-108`
- Test: `tests/test_schemas.py`; migrate any playlist-result indexing in `test_core.py`/`test_api.py`/`test_library.py` that goes through `Hub`

**Interfaces:**
- Consumes: `Film`, `Page` (Tasks 1-2).
- Produces: `Playlist`, `PlaylistSummary`, `PlaylistEntry`, `PlaylistDetail`, `Added`, `Removed`, `Moved`, `Deleted`.

- [ ] **Step 1: Failing test**

```python
def test_playlists_route_sends_source_and_remove_when_watched(tmp_path):
    hub = build_hub(tmp_path / "t.db")
    hub.startup()
    hub.create_playlist("Later", None)
    summary = TestClient(create_app(hub)).get("/api/playlists").json()[0]
    assert summary["source"] == "local" and summary["remove_when_watched"] is False
```

(If the default `remove_when_watched` for a created playlist is `1`, assert `is True`; the point is a JSON boolean.)

- [ ] **Step 2: Run**: FAIL (`remove_when_watched` is `0`).
- [ ] **Step 3: Add models**

```python
class Playlist(Schema):
    id: int
    name: str
    description: str | None
    source: Literal["local", "letterboxd"]
    remove_when_watched: bool


class PlaylistSummary(Playlist):
    film_count: int
    poster_url: str | None


class PlaylistEntry(Film):
    position: int
    note: str | None


class PlaylistDetail(Page[PlaylistEntry]):
    playlist: Playlist


class Added(Schema):
    added: bool


class Removed(Schema):
    removed: bool


class Moved(Schema):
    moved: bool


class Deleted(Schema):
    deleted: bool
```

- [ ] **Step 4: Core.** `playlists -> list[PlaylistSummary]` (`from_row`); `playlist -> PlaylistDetail(playlist=Playlist.from_row(row), **_paged_local([PlaylistEntry.from_row(e) for e in entries], offset, total))`; `create_playlist`, `update_playlist -> Playlist`; `add_to_playlist -> Added`; `remove_from_playlist -> Removed`; `move_playlist_entry -> Moved`.
- [ ] **Step 5: Routes** annotated accordingly; `delete_playlist -> Deleted` returning `Deleted(deleted=True)`.
- [ ] **Step 6: CLI.** `common.py:81-85`: `p.id`, `p.name`. `playlist.py`: `p.remove_when_watched`, `p.id`, `p.name`, `p.film_count`, `p.source`, `page.playlist.name`, `page.items`, `f.note`, `f.position`, `f.title`, `f.year`, `f.id`, `hub.add_to_playlist(...).added`, `row.id`, `row.name`.
- [ ] **Step 7: Run** `uv run pytest tests/test_schemas.py tests/test_core.py tests/test_api.py tests/test_cli_manage.py tests/test_library.py -q`. Expected: PASS.
- [ ] **Step 8: Commit** `refactor: typed playlist responses (#210)`.

---

### Task 5: Recommendations

**Files:**
- Modify: `src/tvhub/schemas.py`, `src/tvhub/core.py` (`recommendations` :825, `refresh_recommendations` :837, `recommendation_feedback` :840, `recommendation_reason` :848, `set_recommendation_mood` :851, `clear_recommendation_mood` :860), `src/tvhub/api.py` (recommendation routes), `src/tvhub/cli/recommend.py:18-47`
- Test: `tests/test_recommend_api.py` (HTTP JSON; must still pass unchanged)

`recommend.py` keeps returning dicts (reco internals are out of scope); `core` validates them into models at the `Hub` boundary.

**Interfaces:**
- Produces: `RecommendationItem`, `MaybeLaterItem`, `RecommendationStats`, `RecommendationBatch`, `MoodParsed`, `MoodState`, `Recommendations`, `RefreshStarted`, `MoodSet`, `FeedbackResult`, `ReasonResult`.

- [ ] **Step 1: Add models**

```python
RecommendationSlot = Literal["new", "gem", "classic"]


class RecommendationItem(Schema):
    id: int
    batch_id: int
    position: int
    film_id: int
    title: str
    year: int | None
    poster_url: str | None
    available: str | None
    source: Literal["llm", "tmdb", "letterboxd", "both"]
    score: float
    reason: str
    slot: RecommendationSlot | None
    taste_score: float | None
    director_boost: float | None
    llm_rank_score: float | None
    ranker_fit: float | None
    vote_average: float | None
    vote_count: int | None
    feedback_reason: Literal["known", "mood", "weak"] | None
    feedback: Literal["seen", "not_seen", "dismissed"] | None
    feedback_at: str | None


class MaybeLaterItem(RecommendationItem):
    batch_created_at: str


class RecommendationStats(Schema):
    drops: dict[str, int]
    slots: dict[RecommendationSlot, int]
    degraded: bool


class RecommendationBatch(Schema):
    id: int
    created_at: str
    status: str
    model: str | None
    error: str | None
    note: str | None
    stats: RecommendationStats | None


class MoodParsed(Schema):
    anchors: list[str]
    genres: list[str]
    keywords: list[tuple[int, str]]
    era: tuple[int | None, int | None] | None
    runtime_max: int | None
    countries: list[str]
    popularity: str | None
    vibe: str | None


class MoodState(Schema):
    prompt: str
    once: bool
    parsed: MoodParsed | None
    loosened: list[str]
    status: Literal["parsing", "filling", "ok", "error"]
    error: str | None


class Recommendations(Schema):
    status: Literal["running", "ok", "failed"] | None
    error: str | None
    last_error: str | None
    running_since: str | None
    batch: RecommendationBatch | None
    items: list[RecommendationItem]
    maybe_later: list[MaybeLaterItem]
    queue_size: int
    mood: MoodState | None


class RefreshStarted(Schema):
    status: Literal["running"]
    batch_id: int


class MoodSet(Schema):
    mood: MoodState


class ReasonResult(Schema):
    item: RecommendationItem | None


class FeedbackResult(ReasonResult):
    diary_entry_id: int | None = None
    lb_sync_state: str | None = None
```

- [ ] **Step 2: Core.** `recommendations`, `refresh_recommendations`, `clear_recommendation_mood -> Recommendations.model_validate(...)`; `set_recommendation_mood -> MoodSet`; `recommendation_feedback -> FeedbackResult`; `recommendation_reason -> ReasonResult`. Before relying on `MoodParsed`, read the parsed-mood producer in `src/tvhub/reco/` / `recommend.py` and make field types match what it writes (the TS type is the current best description; the producer wins).
- [ ] **Step 3: Routes** annotated; `refresh_recommendations` returns `RefreshStarted(status="running", batch_id=batch_id)`; `set_recommendation_mood` keeps `status_code=202`.
- [ ] **Step 4: CLI** `recommend.py`: `body.batch`, `body.items`, `batch.id`, `batch.created_at`, `item.position/title/year/score/source/reason`, `body.maybe_later`, `body.status`, `body.last_error`.
- [ ] **Step 5: Run** `uv run pytest tests/test_recommend_api.py tests/test_cli_reco.py tests/test_reco_mood.py -q`. Expected: PASS. A 500 with a Pydantic validation error means a model disagrees with the real payload: fix the model, not the payload.
- [ ] **Step 6: Commit** `refactor: typed recommendation responses (#210)`.

---

### Task 6: Remaining routes and the all-routes-typed guard

**Files:**
- Modify: `src/tvhub/schemas.py`, `src/tvhub/core.py` (`sync_letterboxd` :669-677, `letterboxd_status` :679-680, `toutv_titles` :936-945, `refresh_toutv_titles` :947, `youtube_search` :950-960, `devices` :962, `upsert_device` :966-972, `remote_apps` :983, `remote_context` :992, `services` :995-1010, `set_services` :1012, `now_playing` :1023), `src/tvhub/api.py` (all remaining routes)
- Test: `tests/test_schemas.py`; migrate `test_api.py:1283`, `test_core.py:677,716,725-745`, `test_playback_start.py:84-99`, `test_remote_mode.py:125,132-150`

**Interfaces:**
- Produces: `Health`, `SyncFailure`, `SyncReport`, `LetterboxdStatus`, `TouTvTitle`, `TouTvPage`, `YouTubeVideo`, `YouTubePage`, `DeviceRecord`, `DeviceDeleted`, `ServiceInfo`, `RemoteContext`, `KeyPressed`, `RemoteApp`, `AppLaunched`, `NowPlayingApp`, `NowPlaying`.

- [ ] **Step 1: Failing guard test**

```python
import typing

from fastapi.routing import APIRoute
from pydantic import BaseModel


def _typed(model) -> bool:
    args = typing.get_args(model)
    target = args[0] if args else model
    return isinstance(target, type) and issubclass(target, BaseModel)


def test_every_json_route_declares_a_response_model(tmp_path):
    app = create_app(build_hub(tmp_path / "t.db"))
    untyped = [f"{sorted(r.methods)} {r.path}" for r in app.routes
               if isinstance(r, APIRoute) and r.path != "/api/remote/apps/{app_id}/icon"
               and not _typed(r.response_model)]
    assert untyped == []
```

- [ ] **Step 2: Run**: FAIL listing the routes still on `dict`.
- [ ] **Step 3: Add models**

```python
class Health(Schema):
    tv: Literal["connected", "unreachable", "control_disabled", "remote"]


class SyncFailure(Schema):
    id: int
    error: str


class SyncReport(Schema):
    synced: int
    updated: int
    deleted: int
    failed: list[SyncFailure]
    planned: list[int]


class LetterboxdStatus(Schema):
    enabled: bool
    counts: dict[str, int]


class TouTvTitle(Schema):
    kind: Literal["film", "serie"]
    slug: str
    key: str
    title: str
    info: str
    tier: str
    image_url: str
    tmdb_id: int | None
    year: int | None
    poster_url: str | None


class TouTvPage(Page[TouTvTitle]):
    pass


class YouTubeVideo(Schema):
    video_id: str
    title: str
    channel: str
    thumbnail_url: str


class YouTubePage(Page[YouTubeVideo]):
    pass


class DeviceRecord(Schema):
    mac: str
    name: str | None
    location: str | None
    model: str | None
    updated_at: str


class DeviceDeleted(Schema):
    deleted: str


class ServiceInfo(Schema):
    id: str
    name: str
    channel_id: str | None
    app_name_re: str
    deep_linkable: bool
    subscribed: bool
    priority: int


class RemoteContext(Schema):
    subscribed_channels: list[str]


class KeyPressed(Schema):
    key: str


class RemoteApp(Schema):
    id: str
    name: str
    subscribed: bool


class AppLaunched(Schema):
    app_id: str


class NowPlayingApp(Schema):
    id: str
    name: str


class NowPlaying(Schema):
    app: NowPlayingApp | None
    state: str
    position_s: int | None
    duration_s: int | None
```

- [ ] **Step 4: Core.** Row-backed: `toutv_titles -> TouTvPage` (`from_row`), `devices -> list[DeviceRecord]`, `upsert_device -> DeviceRecord`. Dataclass/dict-backed via `model_validate`: `refresh_toutv_titles -> list[TouTvTitle]`, `youtube_search -> YouTubePage`, `sync_letterboxd -> SyncReport`, `letterboxd_status -> LetterboxdStatus`, `remote_apps -> list[RemoteApp]`, `remote_context -> RemoteContext`, `now_playing -> NowPlaying`, `services`/`set_services -> list[ServiceInfo]` (build `ServiceInfo(...)` where the dict literal is today).
- [ ] **Step 5: Routes.** Annotate all of them; literal routes return models: `health -> Health(tv=hub.tv_status())`, `delete_device -> DeviceDeleted(deleted=mac)`, `press -> KeyPressed(key=key)`, `launch_app -> AppLaunched(app_id=app_id)`.
- [ ] **Step 6: Migrate tests** listed in Files (`["counts"]["synced"]` → `.counts["synced"]`, `report["failed"][0]["error"]` → `report.failed[0].error`, `["items"][0]` → `.items[0]`, `title["slug"]` → `title.slug`, `hub.remote_context() == {...}` → `== RemoteContext(...)`).
- [ ] **Step 7: Run** `uv run pytest -q`. This is the one full-suite run in the plan: Tasks 1-6 together touched most Hub methods. Expected: PASS, including the guard.
- [ ] **Step 8: Commit** `refactor: typed responses for every remaining route (#210)`.

---

### Task 7: Schema export, generated TS, diary clients

**Files:**
- Create: `src/tvhub/cli/openapi.py`, `frontend/openapi.json`, `frontend/src/lib/api.gen.ts`
- Modify: `src/tvhub/cli/__init__.py` (`COMMANDS`), `frontend/package.json`, `frontend/package-lock.json`, `frontend/src/lib/api.ts`, `frontend/src/lib/nowPlaying.ts:58`, `frontend/src/lib/Diary.svelte:113`, test fixtures svelte-check flags (e.g. `Playlists.test.ts:35`)
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: every model in `schemas.py`.
- Produces: `tvhub openapi [--out PATH]` (default `frontend/openapi.json`); npm script `gen:api`; `api.updateDiaryEntry(id: number, body: LogBody): Promise<DiaryEntry>`, `api.deleteDiaryEntry(id: number): Promise<{ deleted: number }>`.

- [ ] **Step 1: Failing test** (append to `tests/test_cli.py`)

```python
import json

from tvhub.cli import main


def test_openapi_command_writes_typed_schema(tmp_path):
    out = tmp_path / "openapi.json"
    main(["--config", str(tmp_path / "none.toml"), "openapi", "--out", str(out)])
    schemas = json.loads(out.read_text(encoding="utf-8"))["components"]["schemas"]
    assert schemas["DiaryEntry"]["properties"]["liked"]["type"] == "boolean"
```

- [ ] **Step 2: Run** `uv run pytest tests/test_cli.py -k openapi -v`. Expected: FAIL (`invalid choice: 'openapi'`).
- [ ] **Step 3: Create `src/tvhub/cli/openapi.py`**

```python
"""`tvhub openapi`: write the API schema the frontend's types are generated from."""

import argparse
import json
from pathlib import Path

from .. import wiring
from ..config import Config

DEFAULT_OUT = Path(__file__).resolve().parents[3] / "frontend" / "openapi.json"


def register(sub: argparse._SubParsersAction) -> None:
    cmd = sub.add_parser("openapi", help="write the HTTP API schema (frontend/openapi.json)")
    cmd.add_argument("--out", type=Path, default=DEFAULT_OUT)
    cmd.set_defaults(func=_openapi)


def _openapi(config: Config, args: argparse.Namespace) -> None:
    from ..api import create_app

    # Building the app opens no database connection; the hub is only read by route handlers.
    schema = create_app(wiring.hub(config, sandbox=True)).openapi()
    with args.out.open("w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(schema, indent=2) + "\n")
```

Add `openapi` to the import and to `COMMANDS` in `cli/__init__.py`.

- [ ] **Step 4: Run** the test: PASS. Then `uv run tvhub openapi` and check `frontend/openapi.json` exists.
- [ ] **Step 5: Generator.** In `frontend/`: `npm install -D openapi-typescript`; add script `"gen:api": "openapi-typescript openapi.json -o src/lib/api.gen.ts"`; run `npm run gen:api`.
- [ ] **Step 6: Rewrite `api.ts` types as aliases.** Delete each hand-written response type and replace with aliases at the top of `api.ts`:

```ts
import type { components } from './api.gen';

type S = components['schemas'];
export type Plan = S['Plan'];
export type PlanKind = Plan['kind'];
export type Film = S['Film'];
export type FilmDetails = S['FilmDetails'];
export type MyEntry = S['MyEntry'];
export type RemoteApp = S['RemoteApp'];
export type NowPlaying = S['NowPlaying'];
export type WatchOption = S['WatchOption'];
export type RentalOffer = S['RentalOffer'];
export type FilmDetail = S['FilmDetail'];
export type SearchHit = S['SearchHit'];
export type Page<T> = Omit<S['SearchPage'], 'items'> & { items: T[] };
export type PlaylistEntry = S['PlaylistEntry'];
export type SearchResult = S['SearchPage'];
export type Session = S['Session'];
export type SessionLibrary = S['SessionLibrary'];
export type OpenSession = S['OpenSession'];
export type CurrentSessions = S['CurrentSessions'];
export type TvState = S['Health']['tv'];
export type PostLaunch = S['PostLaunch'];
export type EcpAction = S['EcpAction'];
export type LaunchResult = S['LaunchResult'];
export type RemoteContext = S['RemoteContext'];
export type LogResult = S['LogResult'];
export type LetterboxdStatus = S['LetterboxdStatus'];
export type LetterboxdSyncResult = S['SyncReport'];
export type DeviceRecord = S['DeviceRecord'];
export type ServiceInfo = S['ServiceInfo'];
export type PlaylistSummary = S['PlaylistSummary'];
export type PlaylistDetail = S['PlaylistDetail'];
export type TouTvTitle = S['TouTvTitle'];
export type TouTvKind = TouTvTitle['kind'];
export type YouTubeVideo = S['YouTubeVideo'];
export type DiaryEntry = S['DiaryEntry'];
export type RecommendationItem = S['RecommendationItem'];
export type RecommendationSource = RecommendationItem['source'];
export type RecommendationSlot = NonNullable<RecommendationItem['slot']>;
export type RecommendationStats = S['RecommendationStats'];
export type RecommendationBatch = S['RecommendationBatch'];
export type MoodState = S['MoodState'];
export type Recommendations = S['Recommendations'];
export type SimilarFilm = S['SimilarFilm'];
export type LovedFilm = S['LovedFilm'];
export type FilmSimilar = S['FilmSimilar'];
```

Keep the request-body and UI-only types hand-written (`LogBody`, `ServiceSave`, `PlaylistSort`, `PlaylistView`, `NotInterestedReason`, `RecommendationFeedbackBody`). If a schema name in `api.gen.ts` differs (e.g. a `-Output` suffix), use the generated name.

- [ ] **Step 7: Diary clients.** In the `api` object, next to the existing diary call:

```ts
  updateDiaryEntry: (id: number, body: LogBody) => call<DiaryEntry>('PATCH', `/api/diary/${id}`, body),
  deleteDiaryEntry: (id: number) => call<S['DiaryDeleted']>('DELETE', `/api/diary/${id}`),
```

- [ ] **Step 8: Fix what the corrected types expose.** `nowPlaying.ts:58`: `open?.manual === 1` → `open?.manual === true`. `Diary.svelte:113`: `!!entry.rewatch` → `entry.rewatch`. Run `npm run check` and fix each error at its use site (nullable `letterboxd_slug`, test fixtures using `0/1` or `''` for nullable fields → `false`/`null`). No `as` casts to silence an error.
- [ ] **Step 9: Run** in `frontend/`: `npm run check` and `npm test`. Expected: 0 errors, all tests pass. Then `uv run pytest tests/test_cli.py -q`: PASS.
- [ ] **Step 10: Commit** `feat: generate frontend API types from the backend schema (#210)`.

---

### Task 8: CI workflow

**Files:**
- Create: `.github/workflows/check.yml`

- [ ] **Step 1: Write the workflow**

```yaml
name: check
on:
  pull_request:
  push:
    branches: [master]
permissions: { contents: read }
jobs:
  backend:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: astral-sh/setup-uv@v7
      - uses: actions/setup-node@v7
        with: { node-version: 24, cache: npm, cache-dependency-path: frontend/package-lock.json }
      - run: uv sync --frozen && uv run pytest
      - name: API schema and generated types are up to date
        run: |
          uv run tvhub openapi
          cd frontend && npm ci && npm run gen:api && cd ..
          git diff --exit-code frontend/openapi.json frontend/src/lib/api.gen.ts
  frontend:
    runs-on: ubuntu-latest
    defaults: { run: { working-directory: frontend } }
    steps:
      - uses: actions/checkout@v7
      - uses: actions/setup-node@v7
        with: { node-version: 24, cache: npm, cache-dependency-path: frontend/package-lock.json }
      - run: npm ci
      - run: npm run check
      - run: npm test
```

- [ ] **Step 2: Prove the drift check locally.** Run `uv run tvhub openapi && (cd frontend && npm run gen:api) && git diff --exit-code frontend/openapi.json frontend/src/lib/api.gen.ts`: exit 0. Temporarily add a field to `Health`, rerun: exit 1. Revert the field.
- [ ] **Step 3: Commit** `ci: run checks and API drift check on PRs (#210)`. After pushing the branch and opening the PR, confirm both `check` jobs are green with `gh pr checks --watch`.

---

### Task 9: Runtime acceptance

- [ ] **Step 1:** Start the backend locally against the Sandbox: `uv run tvhub --sandbox serve` (host/port from `config.toml`).
- [ ] **Step 2:** Build the debug APK (`cd frontend && npm run build && npx cap sync android && cd android && ./gradlew assembleDebug`), then `pwsh frontend/scripts/emulator.ps1 -Apk frontend/android/app/build/outputs/apk/debug/app-debug.apk -ServerUrl http://10.0.2.2:<port>`.
- [ ] **Step 3:** In the emulator, open the Diary (rewatch marker only on rewatch entries), Now Playing (attach button behaviour for a manual session), Playlists (list and one detail), a film page (liked heart, my entry), and Recommendations. Each screen loads with no error banner, and the backend log shows no 500s.
- [ ] **Step 4:** Report results on the PR.
