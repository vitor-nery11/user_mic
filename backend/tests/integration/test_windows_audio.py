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


class FakeLoopbackStream:
    def __init__(self, callback) -> None:
        self.callback = callback
        self.started = False
        self.closed = False

    def start_stream(self) -> None:
        self.started = True

    def stop_stream(self) -> None:
        self.started = False

    def close(self) -> None:
        self.closed = True


class FakePyAudioInstance:
    def __init__(self, devices: list[dict], default_out_idx: int) -> None:
        self._devices = devices
        self._default_out_idx = default_out_idx
        self.terminated = False
        self.streams: list[FakeLoopbackStream] = []

    def get_host_api_info_by_type(self, _api_type: int) -> dict:
        return {"defaultOutputDevice": self._default_out_idx}

    def get_device_info_by_index(self, idx: int) -> dict:
        return self._devices[idx]

    def get_loopback_device_info_generator(self):
        return (d for d in self._devices if d.get("isLoopbackDevice"))

    def open(self, **kwargs) -> FakeLoopbackStream:
        stream = FakeLoopbackStream(kwargs["stream_callback"])
        self.streams.append(stream)
        return stream

    def terminate(self) -> None:
        self.terminated = True


class FakePyAudioModule:
    paWASAPI = 13
    paInt16 = 8
    paContinue = 0

    def __init__(self, devices: list[dict], default_out_idx: int) -> None:
        self.instance = FakePyAudioInstance(devices, default_out_idx)

    def PyAudio(self) -> FakePyAudioInstance:
        return self.instance


async def test_windows_audio_repository_wasapi_loopback_avoids_vbcable_feedback() -> None:
    fake_sd = FakeSoundDevice(
        [
            {"name": "CABLE Input (VB-Audio Virtual Cable)", "max_output_channels": 2, "max_input_channels": 0},
        ]
    )
    pa_devices = [
        {"index": 0, "name": "CABLE Input (VB-Audio Virtual Cable)", "isLoopbackDevice": False},
        {
            "index": 1,
            "name": "CABLE Input (VB-Audio Virtual Cable) [Loopback]",
            "isLoopbackDevice": True,
            "defaultSampleRate": 48000.0,
            "maxInputChannels": 2,
        },
        {
            "index": 2,
            "name": "1 - LED MONITOR (AMD High Definition Audio Device) [Loopback]",
            "isLoopbackDevice": True,
            "defaultSampleRate": 48000.0,
            "maxInputChannels": 2,
        },
    ]
    fake_pa = FakePyAudioModule(pa_devices, default_out_idx=0)
    repo = WindowsAudioRepository(sounddevice_module=fake_sd, pyaudio_module=fake_pa)

    await repo.start()
    assert repo.is_started is True
    assert len(fake_pa.instance.streams) == 1

    # Sem áudio tocando: retorna silêncio imediatamente sem bloquear
    assert await repo.read_speaker_pcm(8) == b"\x00" * 8

    # Simula chegada de áudio pelo callback do WASAPI loopback
    fake_pa.instance.streams[0].callback(b"\x11\x22" * 4, 2, None, 0)
    assert await repo.read_speaker_pcm(8) == b"\x11\x22" * 4

    await repo.stop()
    assert fake_pa.instance.streams[0].closed is True
    assert fake_pa.instance.terminated is True


class FakeSoundDeviceWithHostApis(FakeSoundDevice):
    def __init__(self, devices: list[dict], hostapis: list[dict]) -> None:
        super().__init__(devices)
        self._hostapis = hostapis
        self.opened_out_devices: list[int] = []

    def query_hostapis(self):
        return self._hostapis

    def RawOutputStream(self, **kwargs):
        self.opened_out_devices.append(kwargs["device"])
        return super().RawOutputStream(**kwargs)


async def test_windows_audio_repository_prefers_wasapi_and_localized_vbcable() -> None:
    hostapis = [
        {"name": "MME"},
        {"name": "Windows DirectSound"},
        {"name": "Windows WASAPI"},
    ]
    devices = [
        {"name": "CABLE In 16 Ch (2- VB-Audio Virtual Cable)", "hostapi": 2, "max_output_channels": 2, "max_input_channels": 0},
        {"name": "Alto-falantes (2- VB-Audio Virt", "hostapi": 0, "max_output_channels": 2, "max_input_channels": 0},
        {"name": "Alto-falantes (2- VB-Audio Virtual Cable)", "hostapi": 1, "max_output_channels": 2, "max_input_channels": 0},
        {"name": "Alto-falantes (2- VB-Audio Virtual Cable)", "hostapi": 2, "max_output_channels": 2, "max_input_channels": 0},
    ]
    fake_sd = FakeSoundDeviceWithHostApis(devices, hostapis)
    repo = WindowsAudioRepository(sounddevice_module=fake_sd)

    await repo.start()
    assert fake_sd.opened_out_devices == [3]
    await repo.stop()


async def test_windows_audio_repository_rollback_and_write_error_handling() -> None:
    class FailingInputSoundDevice(FakeSoundDevice):
        def RawInputStream(self, **kwargs):
            raise RuntimeError("falha simulada no dispositivo de entrada")

    class FailingWriteStream(FakeStream):
        def write(self, data: bytes) -> None:
            raise RuntimeError("VB-Cable desconectado")

    devices = [
        {"name": "CABLE Input (VB-Audio Virtual Cable)", "max_output_channels": 2, "max_input_channels": 0},
        {"name": "Stereo Mix (Realtek)", "max_output_channels": 0, "max_input_channels": 2},
    ]
    failing_sd = FailingInputSoundDevice(devices)
    repo_fail = WindowsAudioRepository(sounddevice_module=failing_sd, speaker_device_hint="Stereo Mix")
    with pytest.raises(RuntimeError, match="falha simulada"):
        await repo_fail.start()
    assert repo_fail.is_started is False
    assert failing_sd.out_streams[0].closed is True

    # write_pcm não deve propagar exceções de driver
    sd_ok = FakeSoundDevice(
        [{"name": "CABLE Input (VB-Audio Virtual Cable)", "max_output_channels": 2, "max_input_channels": 0}]
    )
    repo_ok = WindowsAudioRepository(sounddevice_module=sd_ok)
    await repo_ok.start()
    repo_ok._out_stream = FailingWriteStream()
    await repo_ok.write_pcm(b"\x01\x02\x03\x04")  # não deve lançar
    await repo_ok.stop()


async def test_windows_loopback_buffer_truncation_stays_frame_aligned() -> None:
    fake_sd = FakeSoundDevice(
        [{"name": "CABLE Input (VB-Audio Virtual Cable)", "max_output_channels": 2, "max_input_channels": 0}]
    )
    pa_devices = [
        {"index": 0, "name": "Speakers (Realtek)", "isLoopbackDevice": False},
        {
            "index": 1,
            "name": "Speakers (Realtek) [Loopback]",
            "isLoopbackDevice": True,
            "defaultSampleRate": 48000.0,
            "maxInputChannels": 2,
        },
    ]
    fake_pa = FakePyAudioModule(pa_devices, default_out_idx=0)
    repo = WindowsAudioRepository(sounddevice_module=fake_sd, pyaudio_module=fake_pa)
    await repo.start()
    repo._loopback_max_raw_bytes = 8

    # 11 bytes de entrada -> excesso de 3 bytes alinhado a 4 bytes = 0 bytes removidos;
    # depois +4 bytes (total 15) -> excesso 7 alinhado a 4 = remove 4 bytes inteiros (frame alinhado).
    cb = fake_pa.instance.streams[0].callback
    cb(b"ABCD" + b"EFGH" + b"IJK", 2, None, 0)
    assert len(repo._loopback_buffer) % 4 != 0 or len(repo._loopback_buffer) == 11
    cb(b"LMNO", 1, None, 0)
    assert bytes(repo._loopback_buffer[:4]) == b"EFGH"

    chunk = await repo.read_speaker_pcm(8)
    assert len(chunk) == 8
    assert chunk == b"EFGHIJKL"
    await repo.stop()
