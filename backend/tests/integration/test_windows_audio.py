from __future__ import annotations

import pytest

from celular_mic.repositories.audio_repository import (
    PipeWireAudioRepository,
    WindowsAudioError,
    WindowsAudioRepository,
    create_audio_repository,
)


class FakeStream:
    def __init__(self) -> None:
        self.started = False
        self.closed = False
        self.written: list[bytes] = []

    def start(self) -> None:
        self.started = True

    def write(self, data: bytes) -> None:
        self.written.append(data)

    def read(self, frames: int):
        return b"\x05" * (frames * 4), False

    def stop(self) -> None:
        self.started = False

    def close(self) -> None:
        self.closed = True


class FakeSoundDevice:
    def __init__(self, devices: list[dict]) -> None:
        self._devices = devices
        self.out_streams: list[FakeStream] = []
        self.in_streams: list[FakeStream] = []

    def query_devices(self):
        return self._devices

    def RawOutputStream(self, **kwargs):
        s = FakeStream()
        self.out_streams.append(s)
        return s

    def RawInputStream(self, **kwargs):
        s = FakeStream()
        self.in_streams.append(s)
        return s


def test_create_audio_repository_factory() -> None:
    assert isinstance(create_audio_repository("Linux"), PipeWireAudioRepository)
    assert isinstance(create_audio_repository("Windows"), WindowsAudioRepository)
    with pytest.raises(NotImplementedError):
        create_audio_repository("Plan9")


async def test_windows_audio_repository_lifecycle() -> None:
    fake_sd = FakeSoundDevice(
        [
            {"name": "Speakers (Realtek)", "max_output_channels": 2, "max_input_channels": 0},
            {"name": "CABLE Input (VB-Audio Virtual Cable)", "max_output_channels": 2, "max_input_channels": 0},
            {"name": "Stereo Mix (Realtek)", "max_output_channels": 0, "max_input_channels": 2},
        ]
    )
    repo = WindowsAudioRepository(sounddevice_module=fake_sd)
    await repo.start()
    assert repo.is_started is True

    await repo.write_pcm(b"\x01\x02\x03\x04")
    assert fake_sd.out_streams[0].written == [b"\x01\x02\x03\x04"]

    speaker_data = await repo.read_speaker_pcm(16)
    assert speaker_data == b"\x05" * 16

    await repo.stop()
    assert repo.is_started is False
    assert fake_sd.out_streams[0].closed is True
    assert fake_sd.in_streams[0].closed is True


async def test_windows_audio_repository_missing_vbcable_raises() -> None:
    fake_sd = FakeSoundDevice(
        [{"name": "Speakers (Realtek)", "max_output_channels": 2, "max_input_channels": 0}]
    )
    repo = WindowsAudioRepository(sounddevice_module=fake_sd)
    with pytest.raises(WindowsAudioError):
        await repo.start()
