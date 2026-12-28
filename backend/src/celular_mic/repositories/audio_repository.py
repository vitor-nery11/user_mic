from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import platform
import threading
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
    """Repositório de áudio para Windows usando sounddevice (VB-Cable) e WASAPI loopback (PyAudioWPatch)."""

    def __init__(
        self,
        sample_rate: int = 48000,
        channels: int = 2,
        mic_device_hint: str | None = None,
        speaker_device_hint: str | None = None,
        sounddevice_module: Any | None = None,
        pyaudio_module: Any | None = None,
    ) -> None:
        self._sample_rate = sample_rate
        self._channels = channels
        self._mic_device_hint = mic_device_hint or os.environ.get("CELULAR_MIC_DEVICE")
        env_speaker = os.environ.get("CELULAR_SPEAKER_DEVICE")
        self._explicit_speaker_hint = speaker_device_hint if speaker_device_hint is not None else env_speaker
        self._speaker_device_hint = self._explicit_speaker_hint or "Stereo Mix"
        self._sd = sounddevice_module
        self._sd_injected = sounddevice_module is not None
        self._pyaudio_mod = pyaudio_module
        self._out_stream: Any | None = None
        self._in_stream: Any | None = None
        self._pa: Any | None = None
        self._loopback_stream: Any | None = None
        self._loopback_resampler: Any | None = None
        self._loopback_rate: int = sample_rate
        self._loopback_channels: int = channels
        self._loopback_lock = threading.Lock()
        self._loopback_buffer = bytearray()
        self._max_loopback_bytes = sample_rate * channels * 2 // 10  # ~100ms máx em buffer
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

    def _get_pyaudio_module(self) -> Any | None:
        if self._pyaudio_mod is not None:
            return self._pyaudio_mod
        # Em testes que injetam FakeSoundDevice sem pyaudio_module, mantém isolamento.
        if self._sd_injected:
            return None
        try:
            import pyaudiowpatch as pyaudio
        except ImportError:
            return None
        self._pyaudio_mod = pyaudio
        return pyaudio

    def _hostapi_priority(self, sd: Any, dev: dict[str, Any]) -> int:
        hostapi_idx = dev.get("hostapi")
        if hostapi_idx is None:
            return 2
        try:
            hostapis = sd.query_hostapis()
            name = str(hostapis[hostapi_idx].get("name", "")).lower()
        except Exception:
            return 2
        if "wasapi" in name:
            return 0
        if "mme" in name:
            return 1
        if "directsound" in name:
            return 3
        return 2

    def _find_device_index(
        self,
        sd: Any,
        hint: str,
        kind: str,
        exclude_hints: tuple[str, ...] = (),
    ) -> int | None:
        devices = sd.query_devices()
        channel_key = "max_output_channels" if kind == "output" else "max_input_channels"
        hint_lower = hint.lower()
        excludes = tuple(h.lower() for h in exclude_hints)
        candidates: list[tuple[int, int]] = []
        for idx, dev in enumerate(devices):
            name = str(dev.get("name", ""))
            name_lower = name.lower()
            if (
                dev.get(channel_key, 0) > 0
                and hint_lower in name_lower
                and not any(ex in name_lower for ex in excludes)
            ):
                candidates.append((self._hostapi_priority(sd, dev), idx))
        if not candidates:
            return None
        candidates.sort(key=lambda item: (item[0], item[1]))
        return candidates[0][1]

    def _find_mic_output_index(self, sd: Any) -> int | None:
        if self._mic_device_hint:
            return self._find_device_index(sd, self._mic_device_hint, "output")
        idx = self._find_device_index(sd, "CABLE Input", "output")
        if idx is not None:
            return idx
        # No Windows em português, "CABLE Input" pode aparecer como
        # "Alto-falantes (2- VB-Audio Virtual Cable)".
        return self._find_device_index(
            sd,
            "VB-Audio Virtual Cable",
            "output",
            exclude_hints=("cable in 16",),
        )

    def _select_loopback_device(self, pa: Any, pyaudio_mod: Any, hint: str | None) -> dict[str, Any] | None:
        loopbacks = list(pa.get_loopback_device_info_generator())
        if not loopbacks:
            return None

        if hint:
            hint_lower = hint.lower()
            for dev in loopbacks:
                if hint_lower in str(dev.get("name", "")).lower():
                    return dev
            return None

        wasapi_info = pa.get_host_api_info_by_type(pyaudio_mod.paWASAPI)
        default_out = pa.get_device_info_by_index(wasapi_info["defaultOutputDevice"])
        default_name = str(default_out.get("name", ""))

        # Evita realimentar o próprio áudio do microfone virtual (CABLE Input / VB-Audio) no celular.
        mic_hint_lower = (self._mic_device_hint or "cable input").lower()
        if mic_hint_lower in default_name.lower():
            non_cable = [
                dev for dev in loopbacks if "cable" not in str(dev.get("name", "")).lower()
            ]
            if non_cable:
                logger.warning(
                    "Saída padrão do Windows está em '%s' (cabo virtual); usando loopback '%s'.",
                    default_name,
                    non_cable[0].get("name"),
                )
                return non_cable[0]

        for dev in loopbacks:
            if default_name.lower() in str(dev.get("name", "")).lower():
                return dev
        return loopbacks[0]

    def _convert_loopback_pcm(self, in_data: bytes) -> bytes:
        if (
            self._loopback_rate == self._sample_rate
            and self._loopback_channels == self._channels
        ):
            return in_data

        if self._loopback_resampler is None:
            from av import AudioResampler

            self._loopback_resampler = AudioResampler(
                format="s16",
                layout="stereo" if self._channels == 2 else "mono",
                rate=self._sample_rate,
            )

        from av import AudioFrame

        src_layout = "stereo" if self._loopback_channels == 2 else "mono"
        samples = len(in_data) // (self._loopback_channels * 2)
        if samples <= 0:
            return b""
        frame = AudioFrame(format="s16", layout=src_layout, samples=samples)
        frame.planes[0].update(in_data[: samples * self._loopback_channels * 2])
        frame.sample_rate = self._loopback_rate
        sample_width = self._channels * 2
        chunks = [
            bytes(res.planes[0])[: res.samples * sample_width]
            for res in self._loopback_resampler.resample(frame)
        ]
        return b"".join(chunks)

    def _start_wasapi_loopback(self, hint: str | None) -> bool:
        pyaudio_mod = self._get_pyaudio_module()
        if pyaudio_mod is None:
            return False

        pa = None
        try:
            pa = pyaudio_mod.PyAudio()
            target = self._select_loopback_device(pa, pyaudio_mod, hint)
            if target is None:
                pa.terminate()
                return False

            src_rate = int(target.get("defaultSampleRate", self._sample_rate))
            src_channels = max(1, min(2, int(target.get("maxInputChannels", self._channels))))
            self._loopback_rate = src_rate
            self._loopback_channels = src_channels
            self._loopback_resampler = None
            frames_per_buffer = max(256, src_rate // 50)
            pa_continue = pyaudio_mod.paContinue

            def _callback(in_data: bytes, _frame_count: int, _time_info: Any, _status: int) -> tuple[None, int]:
                if in_data:
                    converted = self._convert_loopback_pcm(in_data)
                    if converted:
                        with self._loopback_lock:
                            self._loopback_buffer.extend(converted)
                            if len(self._loopback_buffer) > self._max_loopback_bytes:
                                excess = len(self._loopback_buffer) - self._max_loopback_bytes
                                del self._loopback_buffer[:excess]
                return (None, pa_continue)

            stream = pa.open(
                format=pyaudio_mod.paInt16,
                channels=src_channels,
                rate=src_rate,
                input=True,
                input_device_index=int(target["index"]),
                frames_per_buffer=frames_per_buffer,
                stream_callback=_callback,
            )
            stream.start_stream()
            self._pa = pa
            self._loopback_stream = stream
            logger.info(
                "Captura de áudio do PC ativada via WASAPI Loopback: '%s' (%d Hz, %d ch).",
                target.get("name"),
                src_rate,
                src_channels,
            )
            return True
        except Exception as exc:
            logger.warning("Falha ao iniciar WASAPI Loopback (%s); tentando fallback.", exc)
            if pa is not None:
                with contextlib.suppress(Exception):
                    pa.terminate()
            return False

    async def start(self) -> None:
        if self._started:
            return

        sd = self._get_sd()
        mic_idx = self._find_mic_output_index(sd)
        if mic_idx is None:
            target_label = self._mic_device_hint or "CABLE Input"
            raise WindowsAudioError(
                f"Dispositivo virtual '{target_label}' não encontrado no Windows. "
                "Instale o VB-Cable (https://vb-audio.com/Cable/) ou defina CELULAR_MIC_DEVICE."
            )

        self._out_stream = sd.RawOutputStream(
            device=mic_idx,
            samplerate=self._sample_rate,
            channels=self._channels,
            dtype="int16",
            blocksize=480,
            latency=0.01,
        )
        self._out_stream.start()

        speaker_ready = False
        if self._explicit_speaker_hint:
            speaker_idx = self._find_device_index(sd, self._explicit_speaker_hint, "input")
            if speaker_idx is not None:
                self._in_stream = sd.RawInputStream(
                    device=speaker_idx,
                    samplerate=self._sample_rate,
                    channels=self._channels,
                    dtype="int16",
                    blocksize=960,
                )
                self._in_stream.start()
                speaker_ready = True
                logger.info("Captura de áudio do PC ativada no dispositivo índice %s.", speaker_idx)
            else:
                speaker_ready = self._start_wasapi_loopback(self._explicit_speaker_hint)
        else:
            speaker_ready = self._start_wasapi_loopback(None)
            if not speaker_ready:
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
                    speaker_ready = True
                    logger.info("Captura de áudio do PC ativada no dispositivo índice %s.", speaker_idx)

        if not speaker_ready:
            logger.warning(
                "Dispositivo de captura '%s' não encontrado; apenas o microfone virtual ficará ativo.",
                self._speaker_device_hint,
            )

        self._started = True
        mic_dev_name = str(sd.query_devices()[mic_idx].get("name", ""))
        out_latency = getattr(self._out_stream, "latency", None)
        logger.info(
            "Áudio Windows inicializado (saída para microfone virtual índice %s: '%s', latência=%s).",
            mic_idx,
            mic_dev_name,
            f"{out_latency * 1000:.0f}ms" if isinstance(out_latency, (int, float)) else "n/a",
        )

    async def write_pcm(self, pcm_bytes: bytes) -> None:
        if not self._started or not pcm_bytes or self._out_stream is None:
            return
        async with self._write_lock:
            await asyncio.to_thread(self._out_stream.write, pcm_bytes)

    async def read_speaker_pcm(self, num_bytes: int = 3840) -> bytes:
        if not self._started:
            return b"\x00" * num_bytes

        if self._loopback_stream is not None:
            with self._loopback_lock:
                if len(self._loopback_buffer) >= num_bytes:
                    chunk = bytes(self._loopback_buffer[:num_bytes])
                    del self._loopback_buffer[:num_bytes]
                    return chunk
                if self._loopback_buffer:
                    chunk = bytes(self._loopback_buffer)
                    self._loopback_buffer.clear()
                    return chunk + b"\x00" * (num_bytes - len(chunk))
            return b"\x00" * num_bytes

        if self._in_stream is None:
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

        if self._loopback_stream is not None:
            stream = self._loopback_stream
            self._loopback_stream = None
            with contextlib.suppress(Exception):
                stream.stop_stream()
            with contextlib.suppress(Exception):
                stream.close()

        if self._pa is not None:
            pa = self._pa
            self._pa = None
            with contextlib.suppress(Exception):
                pa.terminate()

        with self._loopback_lock:
            self._loopback_buffer.clear()
        self._loopback_resampler = None
        logger.info("Streams de áudio Windows encerrados.")


def create_audio_repository(system_name: str | None = None) -> PipeWireAudioRepository | WindowsAudioRepository:
    """Seleciona automaticamente o repositório de áudio conforme o sistema operacional."""
    current = (system_name or platform.system()).lower()
    if current == "linux":
        return PipeWireAudioRepository()
    if current == "windows":
        return WindowsAudioRepository()
    raise NotImplementedError(f"Sistema operacional '{current}' ainda não suportado para áudio virtual.")
