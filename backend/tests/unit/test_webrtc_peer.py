from __future__ import annotations

import asyncio

from celular_mic.services.webrtc_peer import WebRtcAudioReceiver


class _FakeTrack:
    def __init__(self, items: list[object]) -> None:
        self._queue: asyncio.Queue[object] = asyncio.Queue()
        for item in items:
            self._queue.put_nowait(item)


async def test_drain_stale_frames_keeps_recent_and_drops_old() -> None:
    async def noop_pcm(_data: bytes) -> None:
        pass

    receiver = WebRtcAudioReceiver(on_pcm=noop_pcm)
    try:
        track = _FakeTrack(["f1", "f2", "f3", "f4"])
        latest, dropped = receiver._drain_stale_frames(track, "f0", max_backlog=1)
        assert latest == "f3"
        assert dropped == 3
        assert track._queue.qsize() == 1
        assert track._queue.get_nowait() == "f4"
    finally:
        await receiver.close()


async def test_drain_stale_frames_preserves_none_sentinel() -> None:
    async def noop_pcm(_data: bytes) -> None:
        pass

    receiver = WebRtcAudioReceiver(on_pcm=noop_pcm)
    try:
        track = _FakeTrack(["f1", None])
        latest, dropped = receiver._drain_stale_frames(track, "f0", max_backlog=1)
        assert latest == "f1"
        assert dropped == 1
        assert track._queue.qsize() == 1
        assert track._queue.get_nowait() is None
    finally:
        await receiver.close()


async def test_add_ice_candidate_ignores_malformed_candidate() -> None:
    async def noop_pcm(_data: bytes) -> None:
        pass

    receiver = WebRtcAudioReceiver(on_pcm=noop_pcm)
    try:
        # Não deve lançar ValueError/TypeError em candidato malformado
        await receiver.add_ice_candidate(
            {"candidate": "candidate:123 bad_comp udp bad_prio 192.168.1.10 bad_port typ host"}
        )
        await receiver.add_ice_candidate({"candidate": 12345})  # type: ignore[dict-item]
    finally:
        await receiver.close()
