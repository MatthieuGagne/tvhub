# Updating the Android app

The app updates through [Obtainium](https://github.com/ImranR98/Obtainium). Obtainium watches this repo's `android-v*` GitHub Releases, compares each release tag with the installed app's version (`android-v0.4.2` matches `0.4.2`, #65), downloads `tvhub.apk` and opens Android's installer.

## Setup (once per phone)

1. Install Obtainium from its [releases](https://github.com/ImranR98/Obtainium/releases) (`app-arm64-v8a-release.apk` for a modern phone).
2. On the phone, open this link to add tvhub with its settings, then confirm the dialog:

   ```
   obtainium://app/%7B%22id%22%3A%22ca.matthieugagne.tvhub%22%2C%22url%22%3A%22https%3A%2F%2Fgithub.com%2FMatthieuGagne%2Ftvhub%22%2C%22author%22%3A%22MatthieuGagne%22%2C%22name%22%3A%22tvhub%22%2C%22additionalSettings%22%3A%22%7B%5C%22filterReleaseTitlesByRegEx%5C%22%3A%5C%22%5Eandroid-v%5C%22%2C%5C%22versionExtractionRegEx%5C%22%3A%5C%22%5C%5C%5C%5Cd%2B%5C%5C%5C%5C.%5C%5C%5C%5Cd%2B%5C%5C%5C%5C.%5C%5C%5C%5Cd%2B%5C%22%7D%22%7D
   ```

   Or add it by hand: **Add App**, URL `https://github.com/MatthieuGagne/tvhub`, then set:
   - **Filter release titles by regular expression**: `^android-v`, so a non-Android release is never offered.
   - **Version extraction regex**: `\d+\.\d+\.\d+`, so the tag `android-v0.4.2` reads as `0.4.2`, the installed app's version. Without it, an app installed outside Obtainium shows a false update to the release it already runs.
3. The first install asks you to allow Obtainium to install unknown apps; allow it.

If tvhub is already installed, Obtainium reads its version and only offers newer releases.

## Updating

Obtainium checks in the background and notifies when a new `android-v*` release is out; tap **Update** and confirm Android's installer. A sideloaded app can't install silently: Android always asks for that confirmation.

## Google developer verification

From 2027, a certified phone such as a Pixel only installs or updates apps from developers registered with Google. That covers tvhub and Obtainium; Obtainium's developers refuse to register. ADB installs are exempt. Turn on advanced flow once per phone (it has been available since August 2026, ahead of enforcement):

1. Settings → System → Developer options → **Apps from unverified developers** (French: *Applis de développeurs non validés*). Turn on **Allow apps from unverified developers** and confirm with the screen lock.
2. Answer the "is someone asking you to do this?" check, then **restart the phone**. This starts a one-time 24-hour wait.
3. After 24 hours, return to the same page and choose **indefinitely**. The 7-day option makes updates fail once it lapses.

Developer options can be turned off afterwards; the setting stays, but USB debugging goes off with them. Each tvhub or Obtainium install or update then shows an unverified-developer warning: tap **Install anyway**. If you turn the setting off, you have 10 minutes to turn it back on before the 24-hour wait applies again.

Without advanced flow, the alternative is a free [limited distribution account](https://developer.android.com/developer-verification/guides/limited-distribution) that registers `ca.matthieugagne.tvhub` for up to 50 invited devices. It doesn't cover Obtainium.

## Debug and emulator builds

Release APKs are signed with the release keystore; local debug builds use the debug key. Android refuses an update whose signature differs, so uninstall a debug build before installing a release (this clears the app's saved settings).
