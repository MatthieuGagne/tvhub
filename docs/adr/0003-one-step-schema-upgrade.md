# One schema upgrade step, not a migration chain

`SCHEMA` in `src/tvhub/db.py` is the whole current schema and `SCHEMA_VERSION` its number. `db.py` keeps exactly one upgrade step, from `SCHEMA_VERSION - 1`; a database further behind raises `MigrationError` and is upgraded with an older release or recreated (#195). tvhub has one user and a handful of databases (the **Live database** and its replica file, the **Sandbox**), and each is upgraded on its next connect, so a chain of past migrations was code that never ran again.

## Consequences

- A schema change edits `SCHEMA`, bumps `SCHEMA_VERSION`, and replaces the previous upgrade step with the new one.
- Every database must be connected once between two schema changes, or it falls two versions behind.
