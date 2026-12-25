"""`tvhub diary|playlist|seen|unseen` against a local database file."""

import sqlite3
from pathlib import Path

import pytest

from tvhub import db, library
from tvhub.cli import main


@pytest.fixture
def cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Run the CLI on a config whose [turso] points nowhere: only --db local may touch the file."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TURSO_AUTH_TOKEN", "unused")
    db_path = tmp_path / "t.db"
    config = tmp_path / "config.toml"
    config.write_text(
        f'db_path = "{db_path.as_posix()}"\n[turso]\nurl = "libsql://nowhere.invalid"\n', encoding="utf-8"
    )
    conn = db.connect(db_path)
    with conn:
        heat = library.find_or_create_film(conn, title="Heat", year=1995)
        alien = library.find_or_create_film(conn, title="Alien", year=1979)
    conn.close()

    def run(*argv: str) -> None:
        main(["--config", str(config), *argv])

    def query(sql: str, *params: object) -> list[sqlite3.Row]:
        c = db.connect(db_path)
        try:
            with c:
                return c.execute(sql, params).fetchall()
        finally:
            c.close()

    return run, query, heat, alien


def test_diary_add_then_edit_keeps_unchanged_fields(cli, capsys) -> None:
    run, query, heat, _ = cli
    run("diary", "add", str(heat), "--date", "2026-12-01", "--rating", "4", "--review", "great", "--tags", "a,b",
        "--like")
    entry_id = query("SELECT id FROM diary_entry")[0]["id"]
    run("diary", "edit", str(entry_id), "--rating", "3.5", "--yes")
    row = query("SELECT * FROM diary_entry WHERE id = ?", entry_id)[0]
    assert (row["rating"], row["review_text"], row["tags"], row["liked"], row["watched_date"]) == (
        3.5, "great", "a,b", 1, "2026-12-01"
    )
    run("diary", "edit", str(entry_id), "--clear-review", "--unlike", "--tags", "", "--yes")
    row = query("SELECT * FROM diary_entry WHERE id = ?", entry_id)[0]
    assert (row["review_text"], row["liked"], row["tags"], row["rating"]) == (None, 0, None, 3.5)


def test_diary_edit_of_synced_entry_becomes_dirty(cli) -> None:
    run, query, heat, _ = cli
    run("diary", "add", str(heat))
    entry_id = query("SELECT id FROM diary_entry")[0]["id"]
    query("UPDATE diary_entry SET lb_sync_state = 'synced' WHERE id = ?", entry_id)
    run("diary", "--db", "local", "edit", str(entry_id), "--review", "new", "--yes")
    assert query("SELECT lb_sync_state FROM diary_entry")[0]["lb_sync_state"] == "dirty"


@pytest.mark.parametrize("argv", [
    ("diary", "edit", "1", "--rating", "3"),
    ("diary", "delete", "1"),
    ("unseen", "1"),
    ("playlist", "delete", "1"),
    ("playlist", "remove", "1", "1"),
])
def test_destructive_commands_refuse_without_yes(cli, capsys, argv) -> None:
    run, query, heat, _ = cli
    run("diary", "add", str(heat))
    before = query("SELECT * FROM diary_entry")[0]["lb_sync_state"]
    with pytest.raises(SystemExit):
        run(*argv)
    assert "--yes" in capsys.readouterr().err
    assert query("SELECT lb_sync_state FROM diary_entry")[0]["lb_sync_state"] == before


def test_diary_delete_marks_entry_deleted(cli) -> None:
    run, query, heat, _ = cli
    run("diary", "add", str(heat))
    run("diary", "delete", "1", "--yes")
    assert query("SELECT lb_sync_state FROM diary_entry")[0]["lb_sync_state"] == "deleted"


def test_prod_without_turso_section_is_an_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    monkeypatch.chdir(tmp_path)
    config = tmp_path / "config.toml"
    config.write_text(f'db_path = "{(tmp_path / "t.db").as_posix()}"\n', encoding="utf-8")
    with pytest.raises(SystemExit):
        main(["--config", str(config), "diary", "list", "--db", "prod"])
    assert "[turso]" in capsys.readouterr().err
    assert not (tmp_path / "t.db").exists()


def test_playlist_lifecycle_by_name(cli, capsys) -> None:
    run, query, heat, alien = cli
    run("playlist", "create", "Halloween", "--remove-when-watched")
    run("playlist", "add", "halloween", str(heat), str(alien), "--note", "scary")
    run("playlist", "move", "Halloween", str(alien), "--position", "0")
    run("playlist", "note", "Halloween", str(heat), "--clear")
    capsys.readouterr()
    run("playlist", "show", "Halloween")
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "Halloween"
    assert "Alien (1979)" in out[1] and "scary" in out[1]
    assert "Heat (1995)" in out[2] and "scary" not in out[2]
    pid = query("SELECT id, remove_when_watched FROM playlist WHERE name = 'Halloween'")[0]
    assert pid["remove_when_watched"] == 1
    run("playlist", "remove", "Halloween", str(alien), "--yes")
    run("playlist", "rename", str(pid["id"]), "Spooky")
    assert [r["film_id"] for r in query("SELECT film_id FROM playlist_entry WHERE playlist_id = ?", pid["id"])] == [
        heat
    ]
    run("playlist", "delete", str(pid["id"]), "--yes")
    assert query("SELECT * FROM playlist WHERE id = ?", pid["id"]) == []


def test_seen_and_unseen(cli, capsys) -> None:
    run, query, heat, _ = cli
    run("seen", str(heat))
    assert query("SELECT source FROM seen_film")[0]["source"] == "manual"
    run("unseen", str(heat), "--yes")
    run("unseen", str(heat), "--yes")
    assert query("SELECT * FROM seen_film") == []
    assert capsys.readouterr().out.splitlines()[-1].endswith("was not marked seen")
