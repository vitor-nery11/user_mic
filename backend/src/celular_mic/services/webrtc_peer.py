from __future__ import annotations

import asyncio
import contextlib
import fractions
import logging
import time
from typing import Awaitable, Callable

from aiortc import MediaStreamTrack, RTCConfiguration, RTCIceCandidate, RTCPeerConnection, RTCSessionDescription
from aiortc.contrib.media import MediaBlackhole
from av import AudioFrame, AudioResampler

logger = logging.getLogger(__name__)

SAMPLES_PER_FRAME = 960  # 20ms @ 48kHz
BYTES_PER_FRAME = SAMPLES_PER_FRAME * 2 * 2  # stereo s16le = 3840 bytes


class PcSpeakerAudioTrack(MediaStreamTrack):
    """Track WebRTC que envia o áudio do PC (Celular_Speaker.monitor) para o celular."""

    kind = "audio"

    def __init__(
        self,
        read_pcm: Callable[[int], Awaitable[bytes]],
        sample_rate: int = 48000,
    ) -> None:
        super().__init__()
        self._read_pcm = read_pcm
        self._sample_rate = sample_rate
        self._pts = 0
        self._start_time: float | None = None

    async def recv(self) -> AudioFrame:
        if self._start_time is None:
            self._start_time = time.monotonic()
        else:
            target = self._start_time + (self._pts / self._sample_rate)
            delay = target - time.monotonic()
            if delay > 0:
                await asyncio.sleep(delay)
            elif delay < -0.04:
                self._start_time = time.monotonic() - (self._pts / self._sample_rate)

        pcm = await self._read_pcm(BYTES_PER_FRAME)
        if len(pcm) < BYTES_PER_FRAME:
            pcm = pcm + b"\x00" * (BYTES_PER_FRAME - len(pcm))

        frame = AudioFrame(format="s16", layout="stereo", samples=SAMPLES_PER_FRAME)
        frame.planes[0].update(pcm[:BYTES_PER_FRAME])
        frame.sample_rate = self._sample_rate
        frame.pts = self._pts
        frame.time_base = fractions.Fraction(1, self._sample_rate)
        self._pts += SAMPLES_PER_FRAME
        return frame


class WebRtcAudioReceiver:
    """Conexão WebRTC bidirecional na LAN: recebe mic do celular e envia áudio do PC."""

    def __init__(
        self,
        on_pcm: Callable[[bytes], Awaitable[None]],
        on_disconnect: Callable[[], Awaitable[None]] | None = None,
        read_speaker_pcm: Callable[[int], Awaitable[bytes]] | None = None,
        sample_rate: int = 48000,
    ) -> None:
        self._pc = RTCPeerConnection(configuration=RTCConfiguration(iceServers=[]))
        self._on_pcm = on_pcm
        self._on_disconnect = on_disconnect
        self._resampler = AudioResampler(format="s16", layout="stereo", rate=sample_rate)
        self._tasks: set[asyncio.Task[None]] = set()
        self._closed = False
        self._blackhole = MediaBlackhole()

        if read_speaker_pcm is not None:
            self._pc.addTrack(PcSpeakerAudioTrack(read_speaker_pcm, sample_rate=sample_rate))

        @self._pc.on("track")
        def on_track(track) -> None:
            logger.info("Track WebRTC recebida: kind=%s", track.kind)
            if track.kind != "audio":
                self._blackhole.addTrack(track)
                return
            task = asyncio.create_task(self._consume_audio_track(track))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

        @self._pc.on("connectionstatechange")
        async def on_connectionstatechange() -> None:
            state = self._pc.connectionState
            logger.info("Estado da conexão WebRTC: %s", state)
            if state in ("failed", "closed", "disconnected") and not self._closed:
                if self._on_disconnect is not None:
                    await self._on_disconnect()

    async def _consume_audio_track(self, track) -> None:
        frames_seen = 0
        try:
            while not self._closed:
                frame = await track.recv()
                for resampled in self._resampler.resample(frame):
                    # Para formato empacotado s16 stereo, evita depender de numpy (to_ndarray).
                    raw_bytes = bytes(resampled.planes[0])
                    expected_len = resampled.samples * 4
                    pcm_bytes = raw_bytes[:expected_len] if len(raw_bytes) > expected_len else raw_bytes
                    if pcm_bytes:
                        frames_seen += 1
                        if frames_seen == 1 or frames_seen % 500 == 0:
                            logger.info(
                                "Áudio recebido do celular: frame #%d (%d bytes)",
                                frames_seen,
                                len(pcm_bytes),
                            )
                        await self._on_pcm(pcm_bytes)
        except Exception as exc:
            if not self._closed:
                logger.warning("Track de áudio encerrada: %s", exc, exc_info=True)

    async def handle_offer(self, sdp: str, sdp_type: str) -> tuple[str, str]:
        offer = RTCSessionDescription(sdp=sdp, type=sdp_type)
        await self._pc.setRemoteDescription(offer)
        answer = await self._pc.createAnswer()
        await self._pc.setLocalDescription(answer)
        return self._pc.localDescription.sdp, self._pc.localDescription.type

    async def add_ice_candidate(self, candidate: dict) -> None:
        cand_str = candidate.get("candidate")
        if not cand_str:
            return
        sdp_mid = candidate.get("sdpMid")
        sdp_mline_index = candidate.get("sdpMLineIndex")
        raw = cand_str[len("candidate:"):] if cand_str.startswith("candidate:") else cand_str
        parts = raw.split()
        if len(parts) < 8:
            return

        ice = RTCIceCandidate(
            foundation=parts[0],
            component=int(parts[1]),
            protocol=parts[2],
            priority=int(parts[3]),
            ip=parts[4],
            port=int(parts[5]),
            type=parts[7],
            sdpMid=sdp_mid,
            sdpMLineIndex=sdp_mline_index,
        )
        await self._pc.addIceCandidate(ice)

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        for task in list(self._tasks):
            task.cancel()
        for task in list(self._tasks):
            with contextlib.suppress(asyncio.CancelledError):
                await task
        with contextlib.suppress(Exception):
            await self._blackhole.stop()
        with contextlib.suppress(Exception):
            await self._pc.close()
