from pathlib import Path

import pytest

from tvhub import identity, library, wiring
from tvhub.config import Config, TursoConfig

TURSO = TursoConfig(url="libsql://nowhere.invalid", auth_token="unused")


def test_live_database_is_db_path_with_turso(tmp_path: Path) -> None:
    config = Config(db_path=tmp_path / "tvhub.db", turso=TURSO)
    target = wiring.database(config, sandbox=False)
    assert (target.path, target.turso, target.sandbox) == (tmp_path / "tvhub.db", TURSO, False)


@pytest.mark.parametrize("turso", [None, TURSO])
def test_sandbox_is_a_separate_file_never_synced(tmp_path: Path, turso: TursoConfig | None) -> None:
    config = Config(db_path=tmp_path / "tvhub.db", turso=turso)
    target = wiring.database(config, sandbox=True)
    assert (target.path, target.turso, target.sandbox) == (tmp_path / "tvhub.sandbox.db", None, True)


def test_sandbox_connect_creates_a_migrated_file_and_commits(tmp_path: Path) -> None:
    target = wiring.database(Config(db_path=tmp_path / "tvhub.db"), sandbox=True)
    with target.connect() as conn:
        film_id = identity.find_or_create(conn, title="Heat", year=1995)
    with target.connect() as conn:
        assert library.get_film(conn, film_id)["title"] == "Heat"
    assert not (tmp_path / "tvhub.db").exists()


def test_sandbox_sync_refuses_writes_but_reports_status(tmp_path: Path) -> None:
    from tvhub.errors import SandboxNotSynced

    config = Config(db_path=tmp_path / "tvhub.db", letterboxd_sync=True)
    live = wiring.hub(config, sandbox=False)
    sandbox = wiring.hub(config, sandbox=True)
    assert live.sync.enabled and not live.sync.sandbox
    assert sandbox.sync.sandbox
    assert sandbox.sync.status()["enabled"] is False
    with pytest.raises(SandboxNotSynced):
        sandbox.sync.run()
    with pytest.raises(SandboxNotSynced):
        sandbox.sync.backfill_ids()


def test_hub_uses_the_chosen_target_and_roku_mode(tmp_path: Path) -> None:
    config = Config(db_path=tmp_path / "tvhub.db", roku_mode="remote")
    hub = wiring.hub(config, sandbox=True)
    assert hub.database == wiring.database(config, sandbox=True)
    assert hub.remote is True
