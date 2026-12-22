import time

from tvhub.ratelimit import RateLimiter


def test_limiter_enforces_min_interval():
    limiter = RateLimiter(rps=5.0)  # 0.2 s interval
    start = time.monotonic()
    for _ in range(3):
        limiter.acquire()
    elapsed = time.monotonic() - start
    assert elapsed >= 0.4  # 3 calls -> 2 gaps of >= 0.2 s


def test_zero_rps_is_unbounded():
    limiter = RateLimiter(0.0)
    start = time.monotonic()
    for _ in range(100):
        limiter.acquire()
    assert time.monotonic() - start < 0.5
