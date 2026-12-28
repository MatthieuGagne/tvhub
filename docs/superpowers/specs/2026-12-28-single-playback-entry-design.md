# One way to start playback on the TV (#207)

## Problem

Starting a film takes five `Hub` methods (`play`, `ecp_action`, `post_launch`, `verify_launch`,
`record_launch_check`) plus the public `hub.remote` flag. Every caller re-assembles their order and
the remote/direct branch:

- `api.py` play route: branches on `hub.remote` and schedules post-launch and verification itself.
- `cli/play.py`: never branches, so in remote mode it presses keys and records a failed check for a
  launch it skipped (#201).
- `frontend/src/lib/launch.ts`: a port of `playback.py` that re-declares its timing constants.

TOU.TV and YouTube use two more return conventions: `launch_toutv` returns a dict that may carry
`action`, and `launch_youtube` returns a `plan` the route has to `pop()`. Neither creates a session.

## Decisions

- One entry point, `Hub.start(target)`, for films, TOU.TV and YouTube.
- TOU.TV **films** create a session and get a launch check, like films. TOU.TV series and YouTube go
  through the same entry point but create no session.
- The phone keeps its own launch loop (wait for the channel, press the post-launch key, verify),
  because the cloud backend cannot reach the TV. The backend sends every timing value inside the
  action, so `launch.ts` declares none of them.
- Rejected: a server-defined step list interpreted by the phone. It would put the step order in one
  place, but adds an interpreter and version drift between the backend and app releases.

## Interface

```python
FilmTarget(film_id: int, service_id: str, kind: PlanKind)
TouTvTarget(kind: TouTvKind, slug: str)
YouTubeTarget(video_id: str)
LaunchTarget = FilmTarget | TouTvTarget | YouTubeTarget

@dataclass
class Launch:
    plan: Plan
    session_id: int | None              # None for TOU.TV series and YouTube
    action: EcpAction | None            # remote mode only: what the phone sends to the TV
    finish: Callable[[], bool | None] | None  # local mode only; never serialized

Hub.start(target: LaunchTarget) -> Launch
```

- **Local mode:** `start` launches the channel on the in-process Roku, creates the session (if any)
  and returns `finish`. `finish` waits for the channel, presses the post-launch key and, when there is
  a session, verifies the launch and records the check. It returns `ok` (or `None` with no session).
- **Remote mode:** `start` creates the session (if any) and returns `action`; it sends nothing to the
  TV and `finish` is `None`.
- `EcpAction` gains timing fields: `verify_delay_s`, `channel_timeout_s`, `channel_poll_s`,
  `player_poll_s`, in addition to `post_launch.{key, settle_s, attempts, retry_s}`. The constants in
  `playback.py` are the single source. When there is no session, the action omits verification:
  `verify_delay_s` is null.
- Public `Hub` surface afterwards: `start`, `record_launch_check`. Deleted: `Hub.play`,
  `Hub.ecp_action`, `Hub.post_launch`, `Hub.verify_launch`, `Hub.launch_toutv`,
  `Hub.launch_youtube`. Nothing outside `core.py` and `playback.py` reads `remote` for playback.
- `Playback` owns target resolution (film plan, TOU.TV slug lookup, YouTube plan) so all three build
  a `Plan` through one path.

## Callers

- **API:** `POST /api/films/{id}/play`, `POST /api/toutv/titles/{kind}/{slug}/launch` and
  `POST /api/youtube/videos/{id}/launch` each call `hub.start`, add `finish` to `BackgroundTasks`
  when it is set, and return `{plan, session_id, action}`. The response shape is the same on all three.
- **CLI:** `tvhub play` calls `hub.start(FilmTarget(...))`. Local mode: calls `finish()` and prints
  `playing ✓` or `did not start`. Remote mode: prints a one-line message that the phone controls the
  TV (and the session id). It never sends keys or records a check (#201).
- **Phone:** `tv.ts` uses one `runLaunch(res)`: run `res.action` if present, then, when
  `res.session_id` is set, verify with the action's timings and POST `/launch-check`. `launch.ts`
  drops `VERIFY_DELAY_MS`, `POLL_MS`, `CHANNEL_TIMEOUT_MS` and `PLAYER_POLL_MS`; the only remaining
  copies are the one-release fallbacks described under Compatibility.

## Errors

Unchanged in kind: unknown film or TOU.TV title → `NotFound`; unsubscribed service, missing channel
id or no usable link → `Conflict`; empty video id → `ValueError`. They are raised by `start` before
anything is sent to the TV or written. Roku failures inside `finish` are logged and recorded as a
failed check, as today. On the phone, a Roku error during the post-launch key still only warns.

## Compatibility

The backend and the phone deploy separately. The new action fields are additive. The phone keeps
fallback defaults equal to today's values for one release (in `runLaunch`, used when a field is
absent), so an old backend still works. The
TOU.TV and YouTube responses change shape (`slug`/`kind`/`video_id` → `plan`, `session_id`), so the
frontend change ships in the same PR as the backend change.

## Testing

- `tests/fake_roku.py` drives local-mode `start` for each target: launch params, post-launch key,
  session created or not, launch check recorded.
- Remote mode: `start` returns the action with timings, sends nothing to the fake Roku, and creates
  the session for films and TOU.TV films only.
- New CLI tests for `tvhub play` in both modes, including the #201 regression: no key and no check
  in remote mode.
- Frontend: existing `launch.ts` tests are moved to read timings from the action, plus a `runLaunch`
  test for the no-session case.
- Runtime check: `pwsh frontend/scripts/emulator.ps1 -Apk <debug apk>`, then start a film, a
  TOU.TV film and a YouTube video and confirm the launch check lands for the film.

## Out of scope

Changes to the post-launch rules themselves (`resolver.rule_for`), and the reco v3 files.
