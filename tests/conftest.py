import pytest

from tvhub.config import SECRET_ENV_VARS


@pytest.fixture(autouse=True)
def _no_secrets_from_shell(monkeypatch: pytest.MonkeyPatch) -> None:
    """A developer's exported tokens must never reach a test: they would change results and leak in failure diffs."""
    for name in SECRET_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
