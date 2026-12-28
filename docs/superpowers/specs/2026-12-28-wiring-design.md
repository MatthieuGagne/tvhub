# One entry point that builds a configured tvhub (#205) — design

## Goal

One module decides which database and which providers a command gets. Every command takes the same
`--sandbox` flag; without it, every command uses the **Live database**. This also delivers #181: the
**Sandbox** is a separate file that never touches the file libsql syncs.

Terms are defined in `GLOSSARY.md`: **Live database** (what the app, the phone and every command use by
default: Turso when configured, otherwise `db_path`) and **Sandbox** (a separate local file, never synced).

## Context

Found by the architecture review of 2026-12-28. Today four rules pick the database:

- `make_target_hub` (`--db local|prod`, default `local`) on `diary`, `playlist`, `seen`, from #162;
- `make_hub`, which follows `[turso]`, on `play`, `log`, `close`, `prompt`, `jw`, `recommend`, `serve`;
- a `_connect` copied in `cli/films.py` and `cli/letterboxd.py`, plus `db.connect` in `cli/reco.py:49,71`;
- `Hub._db` (`core.py:191`), reached from outside by `cli/common.py:173` and 50 test sites.

With `[turso]` set, `db_path` is also libsql's replica file, so `--db local` writes into it (#181).
`make_hub`, the production wiring `serve` uses, has no test. Tests build `Hub(...)` by hand 53 times
(18 constructor parameters), and `Hub.__init__` silently builds real clients (`TouTv()`, `Pluto()`,
`Tmdb(None)`, `YouTube(None)`, `DeepSeekClient`, `FastEmbedder`) for any provider not passed.

## Decisions

| # | Decision |
|---|---|
| 1 | #205 absorbs #181; #181 closes when #205 ships. |
| 2 | One rule for every command: default = Live database; `--sandbox` opts into the Sandbox; `--yes` stays the guard on destructive changes. |
| 3 | The Sandbox is `<db_path stem>.sandbox<suffix>` next to `db_path` (`data/tvhub.db` → `data/tvhub.sandbox.db`), always a separate file, with or without `[turso]`. No config key. |
| 4 | `--sandbox` (boolean) replaces `--db local\|prod`. |
| 5 | The module hands out a wired Hub and a database target; the Hub takes the target instead of `db_path` + `turso`. |
| 6 | One internal seam; a shared `tests/conftest.py` fixture enters there; all 53 tests migrate; the Hub's hidden provider defaults are removed. |
| 7 | Every command takes `--sandbox`, including the `reco`/`recommend` wiring and `serve`. |
| 8 | The module is `src/tvhub/wiring.py` (approach A; alternatives `Hub.from_config` and `Config.open` rejected: they grow `core.py` or make `load_config` shallower). |

## Design

### `src/tvhub/wiring.py`

```mermaid
flowchart LR
  CFG["Config + --sandbox"] --> T["database target"]
  CFG --> P["providers(config)"]
  T --> B["build Hub (internal seam)"]
  P --> B
  B --> HUB[wired Hub]
  T --> CMD["films / letterboxd / reco commands"]
  FIX["tests/conftest.py: temp-file target + stub providers"] -.-> B
```

- **Database target**: a value holding a file path and Turso settings or none, with `connect()`: a context
  manager that opens (and migrates, via `db.connect`) a connection, commits or rolls back at the end of the
  block, and closes it.
  - Live database: `db_path` + `config.turso`.
  - Sandbox: the derived path, Turso always none. First use creates an empty migrated file (existing
    `db.connect` behaviour). The derivation can never equal `db_path`; an assertion states it.
- **Public entry**: given a `Config` and the sandbox choice, return the database target, or the wired Hub.
- **Internal seam**:
  1. providers from `Config`: Letterboxd, JustWatch, Roku (lazy factory; a missing `tv_ip` fails only when
     the TV is needed), TOU.TV, Pluto, TMDB, YouTube, DeepSeek, embedder;
  2. database target + providers + Hub settings (seeded services, recommendation config, Letterboxd sync
     on/off, Roku mode) → Hub. On the Sandbox, Letterboxd sync is always off, whatever the config says.
- Leaves `cli/common.py`: the seven `make_*` factories, `make_hub`, `make_target_hub`, `add_db_option`,
  `DbGroup`. Removed: `_connect` in `cli/films.py` and `cli/letterboxd.py`; direct `db.connect` in
  `cli/reco.py`.
- Unchanged: `config.load_config`, `db.connect`.

### Command line

| Today | After |
|---|---|
| `--db local\|prod` on `diary`, `playlist`, `seen`, default `local` | `--sandbox` on every command, before or after the command name at any depth; without it the Live database |
| `--db prod` without `[turso]` is an error | Gone; without Turso the Live database is `db_path` |
| `require_yes`: "destructive on the local/prod database" | Same guard; names "the Live database" or "the Sandbox" |
| Handlers call `make_hub` / `make_target_hub` / their own `_connect` | Handlers call `wiring` with `args.sandbox` |

- `letterboxd sync --sandbox` and `letterboxd backfill-ids --sandbox` refuse with a one-line error and make
  no `lbd` call. `letterboxd status --sandbox` works (read-only counts).
- `serve --sandbox` runs a local backend on the Sandbox. `serve` logs which database it uses at startup.
  Cloud Run's `CMD` has no flag, so it stays on the Live database.
- CLI help text is updated. No README mentions `--db`.

### Hub

- Constructor: database target, providers value, settings value, `now`, `sleep` (`now`/`sleep` stay
  injectable for tests). Replaces the 18 parameters.
- No hidden defaults: every provider is explicit, chosen in `wiring` or in the test fixture.
- The Hub's private connection method delegates to `target.connect()`; its internal call sites and the
  openers it passes to `Playback`, `Remote`, `LetterboxdSync`, `Neighbors`, `Similar` are unchanged.
- `RecommendationEngine` (out of scope, #187) receives `target.path` and `target.turso`, so `--sandbox`
  reaches it as the Sandbox path with no Turso.
- `Hub.db_path` and `Hub.turso` are removed. Outside reach-ins to `hub._db()` move to the database target:
  `cli/common.py:173` (`resolve_cli_ref`) and the tests (17 in `test_core.py`, 15 in `test_api.py`, 9 in
  `test_similar.py`, 6 in `test_lookup.py`, 3 in `test_cli.py`).

### Errors

- A new error for Letterboxd commands on the Sandbox, listed in `EXPECTED_ERRORS` (one line, exit 1).
- Missing `tv_ip` stays lazy, as today.

## Testing

New tests, each catching a bug the user would see:

| Test | Catches |
|---|---|
| With `[turso]` set, a `--sandbox` write lands in `data/tvhub.sandbox.db` and the file at `db_path` is byte-identical afterwards | #181 |
| `--sandbox` accepted before and after the command name, including nested commands (`playlist add`, `diary edit`) | flag silently ignored in one position |
| A Hub on the Sandbox has Letterboxd sync off with `letterboxd_sync = true` | Sandbox writes reaching Letterboxd |
| `letterboxd sync --sandbox` exits with one line and makes no `lbd` call | same, CLI side |
| Production wiring passes `country` to JustWatch and YouTube, rate limits to each client, `roku_mode` to the Hub | untested `make_hub` today |

Changed tests:

- the 53 hand-built Hubs and 50 `hub._db()` reach-ins move to the shared `tests/conftest.py` fixture
  (database target on a temp file + stub providers, entering at the internal seam);
- `tests/test_cli_manage.py` relied on "`--db` defaults to local": it uses `--sandbox`; tests of the old
  `--db` behaviour are deleted;
- `tests/test_seen_session.py:262` stops monkeypatching factories.

## Verification

- The changed and new backend test files.
- Runtime, read-only: `uv run tvhub --sandbox diary list` creates the empty Sandbox file;
  `uv run tvhub diary list` shows the real diary from Turso; `uv run tvhub serve --sandbox` starts and logs
  its database. No writes to the Live database during verification.

## Rollout

- No config change: the Sandbox path is derived; `data/` is already gitignored.
- The PR intentionally closes #181; the #181 backlog row is removed when #205 ships.

## Out of scope

- Seeding the Sandbox from the Live database.
- `recommend.py` and `reco/` internals (only the wiring lines in `cli/reco.py` and `cli/recommend.py`
  change).
- Recording a watch (#206) and the Letterboxd sync owner (#208).
