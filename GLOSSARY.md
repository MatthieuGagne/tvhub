# tvhub

A personal hub that controls the TV, keeps a film library, diary and playlists in step with Letterboxd, and recommends what to watch.

## Language

**Live database**:
The database the app, the phone and every command use by default: Turso when it is configured, otherwise the local database file.
_Avoid_: prod, production, real database, remote database

**Sandbox**:
A separate local database file for trying commands without touching the **Live database**; it is never synced anywhere.
_Avoid_: local database, test database, scratch database
