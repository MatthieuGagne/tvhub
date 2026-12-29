"""CLAUDE.md "Decisions" lists every ADR in docs/adr/ by number and title, so every session sees them."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_claude_md_lists_every_adr() -> None:
    adrs = {
        f"{path.name[:4]} {path.read_text(encoding='utf-8').splitlines()[0].removeprefix('# ')}"
        for path in (ROOT / "docs" / "adr").glob("[0-9][0-9][0-9][0-9]-*.md")
    }
    section = (ROOT / "CLAUDE.md").read_text(encoding="utf-8").split("## Decisions", 1)[1].split("\n## ", 1)[0]
    listed = set(re.findall(r"^- (\d{4} .+)$", section, flags=re.MULTILINE))
    assert listed == adrs
