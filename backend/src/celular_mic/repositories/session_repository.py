from __future__ import annotations

import asyncio
from typing import Any, Awaitable, Callable

from celular_mic.models.session import ClientInfo, SessionStatus


class SessionRepository:
    """Repositório em memória para estado da sessão ativa e assinantes em tempo real."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self.active_client: ClientInfo | None = None
        self.active_peer: Any | None = None
        self.active_ws_send: Callable[[dict[str, Any]], Awaitable[None]] | None = None
        self.active_ws_close: Callable[[int, str], Awaitable[None]] | None = None
        self.status: SessionStatus = SessionStatus.WAITING
        self.muted: bool = False
        self.speaker_muted: bool = False
        self.noise_reduction: bool = True
        self.mic_level: float = 0.0
        self.speaker_level: float = 0.0
        self._listeners: set[Callable[[], Awaitable[None]]] = set()

    @property
    def lock(self) -> asyncio.Lock:
        return self._lock

    def subscribe(self, listener: Callable[[], Awaitable[None]]) -> None:
        self._listeners.add(listener)

    def unsubscribe(self, listener: Callable[[], Awaitable[None]]) -> None:
        self._listeners.discard(listener)

    async def notify_listeners(self) -> None:
        for listener in list(self._listeners):
            try:
                await listener()
            except Exception:
                pass
