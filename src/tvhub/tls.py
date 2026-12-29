"""One TLS context shared by every HTTP client, so the CA bundle loads once per process."""

import functools
import ssl

import httpx


@functools.cache
def default_ssl_context() -> ssl.SSLContext:
    """The context httpx builds for ``verify=True``, loaded once instead of per client."""
    return httpx.create_ssl_context()


def client_verify(transport: httpx.BaseTransport | None) -> ssl.SSLContext | bool:
    """The shared context, or plain ``True`` when an injected transport makes it unused."""
    return True if transport is not None else default_ssl_context()
