# Issue drafts from the UX review (android-v0.4.0)

13 new issues and 3 comments on existing issues. `[D1]`–`[D13]` are cross-references that get replaced with real issue numbers when filed. The review was run on the emulator on 2026-12-19.

---

## D1. Android Back and swipe-back should follow app history instead of exiting
Labels: `bug`

System Back and the swipe-back gesture exit to the launcher from every screen, including playlist detail, a film in Lookup, Settings and an open log form. The swipe-back gesture does nothing on child screens. The only working way back is the `← Playlists` link.

State also survives inconsistently. Pressing Home and returning restores everything, even an open item menu. Pressing Back and relaunching resets the app to an empty Lookup.

**Expected:** Back closes the topmost thing, in this order: keyboard → menu/form → film → playlist → the app's first tab → exit. Swipe-back does the same. The selected tab, each tab's scroll position, and the search query are saved, and restored the same way after Home, after Back, and after the app is killed.

**Fix direction:** keep a history stack in the WebView (`history.pushState`, with scroll position saved in each entry), and register an Android back handler that pops it, including predictive back.

The navigation issues below depend on this one.

---

## D2. Lookup film: keep a link back to where it was opened from, and keep IDs out of the search box
Labels: `enhancement`

Lookup is the single film-detail screen (by design). Opening a film from Playlists, Diary or Recommended switches to the Lookup tab and has these problems:
- The search box shows the film's internal ID (`4`, `1137`, `1142`).
- There is no way back to the original list. Tapping Playlists again resets to the root list.
- Tapping a Lookup search result discards the result list. The screen jumps to the top, goes blank for 1–2 s, and re-fetches data the list already had.
- Editing the query leaves the old film on screen until Find is pressed.

**Expected:**
- Opening a film is a step in history (D1), labelled by its origin: `← À voir`, `← Diary`, `← Recommended`, `← Results`. Back returns to the exact list and scroll position.
- The search box keeps the user's own query and never shows IDs.
- The film appears immediately from the list's data and is refreshed in the background.
- Results are marked stale as soon as the query changes.

Depends on [D1].

---

## D3. Replace the 7-button wrapping tab bar with a fixed bottom navigation bar
Labels: `enhancement`

On a phone the 7 tab buttons wrap onto 4 rows (about 170 px before any content) and scroll away with the page. Switching tabs from deep in a list takes 4–9 swipes back to the top. Swiping sideways doesn't change tabs. The yellow selected state is lost once the buttons scroll off.

**Proposal:** a fixed bottom navigation bar with 4–5 destinations, a compact top bar (title, TV status, settings gear), and Settings moved out of the tabs. Rough grouping, to be decided in this issue:
- **Home**: what's on now, the last unfinished film, recommendations (see #29)
- **Search**: Lookup
- **TOU.TV**: stays its own tab until [D11] merges it into Search
- **Library**: Playlists and Diary
- **Remote**

Now Playing becomes the persistent bar ([D4]) instead of a tab.

Decided: TOU.TV stays its own tab until [D11] lands.

---

## D4. A Now Playing bar on every screen, with one consistent TV status
Labels: `enhancement`, `bug`

The TV card repeated at the top of most tabs is also a hidden shortcut: tapping it anywhere jumps to Now Playing, with no hint. Its status contradicts itself between tabs within seconds (`ICI TOU.TV — Open` on one tab, `— Not playing` on another). Play/pause/rewind are on both Now Playing and Remote with different layouts, and volume/mute are only on Remote.

**Expected:** a bar docked above the bottom navigation, with poster, title, a TV icon, play/pause and a chevron. Tapping it opens a panel with the full controls and session logging. All screens read the TV state from one source, so they always agree. Remote keeps the D-pad and apps.

Bug part (can be fixed on its own): tabs disagree about whether something is playing.

---

## D5. Settings as its own screen; every menu and form gets Close or Cancel
Labels: `enhancement`

- Settings opens inside the page, under the tab bar, and can't be closed: the gear doesn't toggle it, there's no Close button, and Back exits the app. The only way out is switching tabs.
- The "Seen: rate it" (Recommended) and "Log / rate" (Diary) forms only have `Save to diary`. Tapping the trigger again doesn't close them.
- The item `⋮` menus open inline, push the list down, and have no title or close control.

**Expected:** Settings is its own screen opened from the gear, with a back arrow. Forms and item menus become bottom sheets with a title, an `X` and Cancel; Back closes them first. Unsaved form edits ask for confirmation before being discarded.

---

## D6. Long playlists and the Diary: pinned header, search, sort and month grouping
Labels: `enhancement`

- In playlist detail, the only way out is the `← Playlists` link, which scrolls off after a swipe or two. Detail also opens at the parent list's scroll position, so the top can already be cut off.
- À voir has 114 films and no search, filter or sort.
- The Diary is one long list with plain-text dates and no grouping.

**Expected:**
- A pinned playlist header: back arrow, name, item count, and an overflow menu (Rename, Sort, Delete). Detail opens scrolled to the top, and going back restores the parent list's scroll position.
- A search field and sort options in the header.
- The Diary grouped by month, with sticky headers.

---

## D7. TOU.TV list: wrong "No films found" wording, initials instead of posters, a lasting "Playing on TV" state
Labels: `bug`, `enhancement`

- The Séries tab says "No films found" when a search has no results.
- After a search with no results, Refresh does nothing useful: it is greyed out, keeps the query, and leaves the empty result in place.
- Rows show letter placeholders instead of artwork.
- Tapping a row starts playback on the TV right away. That's intended, but the only feedback is a short toast.

**Expected:**
- "No series found" on the Séries tab. Refresh clears the query, or the no-results state offers a "Clear search" button.
- Poster art, or a styled gradient with the title as a fallback.
- After a tap, a "Playing on TV" state that stays visible, with Home/Stop controls (ties in with [D4]).

One-tap play stays; no confirmation step.

---

## D8. Clearer labels, empty screens with a next step, and search box improvements
Labels: `enhancement`

- "What's this?" on Now Playing doesn't say what it does: attach a film to the current TV session. Its explanation sits under the button and only shows after scrolling.
- "Lookup" is unclear as a tab name (rename it to Search, unless [D3] covers this).
- The empty Watchlist only says "No films in this playlist." and offers nothing to do next.
- Submitting the attach form empty shows a white browser validation bubble over other content, which stays after the keyboard closes.
- The search boxes have no clear (`X`) button. Pressing Enter in Lookup leaves the keyboard covering the results.

**Expected:**
- Rename the button to "Match a film", with a one-line explanation shown above the form.
- Errors appear in place under the field, in the dark theme.
- The empty Watchlist has buttons to `Find films` and `Browse Recommended`.
- Search boxes get a clear button and `enterkeyhint="search"`. Pressing Enter hides the keyboard or scrolls to the results.

---

## D9. Show loading progress instead of a blank area and a dimmed button
Labels: `enhancement`

- Opening a film in Lookup blanks the area for 1–2 s with only the Find button dimmed.
- Rebuilding Recommended showed "Building…" for over 20 s with no spinner, no progress and no explanation, while the old list stayed on screen with nothing saying it was stale.

**Expected:** a spinner or placeholder cards while loading. During a rebuild, show "Showing previous recommendations while rebuilding…" and how long it has been running. Don't blank content that is already known (see [D2]).

Related: #63, the stuck "Building…" state after an interrupted refresh.

---

## D10. Pull-to-refresh and long-press menus
Labels: `enhancement`

Pulling down on Recommended, TOU.TV, Diary and Playlists does nothing, and the Refresh button is at the top of the page. Long-pressing a film does nothing.

**Expected:** pull-to-refresh on those lists, and long-press on a film row opens the same menu as `⋮` (as a bottom sheet, see [D5]). The explicit buttons stay.

---

## D11. One search for TMDB and TOU.TV, with recent searches
Labels: `feature`

Lookup (TMDB) and TOU.TV are two separate tabs that work differently: different layouts, different loading feedback, and a separate Refresh. Finding a title again means retyping it.

**Proposal:**
- One search box with `All / TMDB / TOU.TV` segments, plus service filter chips.
- Recent searches shown while the box is empty; tapping one restores the query and the scroll position.
- Opening a result follows [D2].

Depends on [D3]. Related: #47.

---

## D12. Remote: a swipe pad and volume that is always visible
Labels: `feature`

Volume and mute can only be reached by scrolling down the Remote tab. Every D-pad move is a separate small button tap.

**Proposal:**
- A swipe area for the D-pad: swipe to move, tap for OK, long-press for Back. The buttons stay as an alternative.
- A volume rocker and mute pinned to the bottom of the Remote screen.
- The app grid below them.

---

## D13. "Share to tvhub": add a film from other apps
Labels: `feature`

Saving a film found outside the app (browser, Letterboxd, YouTube trailer) means retyping it in Lookup.

**Proposal:** register tvhub as an Android share target. Shared text or a URL is matched against TMDB, then a "Add to playlist" bottom sheet opens over the app. Cancel returns to the app that shared it.

Low priority.

---

# Comments on existing issues

## #33 TV error banners: remaining gaps (comment)
From the UX review: when the phone is offline, Recommended shows a red card reading `Server unreachable. (Error: Unable to resolve host …)`. It exposes the backend host and the raw DNS error, and pushes Refresh out of view. The TV card still shows a green "TV connected". After the connection comes back, the error stays until Refresh is tapped by hand.

Suggested:
- A friendly banner ("You're offline. Showing saved data.") with a Retry button, and technical details only in the log.
- The TV status changes to "Unknown, last checked …" while offline.
- Automatic retry when the connection returns.
- Previously loaded tabs stay readable.

## #29 Continue watching and the log prompt (comment)
From the UX review: the app currently opens on an empty Lookup box. Proposal: make this issue the **Home** tab of the new bottom navigation ([D3]). It would show the current TV session, the last unfinished film with a one-tap Resume, the top recommendation, and continue watching.

## #52 Add to playlist from Recommended cards (comment, widening scope)
From the UX review: adding a film currently means opening it, scrolling, and using a white system dropdown. Suggest widening this issue to every film card (Recommended, Diary, TOU.TV, search results). Add-to-playlist would be a bottom sheet over the current screen: no navigation, scroll position kept, Cancel to close. After adding, a snackbar with **Undo** appears. Removing a film from a playlist or the Diary should get the same Undo.
