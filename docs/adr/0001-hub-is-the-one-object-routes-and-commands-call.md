# Hub is the one object routes and commands call

`Hub` (`src/tvhub/core.py`) is built by `wiring` and is the only object the HTTP routes and CLI commands call. Many of its methods are one-line forwards to the modules that own the behaviour (`Playback`, `Remote`, `RecommendationEngine`, `Sync`, `Similar`). That is deliberate: Hub gives every route, every command and every test one place to inject providers and the clock, and keeps provider construction out of the routes. Behaviour belongs in the owning modules; a Hub method that does more than forward and type its result is a candidate to move.

## Considered Options

- **Routes and commands call the owning modules directly; Hub keeps only wiring.** Proposed by both architecture reviews of 2026-12-28. Rejected: each of the ~58 route call sites, and every CLI command, would then need to know which module owns the call and how that module is built, so deleting the forwards spreads that knowledge instead of removing it.
