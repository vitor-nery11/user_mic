from __future__ import annotations

import hmac
import secrets
import time
from collections import defaultdict, deque
from typing import Callable
from urllib.parse import urlparse


class TokenService:
    """Gerencia tokens efêmeros de sessão com geração CSPRNG e comparação em tempo constante."""

    def __init__(self, initial_token: str | None = None, num_bytes: int = 32) -> None:
        self._num_bytes = num_bytes
        self._token = initial_token or secrets.token_urlsafe(self._num_bytes)

    @property
    def token(self) -> str:
        return self._token

    def rotate(self) -> str:
        """Gera um novo token e invalida imediatamente o anterior."""
        self._token = secrets.token_urlsafe(self._num_bytes)
        return self._token

    def verify(self, candidate: str | None) -> bool:
        """Valida o token candidato usando comparação em tempo constante."""
        if not candidate or not isinstance(candidate, str):
            return False
        return hmac.compare_digest(self._token, candidate)


class RateLimiter:
    """Limitador de taxa em janela deslizante por endereço IP com teto de memória."""

    def __init__(
        self,
        max_attempts: int = 10,
        window_seconds: float = 60.0,
        block_seconds: float = 120.0,
        max_keys: int = 1024,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._max_attempts = max_attempts
        self._window_seconds = window_seconds
        self._block_seconds = block_seconds
        self._max_keys = max(1, max_keys)
        self._clock = clock or time.monotonic
        self._failures: dict[str, deque[float]] = defaultdict(deque)
        self._blocked_until: dict[str, float] = {}

    def _cleanup_expired(self, now: float) -> None:
        expired_blocks = [k for k, until in self._blocked_until.items() if now >= until]
        for k in expired_blocks:
            del self._blocked_until[k]
            self._failures.pop(k, None)

        cutoff = now - self._window_seconds
        empty_keys: list[str] = []
        for k, attempts in self._failures.items():
            while attempts and attempts[0] < cutoff:
                attempts.popleft()
            if not attempts and k not in self._blocked_until:
                empty_keys.append(k)
        for k in empty_keys:
            self._failures.pop(k, None)

    def _enforce_max_keys(self, key: str) -> None:
        while len(self._failures) + len(set(self._blocked_until) - set(self._failures)) > self._max_keys:
            oldest_key = next(iter(self._failures), None)
            if oldest_key is None:
                oldest_key = next(iter(self._blocked_until), None)
            if oldest_key is None or oldest_key == key:
                break
            self._failures.pop(oldest_key, None)
            self._blocked_until.pop(oldest_key, None)

    def is_blocked(self, key: str) -> bool:
        now = self._clock()
        self._cleanup_expired(now)
        until = self._blocked_until.get(key)
        if until is None:
            return False
        if now >= until:
            del self._blocked_until[key]
            self._failures.pop(key, None)
            return False
        return True

    def record_failure(self, key: str) -> bool:
        """Registra uma falha de autenticação. Retorna True se o IP passou a ficar bloqueado."""
        now = self._clock()
        self._cleanup_expired(now)
        if key in self._blocked_until:
            return True

        attempts = self._failures[key]
        cutoff = now - self._window_seconds
        while attempts and attempts[0] < cutoff:
            attempts.popleft()

        attempts.append(now)
        if len(attempts) >= self._max_attempts:
            self._blocked_until[key] = now + self._block_seconds
            self._enforce_max_keys(key)
            return True
        self._enforce_max_keys(key)
        return False

    def reset(self, key: str) -> None:
        self._failures.pop(key, None)
        self._blocked_until.pop(key, None)


class OriginValidator:
    """Valida cabeçalhos Origin/Host contra a lista explícita de origens permitidas."""

    def __init__(self, allowed_hosts: set[str], port: int) -> None:
        self._allowed_origins = {f"https://{host}:{port}" for host in allowed_hosts}
        self._allowed_host_headers = {f"{host}:{port}" for host in allowed_hosts} | set(allowed_hosts)

    def is_allowed_host(self, host_header: str | None) -> bool:
        if not host_header:
            return False
        return host_header.strip().lower() in {h.lower() for h in self._allowed_host_headers}

    def is_allowed_origin(self, origin_header: str | None) -> bool:
        if not origin_header:
            return False
        parsed = urlparse(origin_header.strip())
        if parsed.scheme != "https" or not parsed.netloc:
            return False
        normalized = f"{parsed.scheme}://{parsed.netloc}".lower()
        return normalized in {o.lower() for o in self._allowed_origins}


def is_loopback_ip(remote_ip: str | None) -> bool:
    """Retorna True apenas para endereços loopback locais."""
    return remote_ip in {"127.0.0.1", "::1", "::ffff:127.0.0.1"}


def is_loopback_host(host_header: str | None, port: int | None = None) -> bool:
    """Valida se o cabeçalho Host aponta estritamente para localhost ou 127.0.0.1."""
    if not host_header:
        return False
    normalized = host_header.strip().lower()
    allowed = {"127.0.0.1", "localhost"}
    if port is not None:
        allowed |= {f"127.0.0.1:{port}", f"localhost:{port}"}
    return normalized in allowed


def is_loopback_origin(origin_header: str | None, port: int | None = None) -> bool:
    """Valida se o cabeçalho Origin é HTTPS vindo estritamente de localhost/127.0.0.1."""
    if not origin_header:
        return False
    parsed = urlparse(origin_header.strip())
    if parsed.scheme != "https" or not parsed.netloc:
        return False
    return is_loopback_host(parsed.netloc, port=port)
