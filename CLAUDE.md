# tvhub

- Backlog order lives in `docs/backlog.md`: pick work from the top, and update it when an issue is filed or closed.
- Ticket work goes through the `ship` skill (`/ship <issue-number>`): design/spec → plan → build → simplify → review → PR, pausing for approval after design, build, simplify and review. Nothing is posted to GitHub between the ticket and the PR: no issues, comments or sub-issues. This holds when a session starts as a brainstorm: switch to `ship` (and its worktree) before the first edit (#184).
- CLI commands call `wiring` directly (`wiring.database(config, sandbox=args.sandbox)`, `wiring.hub(...)`, `wiring.tmdb(config)`). Never wrap those calls in a per-command helper (`_connect`, `_target(config, args)`); simplify reviews keep suggesting it, skip that finding (ADR 0002).
- Run the app in the Android emulator with `pwsh frontend/scripts/emulator.ps1`: it installs the latest `android-v*` release APK, starts the `tvhub_test` AVD if needed, and injects the backend URL, app token (from gcloud `app-token`) and TV IP (`tv_ip` in `config.toml`) into the app over WebView DevTools, then checks both connections. Use it instead of setting up the app by hand. `-KeepToken` leaves the saved token untouched; `-Apk <path>` installs a local build (e.g. `frontend/android/app/build/outputs/apk/debug/app-debug.apk`) instead of the release.
- `pwsh frontend/scripts/wake-tv.ps1` wakes the owner's Roku TV from this PC; `emulator.ps1` always calls it, and it leaves a TV that is already on alone. Workers may run it only when a check needs the TV, and must say so in their report.

## Design rules

Domain terms come from `GLOSSARY.md`.

- Reads don't change user state: a GET route or read-only command may fill caches (TMDB metadata, offers, film rows a lookup creates), never sessions, diary, playlists, recommendations or settings (ADR 0006). `tests/test_get_routes_read_only.py` checks every GET route; its `KNOWN_WRITERS` lists the one left (#255).
- A concept's rules and its tables' SQL live in the module that owns it (`identity.py`, `syncstate.py`, `play_session.py` are the pattern; ADR 0005): callers ask for an outcome ("record a watch", "start a session") and never chain its SQL steps themselves. SQL lives only there, in `library.py` or in `db.py`; `tests/test_sql_ownership.py` checks it (#260, #261).
- A rule written a second time is extracted before merge: title matching, row → `LogRequest`, the error tables and plan choice each drifted once copied (#256, #262, #213, #264). A rule both the app and the backend need belongs to the side that acts on it; the other side's copy gets a test that the two agree (ADR 0007).
- Modules hand each other typed values (dataclasses, pydantic models), not `sqlite3.Row` or dicts (#249, #255).
- A background task saves its progress so a stalled one can be seen and restarted; Cloud Run throttles CPU after the response (ADR 0008).

## Decisions (`docs/adr/`)

Before a design, read the ADRs whose title touches the change. To go against one, write a new ADR that replaces it and add its title here; don't work around it.

- 0001 Hub is the one object routes and commands call
- 0002 CLI commands call wiring directly
- 0003 One schema upgrade step, not a migration chain
- 0004 The backend's schemas are the contract with the app
- 0005 A concept's module owns its tables' SQL
- 0006 Reads don't change user state
- 0007 The side that acts owns the rule
- 0008 Background work resumes from saved state

## Tests

- The backend suite runs in parallel by default (`addopts = "-n auto"` in `pyproject.toml`; #237). Keep tests worker-safe: use `tmp_path`, no shared fixed paths or cross-test ordering. Use `-n0` only to debug.
- Every HTTPS-capable `httpx.Client` in `src/tvhub` passes `verify=client_verify(transport)` from `tvhub.tls` (plain-HTTP clients such as Roku don't); one-shot `httpx.post` / `httpx.stream` calls pass `verify=default_ssl_context()`. A bare client reloads the CA bundle on every construction (~0.2 s on Windows), which made the suite slow before #237.
- Keep per-test setup cheap. If the suite slows down, check `pytest --durations` first; a process-wide resource such as the TLS context is loaded once per process, not rebuilt per test.
