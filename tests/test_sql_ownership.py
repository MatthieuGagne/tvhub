"""SQL lives only in a concept's owning module, `library.py` or `db.py` (ADR 0005)."""

import ast
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1] / "src" / "tvhub"

# Modules allowed to run SQL: the shared layers, and concepts that own their tables.
OWNERS = {
    "db.py", "diary_entry.py", "library.py", "identity.py", "idempotency.py", "offers.py", "play_session.py", "syncstate.py",
    "reco/artifacts.py",
}

# Modules that still run SQL they don't own, each with what removes it. Moving the SQL out fails
# test_known_strays_still_run_sql until the entry is deleted here.
KNOWN_STRAYS = {
    "core.py": "device lookup; belongs beside library.upsert_device (no issue)",
    "recommend.py": "#255, #261: shown exclusions",
    "reco/build.py": "#257: artifact reads own their joins",
    "reco/labels.py": "#257",
    "reco/neighbors.py": "#257",
}

SQL_CALLS = {"execute", "executemany", "executescript"}


def modules_running_sql() -> set[str]:
    found = set()
    for path in PACKAGE.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        if any(
            isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in SQL_CALLS
            for node in ast.walk(tree)
        ):
            found.add(path.relative_to(PACKAGE).as_posix())
    return found


def test_only_owning_modules_run_sql() -> None:
    strays = modules_running_sql() - OWNERS - set(KNOWN_STRAYS)
    assert not strays, f"SQL outside its owning module (ADR 0005): {sorted(strays)}"


def test_known_strays_still_run_sql() -> None:
    fixed = set(KNOWN_STRAYS) - modules_running_sql()
    assert not fixed, f"no SQL left in {sorted(fixed)}: delete them from KNOWN_STRAYS"
