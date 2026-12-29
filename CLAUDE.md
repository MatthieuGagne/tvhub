# tvhub

- Backlog order lives in `docs/backlog.md`: pick work from the top, and update it when an issue is filed or closed.
- Ticket work goes through the `ship` skill (`/ship <issue-number>`): design/spec → plan → build → simplify → review → PR, pausing for approval after design, build, simplify and review. Nothing is posted to GitHub between the ticket and the PR: no issues, comments or sub-issues.
- CLI commands call `wiring` directly (`wiring.database(config, sandbox=args.sandbox)`, `wiring.hub(...)`, `wiring.tmdb(config)`). Never wrap those calls in a per-command helper (`_connect`, `_target(config, args)`): #205 deleted that pattern because it hides which database a command uses. Simplify reviews keep suggesting it; skip that finding.
- Run the app in the Android emulator with `pwsh frontend/scripts/emulator.ps1`: it installs the latest `android-v*` release APK, starts the `tvhub_test` AVD if needed, and injects the backend URL, app token (from gcloud `app-token`) and TV IP (`tv_ip` in `config.toml`) into the app over WebView DevTools, then checks both connections. Use it instead of setting up the app by hand. `-KeepToken` leaves the saved token untouched; `-Apk <path>` installs a local build (e.g. `frontend/android/app/build/outputs/apk/debug/app-debug.apk`) instead of the release.

## Tests

- The backend suite runs in parallel by default (`addopts = "-n auto"` in `pyproject.toml`; #237). Keep tests worker-safe: use `tmp_path`, no shared fixed paths or cross-test ordering. Use `-n0` only to debug.
- Every HTTPS-capable `httpx.Client` in `src/tvhub` passes `verify=client_verify(transport)` from `tvhub.tls` (plain-HTTP clients such as Roku don't); one-shot `httpx.post` / `httpx.stream` calls pass `verify=default_ssl_context()`. A bare client reloads the CA bundle on every construction (~0.2 s on Windows), which made the suite slow before #237.
- Keep per-test setup cheap. If the suite slows down, check `pytest --durations` first; a process-wide resource such as the TLS context is loaded once per process, not rebuilt per test.
