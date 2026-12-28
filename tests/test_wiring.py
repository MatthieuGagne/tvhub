from pathlib import Path

import pytest

from tvhub import library, wiring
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
        film_id = library.find_or_create_film(conn, title="Heat", year=1995)
    with target.connect() as conn:
        assert library.get_film(conn, film_id)["title"] == "Heat"
    assert not (tmp_path / "tvhub.db").exists()
