"""`tvhub diary|playlist|seen|unseen` against a local database file."""

import sqlite3
from pathlib import Path

import pytest

from tvhub import db, identity, library, wiring
from tvhub.cli import main
from tvhub.letterboxd import Letterboxd


@pytest.fixture
def cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Run the CLI on the Sandbox, with [turso] pointing nowhere: only the Sandbox file may be touched."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TURSO_AUTH_TOKEN", "unused")
    sandbox = tmp_path / "t.sandbox.db"
    config = tmp_path / "config.toml"
    config.write_text(
        f'db_path = "{(tmp_path / "t.db").as_posix()}"\n[turso]\nurl = "libsql://nowhere.invalid"\n',
        encoding="utf-8",
    )
    conn = db.connect(sandbox)
    with conn:
        heat = identity.find_or_create(conn, title="Heat", year=1995)
        alien = identity.find_or_create(conn, title="Alien", year=1979)
    conn.close()

    def run(*argv: str) -> None:
        main(["--config", str(config), "--sandbox", *argv])

    def query(sql: str, *params: object) -> list[sqlite3.Row]:
        c = db.connect(sandbox)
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
    run("diary", "edit", str(entry_id), "--review", "new", "--yes")
    assert query("SELECT lb_sync_state FROM diary_entry")[0]["lb_sync_state"] == "dirty"


def test_diary_add_on_an_existing_film_refuses_without_edit_or_rewatch(cli) -> None:
    run, query, heat, _ = cli
    run("diary", "add", str(heat), "--rating", "4.5", "--review", "keep")
    with pytest.raises(SystemExit, match="already has a diary entry"):
        run("diary", "add", str(heat), "--rating", "3.0")
    assert len(query("SELECT * FROM diary_entry")) == 1


def test_diary_add_rewatch_merges_untouched_fields(cli) -> None:
    run, query, heat, _ = cli
    run("diary", "add", str(heat), "--date", "2020-01-01", "--rating", "4.5", "--review", "keep", "--tags", "a,b", "--like")
    run("diary", "add", str(heat), "--rewatch", "--rating", "4.0")
    row = query("SELECT * FROM diary_entry")[0]
    assert (row["rating"], row["review_text"], row["tags"], row["liked"], row["rewatch"]) == (4.0, "keep", "a,b", 1, 1)
    assert len(query("SELECT * FROM diary_entry")) == 1


def test_diary_add_rewatch_on_a_never_logged_film_inserts(cli) -> None:
    run, query, _, alien = cli
    run("diary", "add", str(alien), "--rewatch", "--rating", "4.0")
    row = query("SELECT * FROM diary_entry WHERE film_id = ?", alien)[0]
    assert (row["rating"], row["rewatch"]) == (4.0, 1)


def test_diary_add_edit_rejects_out_of_range_rating(cli, capsys) -> None:
    run, query, heat, _ = cli
    run("diary", "add", str(heat), "--rating", "4.5", "--review", "keep")
    with pytest.raises(SystemExit):
        run("diary", "add", str(heat), "--edit", "--rating", "6.0")
    assert "error" in capsys.readouterr().err
    row = query("SELECT * FROM diary_entry")[0]
    assert (row["rating"], row["review_text"]) == (4.5, "keep")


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


def test_diary_add_syncs_inline_when_enabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    called: list[list[str]] = []

    def run(args: list[str]) -> str:
        called.append(args)
        if args[0] == "log":
            return '{"logEntry": {"id": "lb-1"}}'
        return ""

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(wiring, "letterboxd", lambda config: Letterboxd(run))
    config = tmp_path / "config.toml"
    config.write_text(
        f'db_path = "{(tmp_path / "t.db").as_posix()}"\n[letterboxd]\nsync = true\n', encoding="utf-8"
    )
    conn = db.connect(tmp_path / "t.db")
    with conn:
        heat = identity.find_or_create(conn, title="Heat", year=1995, letterboxd_slug="heat")
    conn.close()
    main(["--config", str(config), "diary", "add", str(heat)])
    assert any(args[0] == "log" for args in called)
    assert "synced" in capsys.readouterr().out
    conn = db.connect(tmp_path / "t.db")
    state = conn.execute("SELECT lb_sync_state FROM diary_entry").fetchone()[0]
    conn.close()
    assert state == "synced"


def test_diary_add_on_sandbox_stays_quiet_with_sync_enabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    monkeypatch.chdir(tmp_path)
    config = tmp_path / "config.toml"
    config.write_text(
        f'db_path = "{(tmp_path / "t.db").as_posix()}"\nlbd = "lbd-must-not-run"\n[letterboxd]\nsync = true\n',
        encoding="utf-8",
    )
    conn = db.connect(tmp_path / "t.sandbox.db")
    with conn:
        heat = identity.find_or_create(conn, title="Heat", year=1995)
    conn.close()
    main(["--config", str(config), "--sandbox", "diary", "add", str(heat)])
    captured = capsys.readouterr()
    assert "pending" in captured.out
    assert "lbd-must-not-run" not in captured.err


def test_diary_delete_marks_entry_deleted(cli) -> None:
    run, query, heat, _ = cli
    run("diary", "add", str(heat))
    run("diary", "delete", "1", "--yes")
    assert query("SELECT lb_sync_state FROM diary_entry")[0]["lb_sync_state"] == "deleted"


def test_sandbox_writes_leave_the_live_replica_file_untouched(cli, tmp_path: Path) -> None:
    run, query, heat, _ = cli
    live = tmp_path / "t.db"
    live.write_bytes(b"libsql replica")  # stands in for the file libsql syncs with Turso
    run("diary", "add", str(heat))
    run("playlist", "create", "Later")
    assert live.read_bytes() == b"libsql replica"
    assert len(query("SELECT * FROM diary_entry")) == 1


def _plain_config(tmp_path: Path) -> Path:
    config = tmp_path / "config.toml"
    config.write_text(f'db_path = "{(tmp_path / "t.db").as_posix()}"\n', encoding="utf-8")
    return config


def _count(path: Path, sql: str) -> int:
    conn = db.connect(path)
    try:
        return conn.execute(sql).fetchone()[0]
    finally:
        conn.close()


@pytest.mark.parametrize(("argv", "check"), [
    (("--sandbox", "diary", "add", "{heat}"), "SELECT COUNT(*) FROM diary_entry"),
    (("diary", "--sandbox", "add", "{heat}"), "SELECT COUNT(*) FROM diary_entry"),
    (("diary", "add", "{heat}", "--sandbox"), "SELECT COUNT(*) FROM diary_entry"),
    (("playlist", "create", "Later", "--sandbox"), "SELECT COUNT(*) FROM playlist WHERE name = 'Later'"),
    (("seen", "{heat}", "--sandbox"), "SELECT COUNT(*) FROM seen_film"),
])
def test_sandbox_flag_works_in_any_position(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, argv, check) -> None:
    monkeypatch.chdir(tmp_path)
    sandbox = tmp_path / "t.sandbox.db"
    conn = db.connect(sandbox)
    with conn:
        heat = identity.find_or_create(conn, title="Heat", year=1995)
    conn.close()
    main(["--config", str(_plain_config(tmp_path)), *(a.format(heat=heat) for a in argv)])
    assert _count(sandbox, check) == 1
    assert not (tmp_path / "t.db").exists()


def test_without_sandbox_commands_use_the_live_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    live = tmp_path / "t.db"
    conn = db.connect(live)
    with conn:
        heat = identity.find_or_create(conn, title="Heat", year=1995)
    conn.close()
    main(["--config", str(_plain_config(tmp_path)), "diary", "add", str(heat)])
    assert _count(live, "SELECT COUNT(*) FROM diary_entry") == 1
    assert not (tmp_path / "t.sandbox.db").exists()


@pytest.mark.parametrize("command", ["sync", "backfill-ids"])
def test_letterboxd_commands_refuse_the_sandbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys, command) -> None:
    monkeypatch.chdir(tmp_path)
    config = tmp_path / "config.toml"
    config.write_text(
        f'db_path = "{(tmp_path / "t.db").as_posix()}"\nlbd = "lbd-must-not-run"\n', encoding="utf-8"
    )
    with pytest.raises(SystemExit) as exc:
        main(["--config", str(config), "letterboxd", command, "--sandbox"])
    assert exc.value.code == 1
    err = capsys.readouterr().err
    assert err.startswith("error: ") and "Sandbox" in err
    assert "lbd-must-not-run" not in err


def test_letterboxd_status_reads_the_sandbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    monkeypatch.chdir(tmp_path)
    main(["--config", str(_plain_config(tmp_path)), "letterboxd", "status", "--sandbox"])
    assert (tmp_path / "t.sandbox.db").exists()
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
