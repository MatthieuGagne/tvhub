# CLI commands call wiring directly

Each CLI command calls `wiring` itself (`wiring.database(config, sandbox=args.sandbox)`, `wiring.hub(...)`, `wiring.tmdb(config)`), so the choice between the **Live database** and the **Sandbox** is visible in the command that makes it. Before #205, four helpers each decided which database a command used, and they disagreed: with Turso configured, `tvhub log` wrote the Live database while `tvhub diary list` read the local file (#181).

## Considered Options

- **A per-command helper such as `_connect(config, args)` or `_target(config, args)`.** Simplify reviews keep suggesting it to remove the repeated call. Rejected: the repetition is the point; the helper is what hid the database choice before #205.
