# A concept's module owns its tables' SQL

A concept with rules of its own (a recorded watch, film identity, diary sync state, play sessions, playlists, exclusions) gets one module that owns both its rules and the SQL for its tables, as `identity.py`, `syncstate.py` and `reco/artifacts.py` already do. `library.py` keeps the SQL of concepts that have no module yet and shrinks as each gets one (#259, #260, #261). SQL lives only in an owning module, `library.py` or `db.py`; `tests/test_sql_ownership.py` lists the modules that still break this.

## Considered Options

- **All SQL in one place**, splitting `library.py` into a package by concept, with concept modules holding rules only. Rejected: the invariants that kept breaking (one playing **Play session**, dense **Playlist** positions, which **Films** are excluded) sat half in SQL helpers and half in their callers; two modules per concept would keep them split.
- **Leave the mix undocumented.** Rejected: each architecture review flagged the SQL in `identity.py` and `syncstate.py` as a leak.
