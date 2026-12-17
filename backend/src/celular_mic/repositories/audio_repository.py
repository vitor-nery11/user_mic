from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import platform
from typing import Any, Callable

logger = logging.getLogger(__name__)


class PipeWireError(RuntimeError):
    """Erro ao configurar ou escrever/ler nos dispositivos virtuais PipeWire."""


class WindowsAudioError(RuntimeError):
    """Erro ao configurar ou usar dispositivos virtuais de áudio no Windows."""


class PipeWireAudioRepository:
    """Repositório PipeWire (Linux) para microfone virtual (Celular_Mic) e caixa virtual (Celular_Speaker)."""

    def __init__(
        self,
        sink_name: str = "celular_mic_sink",
        source_name: str = "celular_mic_source",
        description: str = "Celular_Mic",
        speaker_sink_name: str = "celular_speaker_sink",
        speaker_description: str = "Celular_Speaker",
        sample_rate: int = 48000,
        channels: int = 2,
        subprocess_exec: Callable[..., Any] | None = None,
    ) -> None:
        self._sink_name = sink_name
        self._source_name = source_name
        self._description = description
        self._speaker_sink_name = speaker_sink_name
        self._speaker_description = speaker_description
        self._sample_rate = sample_rate
        self._channels = channels
        self._exec = subprocess_exec or asyncio.create_subprocess_exec

        self._null_sink_module_id: str | None = None
        self._remap_source_module_id: str | None = None
        self._speaker_sink_module_id: str | None = None
        self._prev_default_source: str | None = None
        self._prev_default_sink: str | None = None
        self._player_proc: Any | None = None
        self._recorder_proc: Any | None = None
        self._write_lock = asyncio.Lock()
        self._read_lock = asyncio.Lock()
        self._started = False

    @property
    def is_started(self) -> bool:
        return self._started

    async def _run_pactl(self, *args: str) -> str:
        proc = await self._exec(
            "pactl",
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await proc.communicate()
        if proc.returncode != 0:
            err_msg = stderr.decode("utf-8", errors="replace").strip()
            raise PipeWireError(f"pactl {' '.join(args)} falhou ({proc.returncode}): {err_msg}")
        return stdout.decode("utf-8", errors="replace").strip()

    async def _cleanup_stale_modules(self) -> None:
        raw = await self._run_pactl("list", "short", "modules")
        targets = (self._sink_name, self._source_name, self._speaker_sink_name)
        for line in raw.splitlines():
            parts = line.split("\t")
            if len(parts) >= 3 and any(t in parts[2] for t in targets):
                with contextlib.suppress(Exception):
                    await self._run_pactl("unload-module", parts[0].strip())

    async def start(self) -> None:
        if self._started:
            return

        try:
            with contextlib.suppress(Exception):
                await self._cleanup_stale_modules()
            with contextlib.suppress(Exception):
                self._prev_default_source = await self._run_pactl("get-default-source")
            with contextlib.suppress(Exception):
                self._prev_default_sink = await self._run_pactl("get-default-sink")

            self._null_sink_module_id = await self._run_pactl(
                "load-module",
                "module-null-sink",
                f"sink_name={self._sink_name}",
                f"sink_properties=device.description={self._description}_Sink",
            )
            self._remap_source_module_id = await self._run_pactl(
                "load-module",
                "module-remap-source",
                f"master={self._sink_name}.monitor",
                f"source_name={self._source_name}",
                f"source_properties=device.description={self._description}",
            )
            self._speaker_sink_module_id = await self._run_pactl(
                "load-module",
                "module-null-sink",
                f"sink_name={self._speaker_sink_name}",
                f"sink_properties=device.description={self._speaker_description}",
            )
            self._player_proc = await self._exec(
                "pw-cat",
                "--playback",
                "--raw",
                "--latency=10ms",
                f"--rate={self._sample_rate}",
                f"--channels={self._channels}",
                "--format=s16",
                f"--target={self._sink_name}",
                "-",
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
            )
            self._recorder_proc = await self._exec(
                "pw-record",
                "--raw",
                "--latency=10ms",
                f"--rate={self._sample_rate}",
                f"--channels={self._channels}",
                "--format=s16",
                f"--target={self._speaker_sink_name}.monitor",
                "-",
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            with contextlib.suppress(Exception):
                await self._run_pactl("set-default-source", self._source_name)
            with contextlib.suppress(Exception):
                await self._run_pactl("set-default-sink", self._speaker_sink_name)
            self._started = True
            logger.info(
                "Dispositivos virtuais '%s' (entrada) e '%s' (saída) criados no PipeWire.",
                self._description,
                self._speaker_description,
            )
        except Exception:
            await self.stop()
            raise

    async def write_pcm(self, pcm_bytes: bytes) -> None:
        if not self._started or not pcm_bytes:
            return
        proc = self._player_proc
        if proc is None or proc.stdin is None or proc.returncode is not None:
            return

        async with self._write_lock:
            try:
                proc.stdin.write(pcm_bytes)
                await proc.stdin.drain()
            except (BrokenPipeError, ConnectionResetError, OSError) as exc:
                logger.warning("Canal de áudio PipeWire (mic) fechado: %s", exc)

    async def read_speaker_pcm(self, num_bytes: int = 3840) -> bytes:
        if not self._started:
            return b"\x00" * num_bytes
        proc = self._recorder_proc
        if proc is None or proc.stdout is None or proc.returncode is not None:
            return b"\x00" * num_bytes

        async with self._read_lock:
            try:
                # Descarta áudio acumulado no buffer para evitar delay crescente (> 40ms)
                buf = getattr(proc.stdout, "_buffer", None)
                if buf is not None and len(buf) > num_bytes * 2:
                    excess = len(buf) - num_bytes
                    del buf[:excess]
                data = await asyncio.wait_for(proc.stdout.readexactly(num_bytes), timeout=0.03)
                return data
            except (asyncio.TimeoutError, asyncio.IncompleteReadError, OSError):
                return b"\x00" * num_bytes

    async def _terminate_proc(self, proc: Any) -> None:
        if proc.stdin is not None:
            with contextlib.suppress(Exception):
                proc.stdin.close()
        if proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), timeout=2.0)
            except asyncio.TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
                with contextlib.suppress(Exception):
                    await proc.wait()

    async def stop(self) -> None:
        self._started = False

        if self._player_proc is not None:
            proc = self._player_proc
            self._player_proc = None
            await self._terminate_proc(proc)

        if self._recorder_proc is not None:
            proc = self._recorder_proc
            self._recorder_proc = None
            await self._terminate_proc(proc)

        if self._prev_default_source and self._prev_default_source != self._source_name:
            prev_src = self._prev_default_source
            self._prev_default_source = None
            with contextlib.suppress(Exception):
                await self._run_pactl("set-default-source", prev_src)

        if self._prev_default_sink and self._prev_default_sink != self._speaker_sink_name:
            prev_sink = self._prev_default_sink
            self._prev_default_sink = None
            with contextlib.suppress(Exception):
                await self._run_pactl("set-default-sink", prev_sink)

        for attr in ("_speaker_sink_module_id", "_remap_source_module_id", "_null_sink_module_id"):
            mod_id = getattr(self, attr)
            if mod_id is not None:
                setattr(self, attr, None)
                with contextlib.suppress(Exception):
                    await self._run_pactl("unload-module", mod_id)

        logger.info("Dispositivos virtuais '%s' e '%s' removidos do PipeWire.", self._description, self._speaker_description)


class WindowsAudioRepository:
    """Repositório de áudio para Windows usando sounddevice + driver virtual (ex.: VB-Cable)."""

    def __init__(
        self,
        sample_rate: int = 48000,
        channels: int = 2,
        mic_device_hint: str | None = None,
        speaker_device_hint: str | None = None,
        sounddevice_module: Any | None = None,
    ) -> None:
        self._sample_rate = sample_rate
        self._channels = channels
        self._mic_device_hint = mic_device_hint or os.environ.get("CELULAR_MIC_DEVICE", "CABLE Input")
        self._speaker_device_hint = speaker_device_hint or os.environ.get(
            "CELULAR_SPEAKER_DEVICE", "Stereo Mix"
        )
        self._sd = sounddevice_module
        self._out_stream: Any | None = None
        self._in_stream: Any | None = None
        self._write_lock = asyncio.Lock()
        self._read_lock = asyncio.Lock()
        self._started = False

    @property
    def is_started(self) -> bool:
        return self._started

    def _get_sd(self) -> Any:
        if self._sd is not None:
            return self._sd
        try:
            import sounddevice as sd
        except ImportError as exc:
            raise WindowsAudioError(
                "Biblioteca 'sounddevice' não instalada. Rode: pip install sounddevice"
            ) from exc
        self._sd = sd
        return sd

    def _find_device_index(self, sd: Any, hint: str, kind: str) -> int | None:
        devices = sd.query_devices()
        channel_key = "max_output_channels" if kind == "output" else "max_input_channels"
        hint_lower = hint.lower()
        for idx, dev in enumerate(devices):
            name = str(dev.get("name", ""))
            if dev.get(channel_key, 0) > 0 and hint_lower in name.lower():
                return idx
        return None

    async def start(self) -> None:
        if self._started:
            return

        sd = self._get_sd()
        mic_idx = self._find_device_index(sd, self._mic_device_hint, "output")
        if mic_idx is None:
            raise WindowsAudioError(
                f"Dispositivo virtual '{self._mic_device_hint}' não encontrado no Windows. "
                "Instale o VB-Cable (https://vb-audio.com/Cable/) ou defina CELULAR_MIC_DEVICE."
            )

        self._out_stream = sd.RawOutputStream(
            device=mic_idx,
            samplerate=self._sample_rate,
            channels=self._channels,
            dtype="int16",
        )
        self._out_stream.start()

        speaker_idx = self._find_device_index(sd, self._speaker_device_hint, "input")
        if speaker_idx is not None:
            self._in_stream = sd.RawInputStream(
                device=speaker_idx,
                samplerate=self._sample_rate,
                channels=self._channels,
                dtype="int16",
                blocksize=960,
            )
            self._in_stream.start()
            logger.info("Captura de áudio do PC ativada no dispositivo índice %s.", speaker_idx)
        else:
            logger.warning(
                "Dispositivo de captura '%s' não encontrado; apenas o microfone virtual ficará ativo.",
                self._speaker_device_hint,
            )

        self._started = True
        logger.info("Áudio Windows inicializado (saída para microfone virtual índice %s).", mic_idx)

    async def write_pcm(self, pcm_bytes: bytes) -> None:
        if not self._started or not pcm_bytes or self._out_stream is None:
            return
        async with self._write_lock:
            await asyncio.to_thread(self._out_stream.write, pcm_bytes)

    async def read_speaker_pcm(self, num_bytes: int = 3840) -> bytes:
        if not self._started or self._in_stream is None:
            return b"\x00" * num_bytes
        frames = num_bytes // (self._channels * 2)
        async with self._read_lock:
            try:
                data, _overflowed = await asyncio.to_thread(self._in_stream.read, frames)
                return bytes(data)
            except Exception:
                return b"\x00" * num_bytes

    async def stop(self) -> None:
        self._started = False
        for attr in ("_out_stream", "_in_stream"):
            stream = getattr(self, attr)
            if stream is not None:
                setattr(self, attr, None)
                with contextlib.suppress(Exception):
                    stream.stop()
                with contextlib.suppress(Exception):
                    stream.close()
        logger.info("Streams de áudio Windows encerrados.")


def create_audio_repository(system_name: str | None = None) -> PipeWireAudioRepository | WindowsAudioRepository:
    """Seleciona automaticamente o repositório de áudio conforme o sistema operacional."""
    current = (system_name or platform.system()).lower()
    if current == "linux":
        return PipeWireAudioRepository()
    if current == "windows":
        return WindowsAudioRepository()
    raise NotImplementedError(f"Sistema operacional '{current}' ainda não suportado para áudio virtual.")
