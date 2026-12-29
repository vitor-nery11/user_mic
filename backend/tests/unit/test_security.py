from __future__ import annotations

from celular_mic.core.security import (
    OriginValidator,
    RateLimiter,
    TokenService,
    is_loopback_host,
    is_loopback_ip,
    is_loopback_origin,
)


class FakeClock:
    def __init__(self, now: float = 1000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def test_token_service_verify_and_rotate() -> None:
    svc = TokenService(initial_token="segredo-inicial")
    assert svc.verify("segredo-inicial") is True
    assert svc.verify("errado") is False
    assert svc.verify("") is False
    assert svc.verify(None) is False

    new_token = svc.rotate()
    assert new_token != "segredo-inicial"
    assert svc.verify("segredo-inicial") is False
    assert svc.verify(new_token) is True


def test_rate_limiter_blocks_and_unblocks() -> None:
    clock = FakeClock()
    limiter = RateLimiter(max_attempts=3, window_seconds=10.0, block_seconds=30.0, clock=clock)

    ip = "192.168.1.50"
    assert limiter.is_blocked(ip) is False
    assert limiter.record_failure(ip) is False
    assert limiter.record_failure(ip) is False
    assert limiter.record_failure(ip) is True
    assert limiter.is_blocked(ip) is True

    clock.advance(29.0)
    assert limiter.is_blocked(ip) is True

    clock.advance(2.0)
    assert limiter.is_blocked(ip) is False


def test_rate_limiter_sliding_window_expires_old_failures() -> None:
    clock = FakeClock()
    limiter = RateLimiter(max_attempts=3, window_seconds=10.0, block_seconds=30.0, clock=clock)

    ip = "192.168.1.51"
    assert limiter.record_failure(ip) is False
    assert limiter.record_failure(ip) is False
    clock.advance(11.0)
    assert limiter.record_failure(ip) is False
    assert limiter.is_blocked(ip) is False


def test_origin_and_loopback_validators() -> None:
    validator = OriginValidator(allowed_hosts={"192.168.1.10", "localhost"}, port=8443)

    assert validator.is_allowed_host("192.168.1.10:8443") is True
    assert validator.is_allowed_host("localhost:8443") is True
    assert validator.is_allowed_host("evil.local:8443") is False
    assert validator.is_allowed_host(None) is False

    assert validator.is_allowed_origin("https://192.168.1.10:8443") is True
    assert validator.is_allowed_origin("https://localhost:8443") is True
    assert validator.is_allowed_origin("http://192.168.1.10:8443") is False
    assert validator.is_allowed_origin("https://192.168.1.99:8443") is False
    assert validator.is_allowed_origin(None) is False

    assert is_loopback_ip("127.0.0.1") is True
    assert is_loopback_ip("::1") is True
    assert is_loopback_ip("192.168.10.16") is False

    assert is_loopback_host("127.0.0.1:8443", port=8443) is True
    assert is_loopback_host("localhost:8443", port=8443) is True
    assert is_loopback_host("192.168.10.16:8443", port=8443) is False

    assert is_loopback_origin("https://127.0.0.1:8443", port=8443) is True
    assert is_loopback_origin("https://evil.com", port=8443) is False


def test_rate_limiter_cleans_expired_and_enforces_max_keys() -> None:
    clock = FakeClock()
    limiter = RateLimiter(max_attempts=3, window_seconds=10.0, block_seconds=20.0, max_keys=3, clock=clock)

    limiter.record_failure("10.0.0.1")
    limiter.record_failure("10.0.0.2")
    limiter.record_failure("10.0.0.3")
    limiter.record_failure("10.0.0.4")
    assert len(limiter._failures) <= 3
    assert "10.0.0.1" not in limiter._failures

    clock.advance(15.0)
    assert limiter.is_blocked("10.0.0.4") is False
    assert len(limiter._failures) == 0
