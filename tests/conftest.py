import os
from pathlib import Path

import pytest

from tvhub.config import SECRET_ENV_VARS


@pytest.fixture(autouse=True)
def _no_real_secrets(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Real tokens, exported or in the repo's .env, must never reach a test: they would change results and leak in failure diffs (#246)."""
    for name in {*SECRET_ENV_VARS, "DEEPSEEK_API_KEY", *(n for n in os.environ if n.startswith("TVHUB_"))}:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("tvhub.deepseek.DOTENV", tmp_path / "no-secrets.env")
