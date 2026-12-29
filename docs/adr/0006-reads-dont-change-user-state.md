# Reads don't change user state

GET routes and read-only commands may fill caches (TMDB metadata and misses, **Offers**, embeddings, the **Film** rows a lookup creates) but never change user state: **Play sessions**, **Diary entries**, **Playlists**, **Recommendation sets**, **Exclusions**, devices and **Services**. A change happens on the write that causes it. `tests/test_get_routes_read_only.py` checks every GET route.

## Consequences

- **Continue watching** is trimmed when a **Play session** closes as unfinished, not when it is read (#259).
- The answer that empties a **Recommendation set** surfaces the next one, or starts a **Refill** when the **Pool** is too small; a **Mood**'s refill surfaces its first set when it finishes (#255).
- A read reports stalled background work without marking it failed (ADR 0008).

## Considered Options

- **Change state on read**, as `GET /api/sessions/current` and `GET /api/recommendations` did. Rejected: every poll, retry or second phone changes state, and concurrent reads race to make the same change.
- **An explicit "next set" POST from the app.** Rejected: the app would have to remember a call that the answer emptying the set already implies.
