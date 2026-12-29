import ssl

import httpx
import pytest

from tvhub import tls
from tvhub.justwatch import JustWatch
from tvhub.tmdb import Tmdb


def _ssl_context(client: httpx.Client) -> ssl.SSLContext:
    return client._transport._pool._ssl_context


@pytest.fixture
def _clean_cert_env(monkeypatch: pytest.MonkeyPatch):
    for name in ("SSL_CERT_FILE", "SSL_CERT_DIR"):
        monkeypatch.delenv(name, raising=False)
    tls.default_ssl_context.cache_clear()
    yield
    tls.default_ssl_context.cache_clear()


def test_default_context_verifies_certificates() -> None:
    ctx = tls.default_ssl_context()
    assert ctx.verify_mode == ssl.CERT_REQUIRED
    assert ctx.check_hostname is True


def test_default_context_is_built_once_per_process() -> None:
    assert tls.default_ssl_context() is tls.default_ssl_context()


def test_provider_clients_share_the_default_context() -> None:
    default = tls.default_ssl_context()
    assert _ssl_context(Tmdb(None)._http) is default
    assert _ssl_context(JustWatch()._client) is default


def test_injected_transport_skips_loading_the_context(_clean_cert_env) -> None:
    assert tls.client_verify(httpx.MockTransport(lambda r: httpx.Response(200))) is True
    assert tls.default_ssl_context.cache_info().currsize == 0


def test_ssl_cert_file_overrides_the_bundled_store(
    monkeypatch: pytest.MonkeyPatch, tmp_path, _clean_cert_env,
) -> None:
    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "no-such-bundle.pem"))
    with pytest.raises(FileNotFoundError):
        tls.default_ssl_context()


def test_ssl_cert_dir_overrides_the_bundled_store(
    monkeypatch: pytest.MonkeyPatch, tmp_path, _clean_cert_env,
) -> None:
    monkeypatch.setenv("SSL_CERT_DIR", str(tmp_path))
    assert tls.default_ssl_context().cert_store_stats()["x509_ca"] == 0
