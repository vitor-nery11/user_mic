from __future__ import annotations

from typing import Awaitable, Callable

import pytest

from celular_mic.core.security import OriginValidator, RateLimiter, TokenService
from celular_mic.models.session import SessionStatus
from celular_mic.repositories.session_repository import SessionRepository
from celular_mic.services.mic_service import MicService


class FakeAudioRepo:
    def __init__(self) -> None:
        self.started = False
        self.stopped = False
        self.written: list[bytes] = []

    async def start(self) -> None:
        self.started = True

    async def write_pcm(self, pcm_bytes: bytes) -> None:
        self.written.append(pcm_bytes)

    async def read_speaker_pcm(self, num_bytes: int = 3840) -> bytes:
        return b"\x09" * num_bytes

    async def stop(self) -> None:
        self.stopped = True


class FakePeer:
    def __init__(
        self,
        on_pcm: Callable[[bytes], Awaitable[None]],
        on_disconnect: Callable[[], Awaitable[None]],
        read_speaker_pcm: Callable[[int], Awaitable[bytes]] | None = None,
    ) -> None:
        self.on_pcm = on_pcm
        self.on_disconnect = on_disconnect
        self.read_speaker_pcm = read_speaker_pcm
        self.closed = False
        self.candidates: list[dict] = []

    async def handle_offer(self, sdp: str, sdp_type: str) -> tuple[str, str]:
        return "v=0\r\nfake-answer", "answer"

    async def add_ice_candidate(self, candidate: dict) -> None:
        self.candidates.append(candidate)

    async def close(self) -> None:
        self.closed = True


@pytest.fixture
def service_env():
    token_svc = TokenService(initial_token="tok-123")
    rate_limiter = RateLimiter(max_attempts=2, window_seconds=60.0, block_seconds=60.0)
    origin_validator = OriginValidator(allowed_hosts={"192.168.1.10", "localhost"}, port=8443)
    session_repo = SessionRepository()
    audio_repo = FakeAudioRepo()
    created_peers: list[FakePeer] = []

    def factory(on_pcm, on_disconnect, read_speaker_pcm):
        peer = FakePeer(on_pcm, on_disconnect, read_speaker_pcm)
        created_peers.append(peer)
        return peer

    service = MicService(
        token_service=token_svc,
        rate_limiter=rate_limiter,
        origin_validator=origin_validator,
        session_repo=session_repo,
        audio_repo=audio_repo,
        peer_factory=factory,
    )
    return service, audio_repo, created_peers, token_svc


async def test_http_and_ws_authorization_and_single_client_lock(service_env) -> None:
    service, audio_repo, _, _ = service_env
    await service.start()
    assert audio_repo.started is True

    res = service.authorize_http("192.168.1.20", "evil.com:8443", "tok-123")
    assert res.allowed is False and res.status_code == 403

    res1 = service.authorize_http("192.168.1.20", "192.168.1.10:8443", "errado")
    assert res1.allowed is False and res1.status_code == 401
    res2 = service.authorize_http("192.168.1.20", "192.168.1.10:8443", "errado")
    assert res2.allowed is False and res2.status_code == 401
    res3 = service.authorize_http("192.168.1.20", "192.168.1.10:8443", "tok-123")
    assert res3.allowed is False and res3.status_code == 429

    ws_ok = service.authorize_websocket(
        "192.168.1.21",
        "192.168.1.10:8443",
        "https://192.168.1.10:8443",
        "tok-123",
    )
    assert ws_ok.allowed is True

    client = await service.register_client("192.168.1.21", "MobileBrowser")
    assert client is not None
    assert service.status == SessionStatus.CONNECTED

    ws_conflict = service.authorize_websocket(
        "192.168.1.22",
        "192.168.1.10:8443",
        "https://192.168.1.10:8443",
        "tok-123",
    )
    assert ws_conflict.allowed is False and ws_conflict.status_code == 409
    assert await service.register_client("192.168.1.22", "Other") is None


async def test_mute_blocks_pcm_and_stop_cleans_up(service_env) -> None:
    service, audio_repo, peers, token_svc = service_env
    await service.start()
    client = await service.register_client("192.168.1.21", "MobileBrowser")
    assert client is not None

    peer = peers[0]
    await service.set_noise_reduction_by_pc(False)
    await peer.on_pcm(b"\x01\x02")
    assert audio_repo.written == [b"\x01\x02"]

    status = await service.set_muted(client.client_id, True)
    assert status == SessionStatus.MUTED
    await peer.on_pcm(b"\x03\x04")
    assert audio_repo.written == [b"\x01\x02"]

    status = await service.set_muted(client.client_id, False)
    assert status == SessionStatus.CONNECTED
    await peer.on_pcm(b"\x05\x06")
    assert audio_repo.written == [b"\x01\x02", b"\x05\x06"]

    new_tok = await service.rotate_token_and_disconnect()
    assert new_tok != "tok-123"
    assert token_svc.verify(new_tok) is True
    assert peer.closed is True
    assert service.status == SessionStatus.WAITING

    await service.stop()
    assert audio_repo.stopped is True


async def test_pc_mute_and_disconnect_sync_mobile_ws(service_env) -> None:
    service, _, peers, _ = service_env
    sent_messages: list[dict] = []
    closed_events: list[tuple[int, str]] = []

    async def fake_send(msg: dict) -> None:
        sent_messages.append(msg)

    async def fake_close(code: int, reason: str) -> None:
        closed_events.append((code, reason))

    client = await service.register_client("192.168.1.21", "MobileBrowser")
    assert client is not None
    service.attach_mobile_ws(client.client_id, fake_send, fake_close)

    await service.set_muted_by_pc(True)
    assert sent_messages[-1] == {"type": "status", "status": "muted"}

    await service.set_muted_by_pc(False)
    assert sent_messages[-1] == {"type": "status", "status": "connected"}

    await service.rotate_token_and_disconnect()
    assert peers[0].closed is True
    assert closed_events == [(1000, "Token revogado pelo painel do PC")]
