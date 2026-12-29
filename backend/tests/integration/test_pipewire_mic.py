from __future__ import annotations

import pytest

from celular_mic.repositories.audio_repository import PipeWireAudioRepository, PipeWireError


class FakeStdin:
    def __init__(self) -> None:
        self.chunks: list[bytes] = []
        self.closed = False

    def write(self, data: bytes) -> None:
        self.chunks.append(data)

    async def drain(self) -> None:
        return None

    def close(self) -> None:
        self.closed = True


class FakeStdout:
    def __init__(self, data: bytes = b"") -> None:
        self._data = data

    async def readexactly(self, n: int) -> bytes:
        return (self._data or b"\x01" * n)[:n]


class FakeProc:
    def __init__(self, returncode: int | None = 0, stdout: bytes = b"", stderr: bytes = b"") -> None:
        self.returncode = returncode
        self._stdout = stdout
        self._stderr = stderr
        self.stdin = FakeStdin()
        self.stdout = FakeStdout(stdout)
        self.terminated = False

    async def communicate(self):
        return self._stdout, self._stderr

    def terminate(self) -> None:
        self.terminated = True
        self.returncode = 0

    def kill(self) -> None:
        self.returncode = -9

    async def wait(self) -> int:
        return self.returncode or 0


async def test_pipewire_mic_lifecycle_and_pcm_write() -> None:
    calls: list[tuple[str, ...]] = []
    player_proc = FakeProc(returncode=None)
    recorder_proc = FakeProc(returncode=None, stdout=b"\x07\x08\x09\x0a")

    async def fake_exec(*args, **kwargs):
        calls.append(tuple(str(a) for a in args))
        if args[0] == "pactl" and args[1] == "get-default-source":
            return FakeProc(returncode=0, stdout=b"alsa_input.pci-default\n")
        if args[0] == "pactl" and args[1] == "get-default-sink":
            return FakeProc(returncode=0, stdout=b"alsa_output.pci-default\n")
        if args[0] == "pactl" and args[1] == "load-module" and args[2] == "module-null-sink":
            if "speaker" in " ".join(str(a) for a in args):
                return FakeProc(returncode=0, stdout=b"103\n")
            return FakeProc(returncode=0, stdout=b"101\n")
        if args[0] == "pactl" and args[1] == "load-module" and args[2] == "module-remap-source":
            return FakeProc(returncode=0, stdout=b"102\n")
        if args[0] == "pw-cat":
            return player_proc
        if args[0] == "pw-record":
            return recorder_proc
        return FakeProc(returncode=0)

    mic = PipeWireAudioRepository(subprocess_exec=fake_exec)
    await mic.start()
    assert mic.is_started is True
    assert ("pactl", "set-default-source", "celular_mic_source") in calls
    assert ("pactl", "set-default-sink", "celular_speaker_sink") in calls

    await mic.write_pcm(b"\x00\x01\x02\x03")
    assert player_proc.stdin.chunks == [b"\x00\x01\x02\x03"]

    speaker_pcm = await mic.read_speaker_pcm(4)
    assert speaker_pcm == b"\x07\x08\x09\x0a"

    await mic.stop()
    assert mic.is_started is False
    assert player_proc.stdin.closed is True
    assert player_proc.terminated is True
    assert recorder_proc.terminated is True
    assert ("pactl", "set-default-source", "alsa_input.pci-default") in calls
    assert ("pactl", "set-default-sink", "alsa_output.pci-default") in calls
    assert ("pactl", "unload-module", "103") in calls
    assert ("pactl", "unload-module", "102") in calls
    assert ("pactl", "unload-module", "101") in calls


async def test_pipewire_mic_rolls_back_if_remap_source_fails() -> None:
    calls: list[tuple[str, ...]] = []

    async def fake_exec(*args, **kwargs):
        calls.append(tuple(str(a) for a in args))
        if args[0] == "pactl" and args[1] == "load-module" and args[2] == "module-null-sink":
            return FakeProc(returncode=0, stdout=b"201\n")
        if args[0] == "pactl" and args[1] == "load-module" and args[2] == "module-remap-source":
            return FakeProc(returncode=1, stderr=b"erro simulado")
        return FakeProc(returncode=0)

    mic = PipeWireAudioRepository(subprocess_exec=fake_exec)
    with pytest.raises(PipeWireError):
        await mic.start()

    assert mic.is_started is False
    assert ("pactl", "unload-module", "201") in calls


async def test_pipewire_read_speaker_pcm_aligns_buffer_truncation() -> None:
    class BufferedStdout:
        def __init__(self, initial: bytes) -> None:
            self._buffer = bytearray(initial)

        async def readexactly(self, n: int) -> bytes:
            data = bytes(self._buffer[:n])
            del self._buffer[:n]
            return data

    # 11 bytes (> 4 * 2 = 8): excess = 7, alinhado a frame_bytes=4 -> remove 4, sobra 7 bytes (alinhamento preservado)
    raw = bytearray(b"ABCDEFGHIJK")
    recorder_proc = FakeProc(returncode=None)
    recorder_proc.stdout = BufferedStdout(bytes(raw))

    async def fake_exec(*args, **kwargs):
        if args[0] == "pw-record":
            return recorder_proc
        return FakeProc(returncode=None if args[0] == "pw-cat" else 0)

    mic = PipeWireAudioRepository(channels=2, subprocess_exec=fake_exec)
    await mic.start()
    data = await mic.read_speaker_pcm(4)
    # Começou em índice 4 ("E"), preservando alinhamento de 4 bytes
    assert data == b"EFGH"
    await mic.stop()
