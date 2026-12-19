# tvhub v0.4.0 — Hands-on UI/UX Review

**Reviewer stance:** independent, phone-first, opinionated. Judged as a real Android user on the emulator, not as a code review. No source files were read.

**Device / method:** Android emulator `emulator-5554`, 320×640 px @ 160 dpi (small-phone viewport), Android WebView app. Driven with taps, swipes, long-press, system Back, edge-swipe, keyboard/IME, font scale 1.3, landscape, and a brief Wi-Fi + mobile-data outage. Screenshots are in `.ux-review/` next to this report. Sensitive server/token/TV-address values were redacted from any screenshots kept for the report.

**One-line verdict:** The app has a solid visual seed and useful features, but its navigation is a **tab-switching web page**, not an Android app: system Back exits from deep screens, edge-swipe does nothing, primary navigation scrolls away, and opening a film teleports you to another tab without a way back. The single biggest quality jump is not cosmetic — it is fixing the navigation model.

---

## 1. Navigation map

```mermaid
flowchart TD
  Launch([Launch app]) --> Lookup

  subgraph Shell["Top-level shell — 7 wrapping chips, scrolls away, no horizontal swipe"]
    Lookup["Lookup / film detail<br/>(also used as the single film surface)"]
    Playlists[Playlists]
    Recommended[Recommended]
    Diary[Diary]
    TOUTV[TOU.TV]
    NowPlaying[Now Playing]
    Remote[Remote]
  end

  Lookup -->|type + Find / IME Enter| Results[Search results list]
  Results -->|tap result| FilmDetail[Film detail in Lookup]
  FilmDetail -->|no back link| DeadEnd((Back exits app))

  Playlists -->|tap playlist card| PlaylistDetail[Playlist detail rendered inline]
  PlaylistDetail -->|tap "← Playlists" at top| Playlists
  PlaylistDetail -->|tap film| FilmDetail
  PlaylistDetail -->|⋮| PItemMenu[Inline menu: Add to playlist / Log rate / Remove]
  PlaylistDetail -->|system Back| Launcher[Android launcher]

  Recommended -->|⋮| RMenu[Inline menu: Add to playlist / Maybe later / Not interested]
  Recommended -->|"Seen: rate it"| LogForm[Inline log form — no Cancel]
  Diary -->|⋮| DMenus[Inline menu: Add to playlist / Log rate]
  Diary -->|tap matched entry| FilmDetail
  Diary -->|tap unmatched entry| NowPlaying

  TOUTV -->|Films / Séries| TOUResults[Catalog results — initials placeholders]
  TOUResults -->|tap any result| TVLaunch[[TV switches app + short top toast]]

  NowPlaying -->|"What's this?"| AttachForm[Inline "Which film" form — no explanation until opened]
  NowPlaying -->|"Finished: log it"| LogForm
  NowPlaying -->|Resume| TVLaunch
  NowPlaying -->|playback buttons| TVLaunch

  Remote -->|Home / app tile / D-pad| TVLaunch

  Gear[Header gear] --> Settings[Inline Settings panel under nav]
  Settings -->|gear does not close; no Close/Back| Settings
  Settings -->|switch top-level tab| Playlists

  Back((System Back / edge-swipe back)) -.->|system Back: from top-level, detail, form, Settings| Launcher
  Back -.->|edge-swipe: no effect in observed screens| Same[Stays on current screen]
```

**Reachability summary**

- **Reachable screens/states:** Lookup search + result list + film detail/actions; Playlists list + playlist detail + inline item menu; Recommended list + inline item menu + inline log form + Maybe later; Diary list + inline item menu + inline log form; TOU.TV Films/Séries + search + results + no-results; Now Playing + attach-film form; Remote + app grid; Settings inline panel.
- **No true modal/sheet screens exist.** Everything is rendered sequentially inside the current tab page. That is the root cause of most back/scroll/origin problems below.
- **No screen has a native Android AppBar.** The header (`tvhub`, TV status, gear) is ordinary page content that scrolls away.

### Navigation cost at a glance (observed)

| User goal | Minimum actions today | Navigation problem |
|---|---|---|
| Open a film in “À voir” from launch | Tap Playlists → swipe → tap À voir → tap film = **4 actions** | Then the user is in Lookup, Playlists state gone |
| Go back to the “À voir” position you came from | Tap Playlists → swipe → tap À voir = **3 actions** (plus re-finding scroll) | No history, no restored scroll; system Back exits app |
| System Back from a film opened from Diary/Playlist | **1 action: exits to Android launcher** | Destroys context; relaunch starts at Lookup |
| Return from a film detail to the search result list | Tap **Find** again (if query survived) and wait | No `← Results`; system Back exits |
| Switch tabs while scrolled deep (e.g. Remote app grid, Diary) | **~4–9 upward swipes** → tap tab | Nav is not persistent; no bottom nav, no swipe |
| Open Settings from a scrolled page | Scroll to top (up to ~7 swipes) → tap gear | Settings is inline, not a destination |
| Close Settings | Switch top-level tab | Gear does not toggle; no Close/Back |
| Reach TV Home from the app | Tap Remote → swipe → tap Home icon = **3 actions** | Controls also exist on Now Playing, split across tabs |
| Open “What's this?” on Now Playing | Tap cryptic label → discover it is an attach-film form | Purpose not discoverable; no Cancel/close until you find Cancel |

---

## 2. Navigation findings

Severity: **High** = breaks a primary task or forces restart; **Med** = routine friction/confusion; **Low** = polish.

### N1. System Back and edge-swipe back do not traverse app history — Back exits the app from every non-root state — HIGH

- **Screens:** Playlist detail, Lookup film detail, Settings, top-level tabs.
- **Evidence:** `42_back_from_playlist_detail.png` (launcher after Back from playlist detail), `65_back_from_lookup_result.png` (launcher after Back from Lookup result), `39_back_from_toplevel.png` (launcher after Back from Now Playing), `38_edgeswipe_back.png` and `99_edgeswipe_playlist_detail.png` (edge-swipe leaves the screen unchanged). `41_playlist_detail_before_back.png` shows the detail screen that Back abandoned.
- **Problem:** Android users use Back as the primary “up” action. Here it is a destructive screen-eject: from a 114-film playlist detail, a film detail, an open log form, or Settings, one Back press drops you to the launcher. The edge-swipe back gesture (enabled on the emulator) does nothing at all, including on an obvious child screen. The only working “back” is the page-level `← Playlists` text link, and it does not exist on most child states.
- **Concrete fix:** Implement a real history stack (WebView `history.pushState` or native router) and map Back in this order: dismiss keyboard → close menu/form/sheet → pop film detail → pop playlist detail → return to root tab → exit. Register a back handler so system Back and predictive-back gesture do the same thing; do not swallow edge swipes. Keep the page's scroll offset attached to each history entry.

### N2. The intended single film surface loses the user's origin, tab, and scroll position — HIGH

- **Screens:** Playlist detail → Lookup film detail; Diary → Lookup film detail; Recommended → Lookup.
- **Evidence:** `44_tap_playlist_item.png` (after tapping Antonio das Mortes in À voir, Lookup is selected and the search field literally contains `4`), `45_playlists_after_film.png` (tapping Playlists returns to the root list, not À voir), `64_diary_rated_tap.png` (tap The Addams Family in Diary → Lookup with query `1137`), `96_lookup_item_tap_after.png` (film detail in Lookup has no back control). `63_diary_item_body_tap.png` shows that an unmatched Fresh Meat entry instead jumps to Now Playing.
- **Problem:** Keeping one film-detail surface is a reasonable product decision, but *switching tabs* is the wrong navigation primitive for it. Tapping a title should feel like *opening* it, not *leaving* where you were. Today it teleports you into another top-level destination, writes an opaque internal id into the visible search box, changes the selected tab, and gives you no `← Back to À voir` / `← Back to Diary` / `← Back to Recommended`. Re-tapping Playlists resets to the root list. The user has to reconstruct a 3-step path to get back.
- **Concrete fix:** Keep the single Lookup detail component, but present it as a **pushed route** with an origin-aware app bar: `← À voir`, `← Diary`, `← Recommended`, or `← Results`. Store `{originTab, originScroll, originQuery}` in the history entry. System Back pops the detail and restores the exact origin list + scroll. If the user changes tabs while detail is open, the detail should be parented to the tab they switched to, not silently left as Lookup's state.

### N3. Lookup result → film detail has no “back to results” and reloads the page from scratch — HIGH

- **Screens:** Lookup result list → film detail.
- **Evidence:** `94_lookup_actions2.png` (multiple Jaws search results, scrolled deep), `95_lookup_item_tap.png` (after tapping The Spy Who Loved Me: page jumps to top, search box `jaws`, blank result area, Find button dimmed), `96_lookup_item_tap_after.png` (detail finally appears at top), `97_back_from_lookup_detail.png` (Back exits to launcher). `65_back_from_lookup_result.png` confirms Back from the detail path is not a history pop.
- **Problem:** Opening a result discards the entire result list and scroll position, shows an unexplained blank loading state for ~1–2 seconds even though metadata was just on screen, and then renders the detail at the top. There is no `← Results`, no “related results”, and Back exits. Recovering means tapping Find again and waiting for the network search again.
- **Concrete fix:** Cache the selected result's payload from the list and render detail instantly; keep the result-list history entry; add a pinned `← Results` control; system Back pops to the previous list scroll. Do not reset `scrollTop` when expanding a card.

### N4. Primary navigation is a 7-chip wrapping cloud that scrolls away, has no swipe, and consumes four rows on a phone — HIGH

- **Screens:** All seven top-level tabs.
- **Evidence:** `01_home.png` (7 pills wrap into 4 rows, occupying ~170 px before any content), `03_playlists_scrolled.png` and `25_toutv_scrolled.png` (header/nav completely offscreen while scrolling), `32_nowplaying_scrolled.png` (no way to switch tabs from lower content), `57_remote_scrolled.png` + `58_remote_apps.png` + `59_remote_bottom.png` (deep app grid; nav far offscreen), `37_swipe_left_nowplaying.png` (horizontal swipe on Now Playing does nothing).
- **Problem:** Seven peer destinations is too many, and the chosen control is wrong for a phone:
  1. It is not persistent. To go from the bottom of Diary or the Remote app grid to another tab, the user must scroll all the way back to the top — I counted 4–9 upward swipes depending on the list.
  2. It has no horizontal paging gesture. On Android, swiping between adjacent peer tabs is an expected gesture; it is absent, and the WebView gives no feedback that tabs are tap-only.
  3. It eats the prime first screenful. At 320 px wide, the user sees 4 rows of nav and only a sliver of content.
  4. Selected state exists (yellow fill), which is good, but it disappears when scrolled away.
- **Concrete fix (bold restructure):** Replace the 7-chip cloud with a fixed **bottom navigation bar of 4–5 destinations**:
  - **Home** — current TV card + last unfinished + recommendations preview.
  - **Search** — segmented `TMDB` / `TOU.TV` with one search field.
  - **Library** — `Playlists` / `Diary` segmented views.
  - **Remote** — D-pad + apps.
  - Keep **Now Playing** as a persistent mini-player/TV bar available from every screen (see N10), not a peer chip.
  - Move **Settings** behind the gear/app-bar overflow.
  Use a persistent top AppBar for `tvhub`, TV status pill, and settings. If bottom nav is not wanted, use a navigation drawer; either way, do not wrap seven peers into the content flow.

### N5. Playlist detail is an inline page with a scroll-away text link as its only exit — HIGH

- **Screens:** Playlists → playlist detail.
- **Evidence:** `77_playlist_detail3.png` (header/nav scrolled off; `← Playlists` is content at the top of the page), `78_playlist_item_menu.png` (long inline item menu pushes list), `41_playlist_detail_before_back.png`, `42_back_from_playlist_detail.png`.
- **Problem:** Playlist detail looks like a child screen but is rendered inside the same scrolling document. The only back affordance is a full-width text button that scrolls off after one or two swipes. On a 114-film list, if you realize you opened the wrong playlist after scrolling, you must scroll all the way to the top to find `← Playlists`; system Back exits the app. The page even lands at the preserved scroll offset from the parent list, so the top can already be clipped when it opens.
- **Concrete fix:** Give playlist detail its own pinned header: back arrow + playlist name + item count + overflow (`Rename`, `Sort`, `Delete`). Preserve the parent list's scroll position; system Back and the header arrow both return there. Reset child scroll to 0 on open.

### N6. Lookup's visible query is polluted with internal IDs, and search state is stale/confusing — MED

- **Screens:** Lookup after opening a film from Playlists/Diary/Recommended; Lookup search editing.
- **Evidence:** `05_film_detail.png` (query `4` for Antonio das Mortes), `64_diary_rated_tap.png` (query `1137`), `70_seen_rate_form.png` and `71_lookup_after_wait.png` (query `1142`, loading then The Family Man), `46_lookup_empty.png` / `47_lookup_query0.png` (after editing the query, the old film detail remains under the new text until Find is pressed; query `0` also ran).
- **Problem:** Internal lookup by ID is fine, but showing the raw ID in the user-facing search field makes the app look broken and destroys the user's previous search phrase. There is no label explaining “opened from À voir” or “opened from Diary”. Also, results/detail do not clear or mark stale while the query text is edited, so the screen can show a query that does not match the visible result. The tab name **Lookup** is also nonstandard for a search/detail surface; users do not know whether it is a search tool, a barcode-style lookup, or a film detail page.
- **Concrete fix:** Separate the visible query from the fetch key. When opening a film by ID, keep or clear the search field intentionally (prefer clearing it and showing a dedicated detail header with origin); never print the ID. Mark old results stale as soon as the field changes. Rename the tab **Search** (or **Find**) and keep film detail as a route, per N2.

### N7. Inline forms and menus have no Cancel/Close; Back exits the app — MED

- **Screens:** Recommended “Seen: rate it” form; Diary “Log / rate” form; playlist/Diary/Recommended item menus; Now Playing attach form (Cancel exists there, but other forms do not).
- **Evidence:** `72_seen_rate_actual.png` (form opens in place of the card), `73_seen_rate_form_bottom.png` (only Save to diary; no Cancel/X), `74_seen_rate_toggle.png` (tapping “Seen: rate it” again no longer closes it), `22_diary_lograte.png` + `23_diary_lograte_bottom.png` (same pattern in Diary), `78_playlist_item_menu.png` (inline menu with no title/close). `34_nowplaying_find_empty.png` shows the only form with a Cancel button.
- **Problem:** Accidentally opening a log form leaves no non-destructive exit. The only visible action is `Save to diary`. System Back exits the whole app; switching tabs loses the form and scroll. Inline menus also expand the page, shifting everything below and giving no scrim/close affordance.
- **Concrete fix:** Make every form/menu a bottom sheet or dedicated route with a visible close (`X`), Cancel, and title. Back closes the top sheet first. If the form has unsaved edits, confirm discard. Returning to the trigger should restore focus and position.

### N8. Settings is an inline panel with no way to close it; gear does not toggle; Back exits — MED

- **Screens:** Header gear → Settings.
- **Evidence:** `53_settings_redacted.png` (settings panel appears inline below the nav; form area redacted for privacy), `54_settings_on_playlists.png` (switching to Playlists dismisses it), `42_back_from_playlist_detail.png` (system Back exits the app generally), `40_relaunch_state.png` (relaunch resets to Lookup).
- **Problem:** Settings is a configuration form, not feed content, yet it is inserted into the main scroll directly under the chip grid, pushes/duplicates content, and cannot be closed with the gear, a Close button, or Back. It only disappears if you switch top-level tabs — which is not discoverable. From a scrolled page you must first scroll to top to reach the gear.
- **Concrete fix:** Make Settings a dedicated screen or full-height modal sheet launched from an AppBar gear, with a pinned Close/Back arrow. Remove it from the feed flow. Consider protecting the server/token section behind an “Advanced / TV setup” disclosure so it is not the first thing seen.

### N9. “What's this?” is a cryptic entry to an attach-film form; copy and validation overlap content — MED

- **Screens:** Now Playing → “What's this?”.
- **Evidence:** `31_nowplaying.png` / `32_nowplaying_scrolled.png` (button labelled “What's this?” with helper text “Attaching a film closes Fresh Meat as Didn't finish.” only visible after scrolling), `33_nowplaying_whatsthis.png` (expands to `Which film` + Find + Cancel), `34_nowplaying_find_empty.png` (empty Find shows a floating native validation bubble covering the “Last unfinished” row), `35_nowplaying_afterback.png` (bubble persists after keyboard dismisses).
- **Problem:** “What's this?” does not describe the action (matching a film to the live TV session). The explanation is below the button and the form is hidden until tapped. On submit-empty, a browser-style tooltip overlaps adjacent content and remains after Back hides the keyboard.
- **Concrete fix:** Rename to **“Match a film to this session”** or **“Attach film”**, show a one-line helper under the label, and render an inline error under the input instead of the native bubble. Keep Cancel; optionally offer “Not now”.

### N10. TV status card is a hidden navigation shortcut, duplicated across tabs, and its state flaps — MED

- **Screens:** Playlists/Recommended/Diary/TOU.TV/Remote/Now Playing top card.
- **Evidence:** `31_nowplaying.png` (“ICI TOU.TV — Open”), `45_playlists_after_film.png` (“ICI TOU.TV — Not playing” while the TV was open), `55_youtube_card_tap.png` (tapping the YouTube card on Playlists jumps to Now Playing), `102_remote_top_after_home.png` (“Fresh Meat — Not playing” after I pressed Home), `56_remote.png` / `31_nowplaying.png` (same card repeated).
- **Problem:** The card looks like status, but tapping anywhere on it is an invisible shortcut to Now Playing. That shortcut is not hinted at, and the destination repeats the same card above its controls. Status text disagrees across tabs within seconds (`Open` vs `Not playing`), so the user cannot trust whether the TV is actually playing. It also consumes 66 px at the top of every tab.
- **Concrete fix:** Make TV status a persistent, consistent **mini-player bar** owned by the app shell (click to expand controls in a sheet). Use one polling/state source so all tabs agree. Label the expand affordance (chevron/“Controls”). Do not make a whole content card an unlabeled jump.

### N11. State persistence is inconsistent between Back, Home, and relaunch — MED

- **Screens:** App launch, Playlists detail, inline menu.
- **Evidence:** `40_relaunch_state.png` (after Back to launcher and relaunch, app is at Lookup with empty query), `42_back_from_playlist_detail.png` (Back exits), `98_lookup_empty_validation.png` (after Home + relaunch, the exact playlist detail and open Seconds inline menu were restored).
- **Problem:** Pressing Home and returning preserves deep state (including an inline menu), while Back and relaunch wipe everything back to Lookup. Users cannot predict whether their place will survive. There is no saved tab/scroll/query state.
- **Concrete fix:** Persist the selected tab, per-tab scroll, search query, and open detail in `SavedStateHandle`/localStorage. System Back pops within that state; process death restores it. Ensure the same restore behavior for cold start and resumed task.

### N12. TOU.TV result tap has an immediate TV side effect and no preview/back affordance — MED

- **Screens:** TOU.TV Films/Séries list.
- **Evidence:** `24_toutv.png` (search + Refresh + list), `25_toutv_scrolled.png` (initials placeholders), `27_toutv_result_tap2.png` (tap Jerry Maguire silently launches on TV, toast appears at top `Opened on TOU.TV`), `28_toutv_series.png` (card changes to `ICI TOU.TV`), `29_toutv_noresults.png` (Séries tab says “No films found”), `30_toutv_refresh.png` (Search stays `zzz`, Refresh disabled/gray, no-results persists).
- **Problem:** A tap on a catalog row is an immediate, non-reversible (in-app) TV action. There is no detail/preview, no “Play on TV” confirmation, no loading state, and the only feedback is a toast that can be missed and does not offer Undo. In the Séries tab, empty results use the wrong noun (“No films found”), and Refresh does not clear the query or explain why the list remains empty. The initial-looking list rows show letter placeholders instead of posters.
- **Concrete fix:** Tap opens a bottom sheet/detail with title, year, genre, duration, Premium badge, and a primary **Play on TV** button; optionally offer “Play” long-press shortcut. Show an inline connecting/launched state and a persistent “Playing on TV” chip with Stop/Home. Use “No series found” in Séries, and make Refresh clear the query or disable it clearly. Replace initials with poster art or a styled gradient fallback.

### N13. Pull-to-refresh, long-press, and swipes between peers are all absent — LOW/MED

- **Screens:** Recommended, TOU.TV, all top-level tabs.
- **Evidence:** `66_pull_refresh_recommended.png` + `67_after_pull_refresh.png` (pull-down does nothing; timestamp remains 12:09:36), `68_longpress_recommendation.png` (long-press on a recommendation produces no menu), `37_swipe_left_nowplaying.png` (horizontal swipe does not change tab).
- **Problem:** Phone users expect pull-to-refresh on lists, long-press for item actions, and horizontal swipes between peer tabs. None are implemented; every state change is an explicit button in a particular scroll position. This compounds the “scroll back to the top” problem because Refresh also lives at the top.
- **Concrete fix:** Add pull-to-refresh to Recommended, TOU.TV, Diary, and Playlists; long-press a film row to open the same action sheet as `⋮`; implement a horizontal pager or at least clear swipe + selected indicator for peer destinations if you keep tabs. Keep explicit buttons as fallback.

### N14. Deep lists have no search, filter, sort, or jump; “Watchlist” empty state has no next step — MED/LOW

- **Screens:** Playlists detail (À voir 114 films), Diary (long, duplicate entries, dates not grouped), Watchlist detail.
- **Evidence:** `77_playlist_detail3.png`, `19_diary_more.png` (long chronological list, repeated 21 Jump Street entries), `100_watchlist_empty.png` (“No films in this playlist.” with no CTA).
- **Problem:** Finding a title in a 114-item playlist or in the diary requires blind scrolling. There is no count/group header (Diary dates are plain text), no filter by rating/liked/tag, and no search. The empty Watchlist tells the user nothing can be done there and offers no “Find films” action. This is navigation dead weight: the empty state ends the journey instead of routing the user to where films can be added.
- **Concrete fix:** Add a pinned playlist header with search/filter/sort, jump-to-letter or count; group Diary by month/date with sticky headers; add CTA buttons on Watchlist (`Go to Search`, `Browse Recommended`).

---

## 3. Other findings (visual, feedback, accessibility, device states)

### V1. Accessibility tree misses the primary navigation and labels — HIGH (a11y)

- **Screens:** Lookup/Playlists shell, Remote, log form.
- **Evidence:** `ui_lookup.xml` and `ui_playlists.xml` (`uiautomator dump`): the seven primary nav pills are **not present as nodes at all** — only a single unlabeled container view `[16,100][304,300]`. The Lookup `EditText` `[33,406][221,448]` has empty text and empty `content-desc` (placeholder is not a label). Remote controls are icon-only with no visible or accessible labels (`56_remote.png`, `57_remote_scrolled.png`); Like/Rewatch are tiny native checkboxes (`23_diary_lograte_bottom.png`).
- **Problem:** A screen-reader user cannot find or operate the main navigation from the accessibility tree, cannot identify the search field, and cannot understand the Remote icon buttons without guessing. Tap targets on the ellipsis are acceptable (~44×48 px per `ui_playlist_detail.xml`), but the semantic layer is missing.
- **Concrete fix:** Use real `<button>`/`<nav>`/`aria-current`, roles and labels for every nav item and icon (`Mute`, `Keyboard`, `Volume up`, `Home`, `Back`), label the search input, give checkboxes proper 48 dp targets, and test with TalkBack. Expose selected tab state.

### V2. Loading and latency feedback is too thin — MED

- **Screens:** Lookup, Recommended Refresh, TOU.TV search.
- **Evidence:** `70_seen_rate_form.png` and `95_lookup_item_tap.png` (blank area, only the button dims for ~1–2 s), `86_refresh_done.png` and `88_recommendations_rebuilt2.png` (“Building...” button stayed for 20+ s with no spinner, progress, cancel, or explanation; old list remains), `85_refresh_loading.png` (error clears, old content stays, button dims).
- **Problem:** Users cannot tell whether a tap registered, whether the app is working, or whether old content is stale. A 20+ second recommendation rebuild looks frozen.
- **Concrete fix:** Spinner/progress label and skeleton cards; show “Using previous list while rebuilding” with a cancel; optimistic detail open from cached data; announce loading/complete to accessibility services.

### V3. Offline state leaks raw technical detail and gives stale TV status — HIGH (but offline is secondary)

- **Screens:** Recommended after Wi-Fi + mobile data off.
- **Evidence:** `81_offline_redacted.png` (red error card with `Server unreachable. (Error: Unable to resolve host …)`; host text redacted here), error card pushes the Refresh button below the fold (scrolled view before deleting sensitive screenshot showed it under the error), `55_youtube_card_tap.png` vs offline view: TV still shows green **TV connected** while the phone has no network; after reconnect, the error remains until a manual Refresh.
- **Problem:** The message exposes an internal hostname and raw DNS error instead of a human explanation; the green TV status is stale/misleading; no one-tap Retry is visible above the fold; there is no automatic recovery.
- **Concrete fix:** Friendly copy (“You're offline. Showing saved recommendations.”), a Retry action inside the banner, hide host/stack details (log only), update TV status to a distinct “Unknown/Last checked …” state when offline, auto-retry when connectivity returns, and keep a cached read-only view.

### V4. Font scaling and text truncation — LOW/MED

- **Screens:** Lookup home and Now Playing at `font_scale=1.3`.
- **Evidence:** `89_font_scale_1_3.png` (header/nav still fit, but search placeholder is clipped to `Search films by t` and the TMDB footer wraps over many lines), `90_font_scale_nowplaying.png` (controls still fit; TV session text wraps cleanly).
- **Problem:** No catastrophic overflow, but the search placeholder loses meaning and footer/legal copy dominates at 1.3×. No layout adaptation for longer text.
- **Concrete fix:** Use shorter placeholder (`Search films`), allow input to flex, hide/collapse legal footer into an info screen, verify 1.3× and 2.0× with TalkBack.

### V5. Landscape works but is not designed — LOW

- **Screens:** Lookup/home in landscape.
- **Evidence:** `91_landscape.png` (640×320; 7 nav items wrap into two rows; only header, nav, and top of TV card are visible; rest below fold).
- **Problem:** Rotation does not crash, but it simply reflows the phone column; landscape wastes half the width and leaves almost no content. No master-detail or two-column layout.
- **Concrete fix:** In landscape, use a navigation rail + master-detail (playlist list left, playlist/film right), or at minimum a single-row scrollable tab bar and denser cards. Remember scroll position across rotation.

### V6. Keyboard/IME handling is inconsistent — LOW/MED

- **Screens:** Lookup search, Now Playing attach input.
- **Evidence:** `92_lookup_ime_enter.png` → `93_lookup_ime_results.png` (Enter submits; keyboard remains open and covers most results), `34_nowplaying_find_empty.png` (native validation tooltip overlaps “Last unfinished”), `35_nowplaying_afterback.png` (tooltip stays after Back hides keyboard).
- **Problem:** Enter search works (good), but no auto-dismiss/scroll-to-results; no clear (`X`) button in either search field; native validation bubble is browser-like and overlaps.
- **Concrete fix:** On submit via IME, dismiss keyboard or scroll first result into view; add clear button and search icon; use inline dark-themed errors; set `enterkeyhint="search"` / `"done"`.

### V7. Visual consistency and polish — MED/LOW

- **Screens:** Watchlist dropdown, log forms, film cards, playlist placeholders.
- **Evidence:** `08_watchlist_dropdown.png` (native white Material radio dropdown glaring against dark UI), `23_diary_lograte_bottom.png` (native white checkboxes), `34_nowplaying_find_empty.png` (browser validation bubble), `25_toutv_scrolled.png` (gray initials tiles instead of posters), `88_recommendations_rebuilt2.png` (“Building...” disabled mustard button).
- **Problem:** Two visual languages collide: a custom dark/yellow card UI and stock WebView controls. The native white dropdown is the single most jarring moment in the app. Poster-less rows look broken/unfinished.
- **Concrete fix:** Custom dark bottom-sheet picker, custom checkbox/toggle, styled inline validation, and a consistent poster fallback (gradient + title + year, not initials). See visual proposals below.

### V8. TV card status/controls are duplicated and split — LOW/MED

- **Evidence:** `31_nowplaying.png` (controls under TV card on Now Playing), `56_remote.png` + `57_remote_scrolled.png` (separate duplicate transport/system controls on Remote), `55_youtube_card_tap.png` (card as shortcut).
- **Problem:** Play/pause/rewind exist in two places with different layouts; volume/mute only on Remote. Users must remember where each control lives.
- **Concrete fix:** One canonical transport component (shared mini-player + expanded sheet); Remote keeps D-pad/apps and adds persistent volume; Now Playing keeps session logging.

---

## 4. Visual polish proposals (“make it look good”)

1. **Kill the chip cloud.** A fixed bottom nav (5 items) and a compact top AppBar would make the product look like a 2026 Android app instead of a Bootstrap admin panel. The yellow selected pill is a good accent; spend it on the primary action, not on wrapping navigation.
2. **Establish a 3-level type scale.** App title 20sp/600; card title 16sp/600; meta 13sp/500; helper 12sp/400. Remove the multiple competing greys (some text is near-white, some mid-grey, some green for services). Use one secondary token.
3. **One card system.** All cards should share radius (16 dp), surface (`#1B1B1B` on `#121212`), 1 px border, and 16 dp inner padding. Today the poster card, recommendation card, form card, and settings card each have slightly different density and borders.
4. **Film detail should be a cinematic hero, not a paragraph card.** Full-bleed poster/backdrop with a dark gradient, title + year + runtime, rating/service chips, one primary action row (`Watch on TV` where available, `Add to playlist`, `Log`), then synopsis/cast collapsed behind “More”. It will make Lookup feel like the product's centerpiece.
5. **Service labels as pills, not green text.** `Disney+`, `Crave`, `Apple TV` as small neutral pills with consistent branding; `Premium` as an amber pill. Avoid green text on black, which reads like a status/success indicator.
6. **Skeletons instead of blank space.** Grey rounded poster + text bars while loading; 200 ms fade in. The current blank-with-dimmed-button looks broken.
7. **Dark-theme all native controls.** No white dropdowns, no OS checkboxes, no browser validation bubbles. A single dark bottom-sheet picker and custom checkbox with 48 dp rows will remove the “web page” feel immediately.
8. **Bottom-sheet menus.** Replace inline expanding menus with a bottom sheet titled by the film (poster thumb + title), actions as 48–56 dp rows, destructive action in red, drag handle + scrim. It keeps scroll position, gives a close affordance, and looks native.
9. **Use posters productively.** In lists, 2:3 poster thumbnails at 64×96 dp with a consistent placeholder; in TOU.TV/Remote, stop using letters/dense logo tiles where art can be fetched, and use gradient + initials only as fallback.
10. **Motion with meaning.** Shared-axis slide (list → detail), fade-through for tab changes, 150–200 ms; respect reduce-motion. No animation should push scroll position.
11. **Empty states with a job.** Watchlist: poster outline + “Nothing saved yet” + primary `Find films` → Lookup and secondary `Browse Recommended`. TOU.TV no-results: clear query button + suggestion chips.
12. **A persistent Now Playing surface.** A 64 dp bar docked above bottom nav with poster, title, TV icon, play/pause, and chevron. It solves discoverability, status flapping, and tab-hopping in one visual element.
13. **Dark mode is already the default** — good — but define tokens for surface-1/2/3, border, text-primary/secondary/disabled, accent/success/warning/danger; remove ad-hoc colors.

---

## 5. Proposed new features

Each entry states the user problem, how it fits navigation, and effort (S/M/L).

| # | Feature | User problem it solves | Navigation fit | Effort |
|---|---|---|---|---|
| F1 | **Origin-aware film route** with `← À voir` / `← Diary` / `← Results` and saved scroll | “I opened a film and lost where I was.” | Film detail is still the single Lookup surface, pushed over the origin tab; system Back/edge-swipe pops it. | M |
| F2 | **Fixed bottom nav + persistent TV/Now Playing bar** | 7 chips scroll away; TV status/controls split across tabs. | 5 destinations; mini-player always reachable; expands to controls/logging sheet. | M |
| F3 | **Unified search center** (one field, `TMDB` / `TOU.TV` segments, recent searches, service filters) | Two separate search tabs (`Lookup`, `TOU.TV`) with different layouts and feedback. | Search becomes one bottom-nav destination; film detail pushed from either source; preserves query. | L |
| F4 | **Home / Up Next dashboard** | Launch drops into an empty search box; no clear “what now?” | First bottom-nav destination; current TV session, last unfinished, top recommendation, continue watching; one tap Resume. | L |
| F5 | **Quick-add bottom sheet + Undo toast** on long-press and `+` on cards | Adding a film requires opening detail, scrolling, using a dropdown + button. | Sheet opens over current screen, closes back to exact position; Undo snackbar above nav. | S |
| F6 | **Offline read-only cache + connectivity banner** | Raw DNS errors, stale green TV status, manual retry below fold. | Global banner below AppBar with Retry; cached tabs remain navigable; TV status becomes “Unknown”. | M |
| F7 | **Gesture remote + persistent volume** | D-pad + volume/mute require scrolling in Remote; transport duplicated. | Remote tab: swipe pad for D-pad, always-visible volume rocker at bottom, app grid below; mini-player remains above. | M |
| F8 | **Playlist search/filter/sort + progress** | 114-item playlists are blind scrolls; no way to find or sort. | Pinned header inside playlist detail; filter chips; results keep back to header; state saved. | M |
| F9 | **Saved search history / recent films** | Re-finding a title requires retyping; back destroys query. | Shown on empty Lookup/Search; one tap restores query + scroll. | S |
| F10 | **Android quick tile / widget for TV Home, Mute, Now Playing** | Reaching TV controls takes launching app → tab → scroll. | External entry points deep-link to Remote/Now Playing sheet; Back returns to launcher. | M |
| F11 | **Share-target “Send to tvhub”** from browser/YouTube | Saving a film found outside the app is manual. | Opens Add-to-playlist sheet over current context; Cancel returns cleanly. | M |
| F12 | **Guided first-use names** (“Lookup”, “What's this?”, “Seen: rate it”) | Feature labels do not describe actions. | Contextual one-time coach marks or inline helper text; never block navigation. | S |

---

## 6. Prioritized QoL improvements (navigation first)

Effort: **S** ≈ ≤1 day, **M** ≈ 2–5 days, **L** ≈ 1–2+ weeks.

| Priority | Improvement | Effort |
|---|---|---|
| 1 | Implement a real Back stack (system Back + predictive/edge-swipe) across tabs, details, menus, and forms; never exit from a child state. | M |
| 2 | When opening the single film surface from Playlists/Diary/Recommended, record origin + scroll and show a contextual back label; return to that exact place. | M |
| 3 | Replace the 7-chip wrapping nav with a fixed 5-item bottom nav; keep TV status/Now Playing as a persistent mini-player. | M |
| 4 | Fix Lookup detail: cache payload for instant open, add `← Results`, preserve result-list scroll, stop re-fetching on tap. | S/M |
| 5 | Stop writing internal IDs (`4`, `1137`, `1142`) into the visible search field; never let the field and visible result disagree. | S |
| 6 | Make Settings a dedicated screen/sheet with Close/Back; gear toggles; remove it from the content scroll. | S |
| 7 | Add Cancel/X to every inline form and bottom-sheet menus; system Back closes the topmost surface first; confirm discard when dirty. | S |
| 8 | Pin playlist detail header (back arrow + title + count); restore parent scroll and reset child scroll to top. | S |
| 9 | Persist selected tab, per-tab scroll, search query, and open detail across Back/Home/process death. | M |
| 10 | Rename `Lookup` → `Search`/`Find` and `What's this?` → `Match a film`; add origin/helper copy so destinations describe themselves. | S |
| 11 | Add horizontal swipe between peer tabs (or remove the expectation via a bottom nav) and make selected state accessible; do not trap edge-swipes. | S/M |
| 12 | TOU.TV result tap opens a preview/action sheet with `Play on TV`; show launched/playing state with Home/Stop instead of a fleeting toast. | S/M |
| 13 | Add pull-to-refresh and long-press item actions (mirror `⋮`); keep explicit Refresh buttons as fallback. | S |
| 14 | Add search/filter/sort to long playlists and month grouping + filter to Diary. | M |
| 15 | Add real empty-state CTAs (Watchlist → Search/Recommended; TOU.TV no-results → Clear query). | S |
| 16 | Replace raw offline DNS/hostname error with friendly caching/Retry banner and auto-recovery; mark TV status Unknown offline. | S |
| 17 | Add visible loading (spinner/skeleton/progress), especially Recommended rebuild and Lookup detail; allow cancel for long rebuilds. | S |
| 18 | Fix accessibility semantics: real nav buttons with `aria-current`, labelled search, labelled icon-only Remote buttons, 48 dp checkboxes, focus states. | M |
| 19 | Replace native white select/checkbox/validation with custom dark bottom-sheet picker, custom toggles, inline field errors. | M |
| 20 | Add clear (`X`) buttons to search inputs; dismiss keyboard or scroll results into view on IME submit. | S |
| 21 | Handle font scale 1.3–2.0 and landscape: shorten placeholder, hide legal footer behind info, add landscape master-detail/rail. | S/M |
| 22 | Replace TOU.TV initials and missing posters with poster art or styled gradient fallback; fix Séries “No films found” → “No series found”. | S |
| 23 | Unify duplicated transport controls across Now Playing/Remote; single source of truth for TV status. | M |
| 24 | Add “Undo” to destructive/undoable actions (remove from playlist, remove diary entry, maybe later) via bottom snackbar. | S |

---

## 7. Top 5 recommendations to do first

1. **Fix the Android Back contract everywhere.** System Back and edge-swipe must pop the current screen/sheet/form and restore the origin tab + scroll; only the root exits. This single change fixes the worst failures (N1, N2, N3, N5, N7, N8).
2. **Restructure navigation around a fixed bottom nav and a persistent Now Playing bar.** Remove the 7-chip cloud from page flow; make TV status/controls one consistent global element. This eliminates scroll-to-navigate and the hidden card shortcut (N4, N10).
3. **Turn the Lookup film surface into a pushed, origin-aware route.** Keep the single surface the user wants, but give it a contextual back (`← À voir`, `← Diary`, `← Results`), never expose internal IDs in the query, keep the result list alive, and render cached detail instantly (N2, N3, N6).
4. **Adopt modal/sheet discipline with explicit exit controls.** Settings becomes its own screen; log/attach forms and item menus get Close/Cancel; Back closes the top sheet first; no form traps the user with only Save (N7, N8, N9).
5. **Make the usability foundation visible: naming, feedback, and accessibility.** Rename cryptic labels, add loading/offline/empty-state actions, expose nav/labels to the accessibility tree; then layer the visual polish (custom dark controls, hero film detail, posters, bottom sheets).

---

## 8. Device state and cleanup

- **Font scale:** set to `1.3` for testing, then restored to `1.0` (verified `settings get system font_scale` = `1.0`).
- **Wi-Fi / mobile data:** disabled briefly for the offline test, then both re-enabled. Verified `wifi_on=1`, `mobile_data=1`, and the connectivity dump showed both WIFI and MOBILE connected.
- **Rotation:** temporarily locked to landscape (`user_rotation=1`, `accelerometer_rotation=0`), then restored (`accelerometer_rotation=1`, `user_rotation=0`).
- **TV:** only reversible actions were performed. Opening a TOU.TV title launched ICI TOU.TV on the TV; I later pressed Home via the Remote screen. No TV system settings were changed and **no voice/volume button was pressed**, so TV volume was left untouched.
- **App data:** never cleared, reinstalled, or reconfigured. The saved token/backend URL/settings were never edited; sensitive screenshots were removed or redacted.
- **Left app on:** Remote tab (TV Home was pressed). TV card reports no TOU.TV session as open.
