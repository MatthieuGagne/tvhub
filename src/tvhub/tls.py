"""One TLS context shared by every HTTP client, so the CA bundle loads once per process."""

import functools
import os
import ssl

import certifi


@functools.cache
def default_ssl_context() -> ssl.SSLContext:
    """The context httpx builds for ``verify=True``, loaded once instead of per client.

    Mirrors httpx: ``SSL_CERT_FILE`` then ``SSL_CERT_DIR`` override the bundled certifi store.
    """
    if cafile := os.environ.get("SSL_CERT_FILE"):
        return ssl.create_default_context(cafile=cafile)
    if capath := os.environ.get("SSL_CERT_DIR"):
        return ssl.create_default_context(capath=capath)
    return ssl.create_default_context(cafile=certifi.where())
