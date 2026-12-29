# Background work resumes from saved state

The backend runs on Cloud Run with `--cpu-throttling` and `--min-instances 0` to stay cheap, so work scheduled after a response can stall, or stop with the instance. Every background task (**Refill**, **Mood** refill, Letterboxd sync, launch verification) saves its progress, so a read can report it stalled once it is older than its timeout, and the next write that needs it, or a manual retry, starts it again. **Refills** already work this way (`REFRESH_TIMEOUT`); Letterboxd sync and launch verification don't yet (#118).

## Considered Options

- **`--no-cpu-throttling`.** Rejected: CPU is billed for the instance's whole life.
- **Cloud Tasks or a Cloud Run job for long work.** Rejected: another piece of infrastructure for a single-user app.

## Consequences

- `RecommendationEngine.latest()` marks stale batches failed during a GET; under ADR 0006 that moves to the next write (#255).
