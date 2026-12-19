# tvhub

- Backlog order lives in `docs/backlog.md`: pick work from the top, and update it when an issue is filed or closed.
- Run the app in the Android emulator with `pwsh frontend/scripts/emulator.ps1`: it installs the latest `android-v*` release APK, starts the `tvhub_test` AVD if needed, and injects the backend URL, app token (from gcloud `app-token`) and TV IP (`tv_ip` in `config.toml`) into the app over WebView DevTools, then checks both connections. Use it instead of setting up the app by hand. `-KeepToken` leaves the saved token untouched; `-Apk <path>` installs a local build (e.g. `frontend/android/app/build/outputs/apk/debug/app-debug.apk`) instead of the release.
