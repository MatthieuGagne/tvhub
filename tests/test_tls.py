import ssl

import pytest

from tvhub import tls


@pytest.fixture(autouse=True)
def _fresh_context(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    monkeypatch.delenv("SSL_CERT_DIR", raising=False)
    tls.default_ssl_context.cache_clear()
    yield
    tls.default_ssl_context.cache_clear()


def test_default_context_verifies_certificates() -> None:
    ctx = tls.default_ssl_context()
    assert ctx.verify_mode == ssl.CERT_REQUIRED
    assert ctx.check_hostname is True


def test_default_context_is_built_once_per_process() -> None:
    assert tls.default_ssl_context() is tls.default_ssl_context()


def test_ssl_cert_file_overrides_the_bundled_store(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "no-such-bundle.pem"))
    with pytest.raises(FileNotFoundError):
        tls.default_ssl_context()


def test_ssl_cert_dir_overrides_the_bundled_store(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    monkeypatch.setenv("SSL_CERT_DIR", str(tmp_path))
    assert tls.default_ssl_context().cert_store_stats()["x509_ca"] == 0
