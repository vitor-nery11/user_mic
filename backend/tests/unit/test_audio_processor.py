from __future__ import annotations

import math
from array import array

from celular_mic.services.audio_processor import AudioNoiseFilter, compute_audio_level


def _make_sine_pcm(freq_hz: float, amp: int, frames: int = 960, sample_rate: int = 48000) -> bytes:
    samples = array("h")
    for i in range(frames):
        val = int(amp * math.sin(2.0 * math.pi * freq_hz * i / sample_rate))
        samples.append(val)
        samples.append(val)
    return samples.tobytes()


def _rms(pcm_bytes: bytes) -> float:
    samples = array("h")
    samples.frombytes(pcm_bytes)
    if not samples:
        return 0.0
    return math.sqrt(sum(float(s) * float(s) for s in samples) / len(samples))


def test_noise_gate_attenuates_quiet_background_noise() -> None:
    flt = AudioNoiseFilter(sample_rate=48000, channels=2, threshold_db=-42.0, hold_ms=0.0, release_ms=20.0)
    quiet_noise = _make_sine_pcm(freq_hz=1000.0, amp=40)  # ~ -58 dBFS (abaixo do threshold)

    last_out = quiet_noise
    for _ in range(15):
        last_out = flt.process(quiet_noise)

    assert _rms(last_out) < _rms(quiet_noise) * 0.1


def test_noise_gate_keeps_speech_level_signal() -> None:
    flt = AudioNoiseFilter(sample_rate=48000, channels=2, threshold_db=-42.0)
    loud_voice = _make_sine_pcm(freq_hz=500.0, amp=8000)

    out = flt.process(loud_voice)
    assert _rms(out) > _rms(loud_voice) * 0.85


def test_highpass_attenuates_low_frequency_rumble() -> None:
    flt = AudioNoiseFilter(sample_rate=48000, channels=2, highpass_hz=80.0, threshold_db=-60.0)
    rumble = _make_sine_pcm(freq_hz=20.0, amp=8000, frames=4800)

    # Aquece o estado do filtro e mede o segundo bloco
    flt.process(rumble)
    out = flt.process(rumble)
    assert _rms(out) < _rms(rumble) * 0.4


def test_compute_audio_level_maps_silence_and_loud_signal() -> None:
    assert compute_audio_level(b"\x00\x00" * 960) == 0.0
    quiet = compute_audio_level(_make_sine_pcm(freq_hz=500.0, amp=500))
    loud = compute_audio_level(_make_sine_pcm(freq_hz=500.0, amp=16000))
    assert 0.0 < quiet < loud <= 1.0
