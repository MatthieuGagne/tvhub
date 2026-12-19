# tvhub — Shared film card (#56)

## Problem

Lookup, Playlists, Recommended, Diary and TOU.TV each render a film differently:
poster size, year format, separators, availability, ratings and actions all differ
(full inventory in #56). Separately, Recommended keeps showing a film after
"Not seen" / "Not interested", and a "Not seen" film appears twice (main list and
Maybe later).

## Scope

In scope:
- One shared `FilmCard` component used by all five tabs.
- A unified action model: tap opens the film screen; a shared ⋯ menu.
- Remove from playlist (new API endpoint).
- Recommended hides items that already have feedback.

Out of scope:
- Supplying missing posters/years for Playlists, Diary, TOU.TV — #58. Those cards
  show the initials fallback until then.
- TOU.TV tap-to-film-screen and ⋯ menu — TOU.TV titles have no film id; tracked on #47.
- The playlist panel wrapping its entries (card inside a card).

## FilmCard

Two variants of one component.

| | compact | detailed |
|---|---|---|
| Used by | Lookup, Playlists, Diary, TOU.TV | Recommended |
| Poster width | 48px | 96px |

Layout, both variants:
- Poster at 2:3 on the left. No poster: a block of the same size showing the title's
  initials (first letter of the first two words, uppercase; one letter for one-word titles).
- Line 1: **Title** followed by `(year)` in muted text. No year: nothing after the title.
- Line 2: metadata line — the tab's items joined with ` · `. Empty: line omitted.
- Availability badge on the right: green with the service names joined by ` · ` when
  available; muted "Not on your services" when the list is empty; absent when the tab
  does not know availability. No coloured card border.
- ⋯ menu button on the right when the tab passes menu items.
- Detailed only: a body area below (free content) and a row of visible action buttons.

Inputs:
- `title`, `year` (optional), `posterUrl` (optional)
- `meta`: list of strings for the metadata line
- `availability`: list of service names, or null for "unknown — no badge"
- `variant`: compact | detailed
- `tag` (optional chip text, e.g. TOU.TV Premium)
- `onclick`: tap action for the whole card
- `menu`: list of `{label, action}`; empty or absent means no ⋯ button
- body and actions content (detailed only)

The card is a single tap target. The ⋯ button and visible action buttons do not
trigger the card's tap.

## Per tab

| Tab | Variant | Tap | meta | Availability | ⋯ menu | Extra |
|---|---|---|---|---|---|---|
| Lookup | compact | open film screen | `✓ Seen`, `★ n`, `♥` when applicable | yes | Add to playlist, Log / rate | — |
| Playlists | compact | open film screen | — | none | Add to playlist, Log / rate, Remove from playlist | — |
| Diary | compact | open film screen | watch date, `★ n`, `rewatch` | none | Add to playlist, Log / rate | review and tags below |
| Recommended | detailed | open film screen | `n% match`, source label | yes | Add to playlist, Maybe later, Not interested | reason paragraph; visible "Seen: rate it" button |
| TOU.TV | compact | launch on TV (unchanged) | genre, runtime (`·` replaces `\|`) | none | none | Premium tag chip |

Behaviour changes:
- Playlists tap no longer plays; Play lives on the film screen.
- Diary: the whole card opens the film, not only the title.
- Recommended: "Open" button removed (tap the card). "Not seen" is renamed
  "Maybe later"; it keeps its meaning (hidden 30 days, listed under Maybe later).
- "Add to playlist" from any card covers #52.
- "Log / rate" opens the existing log form; on Recommended "Seen: rate it" keeps its
  current feedback semantics.

## Recommended feedback fix

The current batch's item list excludes items that have feedback. After "Seen",
"Maybe later" or "Not interested" the card disappears from the main list on reload;
"Maybe later" items appear only under Maybe later.

## Remove from playlist

New endpoint `DELETE /api/playlists/{playlist_id}/films/{film_id}`:
- Removes the film from the playlist and closes the gap in positions.
- 404 when the playlist does not exist or the film is not in it.
- The Playlists tab reloads the playlist after removal.

## Cleanup

Delete the per-tab card styles this replaces (`.result`, `.entry`, `.film-row`,
and their tab-local equivalents). The film screen is not converted and keeps
`.film` / `.poster-placeholder`.

## Log any film

New endpoint `POST /api/films/{film_id}/log` (same body as session logging):
creates a diary entry (origin app, synced to Letterboxd like other entries), marks
the film seen, 404 for an unknown film. Backs the "Log / rate" menu item. Lookup
results resolve a film id first, the same way tapping a result does.

## Testing

- FilmCard component tests: initials fallback, year omitted when absent,
  availability null vs empty vs present, ⋯ click does not trigger tap.
- Backend: recommendations exclude items with feedback; delete-from-playlist
  success, missing playlist, film not in playlist, positions renumbered.
- Runtime: all five tabs checked at phone width in the Android app and on the PC.
