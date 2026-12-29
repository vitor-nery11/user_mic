from __future__ import annotations

import contextlib
import logging
import uuid
from typing import Any, Awaitable, Callable

from celular_mic.core.security import (
    OriginValidator,
    RateLimiter,
    TokenService,
    is_loopback_host,
    is_loopback_ip,
    is_loopback_origin,
)
from celular_mic.models.session import AuthResult, ClientInfo, ClientSnapshot, PcSnapshot, SessionStatus
from celular_mic.repositories.session_repository import SessionRepository
from celular_mic.services.audio_processor import AudioNoiseFilter, compute_audio_level

logger = logging.getLogger(__name__)

PeerFactory = Callable[
    [
        Callable[[bytes], Awaitable[None]],
        Callable[[], Awaitable[None]],
        Callable[[int], Awaitable[bytes]],
    ],
    Any,
]


class MicService:
    """Serviço principal: autenticação, trava de cliente único, sinalização WebRTC e áudio."""

    def __init__(
        self,
        token_service: TokenService,
        rate_limiter: RateLimiter,
        origin_validator: OriginValidator,
        session_repo: SessionRepository,
        audio_repo: Any,
        peer_factory: PeerFactory,
        noise_filter: AudioNoiseFilter | None = None,
    ) -> None:
        self._token_service = token_service
        self._rate_limiter = rate_limiter
        self._origin_validator = origin_validator
        self._session_repo = session_repo
        self._audio_repo = audio_repo
        self._peer_factory = peer_factory
        self._noise_filter = noise_filter or AudioNoiseFilter()

    @property
    def status(self) -> SessionStatus:
        return self._session_repo.status

    @property
    def active_client(self) -> ClientInfo | None:
        return self._session_repo.active_client

    @property
    def is_muted(self) -> bool:
        return self._session_repo.muted

    def subscribe(self, listener: Callable[[], Awaitable[None]]) -> None:
        self._session_repo.subscribe(listener)

    def unsubscribe(self, listener: Callable[[], Awaitable[None]]) -> None:
        self._session_repo.unsubscribe(listener)

    async def start(self) -> None:
        await self._audio_repo.start()

    async def stop(self) -> None:
        await self.disconnect_client()
        await self._audio_repo.stop()

    def authorize_http_host(self, host_header: str | None) -> AuthResult:
        if not self._origin_validator.is_allowed_host(host_header):
            return AuthResult(allowed=False, reason="Host inválido", status_code=403)
        return AuthResult(allowed=True, reason="OK", status_code=200)

    def authorize_http(self, remote_ip: str, host_header: str | None, token: str | None) -> AuthResult:
        host_check = self.authorize_http_host(host_header)
        if not host_check.allowed:
            return host_check

        if self._rate_limiter.is_blocked(remote_ip):
            return AuthResult(allowed=False, reason="Muitas tentativas inválidas. Tente mais tarde.", status_code=429)

        if not self._token_service.verify(token):
            self._rate_limiter.record_failure(remote_ip)
            return AuthResult(allowed=False, reason="Token inválido ou ausente", status_code=401)

        self._rate_limiter.reset(remote_ip)
        return AuthResult(allowed=True, reason="OK", status_code=200)

    def authorize_websocket_connection(
        self,
        remote_ip: str,
        host_header: str | None,
        origin_header: str | None,
    ) -> AuthResult:
        host_check = self.authorize_http_host(host_header)
        if not host_check.allowed:
            return host_check

        if self._rate_limiter.is_blocked(remote_ip):
            return AuthResult(allowed=False, reason="Muitas tentativas inválidas. Tente mais tarde.", status_code=429)

        if not self._origin_validator.is_allowed_origin(origin_header):
            return AuthResult(allowed=False, reason="Origin não permitido", status_code=403)

        if self._session_repo.active_client is not None:
            return AuthResult(allowed=False, reason="Já existe um dispositivo conectado", status_code=409)

        return AuthResult(allowed=True, reason="OK", status_code=200)

    def verify_ws_auth_token(self, remote_ip: str, token: str | None) -> AuthResult:
        if self._rate_limiter.is_blocked(remote_ip):
            return AuthResult(allowed=False, reason="Muitas tentativas inválidas. Tente mais tarde.", status_code=429)

        if not self._token_service.verify(token):
            self._rate_limiter.record_failure(remote_ip)
            return AuthResult(allowed=False, reason="Token inválido ou ausente", status_code=401)

        self._rate_limiter.reset(remote_ip)
        return AuthResult(allowed=True, reason="OK", status_code=200)

    def authorize_websocket(
        self,
        remote_ip: str,
        host_header: str | None,
        origin_header: str | None,
        token: str | None,
    ) -> AuthResult:
        http_check = self.authorize_http(remote_ip, host_header, token)
        if not http_check.allowed:
            return http_check

        if not self._origin_validator.is_allowed_origin(origin_header):
            return AuthResult(allowed=False, reason="Origin não permitido", status_code=403)

        if self._session_repo.active_client is not None:
            return AuthResult(allowed=False, reason="Já existe um dispositivo conectado", status_code=409)

        return AuthResult(allowed=True, reason="OK", status_code=200)

    def authorize_pc_local(
        self,
        remote_ip: str | None,
        host_header: str | None,
        origin_header: str | None = None,
        require_origin: bool = False,
        port: int | None = None,
    ) -> AuthResult:
        if not is_loopback_ip(remote_ip):
            return AuthResult(allowed=False, reason="Painel do PC restrito a localhost", status_code=403)
        if not is_loopback_host(host_header, port=port):
            return AuthResult(allowed=False, reason="Host inválido para painel local", status_code=403)
        if require_origin and not is_loopback_origin(origin_header, port=port):
            return AuthResult(allowed=False, reason="Origin inválido para painel local", status_code=403)
        return AuthResult(allowed=True, reason="OK", status_code=200)

    def get_pc_snapshot(self, lan_ip: str, port: int, tls_fingerprint: str) -> PcSnapshot:
        client = self._session_repo.active_client
        client_snapshot = (
            ClientSnapshot(
                remoteIp=client.remote_ip,
                userAgent=client.user_agent,
                connectedAt=client.connected_at.isoformat(),
            )
            if client is not None
            else None
        )
        return PcSnapshot(
            status=self._session_repo.status,
            muted=self._session_repo.muted,
            speakerMuted=self._session_repo.speaker_muted,
            noiseReduction=self._session_repo.noise_reduction,
            micLevel=round(self._session_repo.mic_level, 3),
            speakerLevel=round(self._session_repo.speaker_level, 3),
            inputDeviceName=getattr(self._audio_repo, "input_device_name", "Celular_Mic"),
            outputDeviceName=getattr(self._audio_repo, "output_device_name", "Celular_Speaker"),
            mobileUrl=f"https://{lan_ip}:{port}/#token={self._token_service.token}",
            tlsFingerprint=tls_fingerprint,
            client=client_snapshot,
        )

    def attach_mobile_ws(
        self,
        client_id: str,
        send_json: Callable[[dict[str, Any]], Awaitable[None]],
        close_ws: Callable[[int, str], Awaitable[None]],
    ) -> None:
        if self._session_repo.active_client is not None and self._session_repo.active_client.client_id == client_id:
            self._session_repo.active_ws_send = send_json
            self._session_repo.active_ws_close = close_ws

    def detach_mobile_ws(self, client_id: str) -> None:
        if self._session_repo.active_client is not None and self._session_repo.active_client.client_id == client_id:
            self._session_repo.active_ws_send = None
            self._session_repo.active_ws_close = None

    async def register_client(self, remote_ip: str, user_agent: str) -> ClientInfo | None:
        async with self._session_repo.lock:
            if self._session_repo.active_client is not None:
                return None
            client = ClientInfo(
                client_id=uuid.uuid4().hex,
                remote_ip=remote_ip,
                user_agent=user_agent[:120],
            )
            self._session_repo.active_client = client
            self._session_repo.muted = False
            self._session_repo.status = SessionStatus.CONNECTED
            self._session_repo.active_peer = self._peer_factory(
                self._handle_pcm,
                self._on_peer_disconnect,
                self._read_speaker_pcm,
            )
            logger.info("Cliente conectado: %s (%s)", client.client_id, remote_ip)
        await self._session_repo.notify_listeners()
        return client

    def get_audio_levels(self) -> tuple[float, float]:
        if self._session_repo.status == SessionStatus.WAITING or self._session_repo.active_client is None:
            return 0.0, 0.0
        mic = 0.0 if self._session_repo.muted else self._session_repo.mic_level
        spk = 0.0 if self._session_repo.speaker_muted else self._session_repo.speaker_level
        return round(mic, 3), round(spk, 3)

    async def _handle_pcm(self, pcm_bytes: bytes) -> None:
        if self._session_repo.muted or self._session_repo.status == SessionStatus.WAITING:
            self._session_repo.mic_level = 0.0
            return
        if self._session_repo.noise_reduction:
            pcm_bytes = self._noise_filter.process(pcm_bytes)
        self._session_repo.mic_level = compute_audio_level(pcm_bytes)
        await self._audio_repo.write_pcm(pcm_bytes)

    async def _read_speaker_pcm(self, num_bytes: int) -> bytes:
        if self._session_repo.speaker_muted or self._session_repo.status == SessionStatus.WAITING:
            self._session_repo.speaker_level = 0.0
            return b"\x00" * num_bytes
        data = await self._audio_repo.read_speaker_pcm(num_bytes)
        self._session_repo.speaker_level = compute_audio_level(data)
        return data

    async def _on_peer_disconnect(self) -> None:
        await self.disconnect_client()

    async def handle_sdp_offer(self, client_id: str, sdp: str, sdp_type: str) -> tuple[str, str]:
        client = self._session_repo.active_client
        if client is None or client.client_id != client_id:
            raise PermissionError("Cliente não autorizado para esta sessão.")
        peer = self._session_repo.active_peer
        if peer is None:
            raise RuntimeError("Peer WebRTC não inicializado.")
        return await peer.handle_offer(sdp, sdp_type)

    async def handle_ice_candidate(self, client_id: str, candidate: dict) -> None:
        client = self._session_repo.active_client
        if client is None or client.client_id != client_id:
            raise PermissionError("Cliente não autorizado para esta sessão.")
        peer = self._session_repo.active_peer
        if peer is not None:
            await peer.add_ice_candidate(candidate)

    async def set_muted(self, client_id: str, muted: bool) -> SessionStatus:
        async with self._session_repo.lock:
            client = self._session_repo.active_client
            if client is None or client.client_id != client_id:
                raise PermissionError("Cliente não autorizado para esta sessão.")
            self._session_repo.muted = bool(muted)
            if self._session_repo.muted:
                self._session_repo.mic_level = 0.0
            self._session_repo.status = SessionStatus.MUTED if self._session_repo.muted else SessionStatus.CONNECTED
            status = self._session_repo.status
        await self._session_repo.notify_listeners()
        return status

    async def set_muted_by_pc(self, muted: bool) -> SessionStatus:
        ws_send: Callable[[dict[str, Any]], Awaitable[None]] | None = None
        async with self._session_repo.lock:
            self._session_repo.muted = bool(muted)
            if self._session_repo.muted:
                self._session_repo.mic_level = 0.0
            if self._session_repo.active_client is not None:
                self._session_repo.status = SessionStatus.MUTED if self._session_repo.muted else SessionStatus.CONNECTED
                ws_send = self._session_repo.active_ws_send
            status = self._session_repo.status
        if ws_send is not None:
            with contextlib.suppress(Exception):
                await ws_send({"type": "status", "status": status.value})
        await self._session_repo.notify_listeners()
        return status

    async def set_speaker_muted_by_pc(self, muted: bool) -> bool:
        async with self._session_repo.lock:
            self._session_repo.speaker_muted = bool(muted)
            if self._session_repo.speaker_muted:
                self._session_repo.speaker_level = 0.0
            speaker_muted = self._session_repo.speaker_muted
        await self._session_repo.notify_listeners()
        return speaker_muted

    async def set_noise_reduction_by_pc(self, enabled: bool) -> bool:
        async with self._session_repo.lock:
            self._session_repo.noise_reduction = bool(enabled)
            if not self._session_repo.noise_reduction:
                self._noise_filter.reset()
            noise_reduction = self._session_repo.noise_reduction
        await self._session_repo.notify_listeners()
        return noise_reduction

    async def disconnect_client(
        self,
        client_id: str | None = None,
        reason: str = "Desconectado pelo painel do PC",
    ) -> None:
        async with self._session_repo.lock:
            active = self._session_repo.active_client
            if client_id is not None and (active is None or active.client_id != client_id):
                return
            peer = self._session_repo.active_peer
            client = self._session_repo.active_client
            ws_close = self._session_repo.active_ws_close
            self._session_repo.active_peer = None
            self._session_repo.active_client = None
            self._session_repo.active_ws_send = None
            self._session_repo.active_ws_close = None
            self._session_repo.muted = False
            self._session_repo.mic_level = 0.0
            self._session_repo.speaker_level = 0.0
            self._session_repo.status = SessionStatus.WAITING

        if peer is not None:
            await peer.close()
        if ws_close is not None and client_id is None:
            with contextlib.suppress(Exception):
                await ws_close(1000, reason)
        if client is not None:
            logger.info("Cliente desconectado: %s (%s)", client.client_id, client.remote_ip)
        await self._session_repo.notify_listeners()

    async def rotate_token_and_disconnect(self) -> str:
        await self.disconnect_client(reason="Token revogado pelo painel do PC")
        new_token = self._token_service.rotate()
        await self._session_repo.notify_listeners()
        return new_token
