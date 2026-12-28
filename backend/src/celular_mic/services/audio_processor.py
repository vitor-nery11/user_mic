from __future__ import annotations

import math
from array import array


class AudioNoiseFilter:
    """Filtro leve em tempo real (~0 ms de latência extra): passa-alta + noise gate suave."""

    def __init__(
        self,
        sample_rate: int = 48000,
        channels: int = 2,
        highpass_hz: float = 80.0,
        threshold_db: float = -42.0,
        hold_ms: float = 180.0,
        attack_ms: float = 5.0,
        release_ms: float = 80.0,
    ) -> None:
        self._sample_rate = sample_rate
        self._channels = max(1, channels)

        # Coeficiente do filtro passa-alta RC de 1ª ordem: y[n] = alpha * (y[n-1] + x[n] - x[n-1])
        dt = 1.0 / sample_rate
        rc = 1.0 / (2.0 * math.pi * max(1.0, highpass_hz))
        self._hp_alpha = rc / (rc + dt)
        self._prev_in = [0.0] * self._channels
        self._prev_out = [0.0] * self._channels

        # Parâmetros do Noise Gate (RMS em escala s16le 0..32768)
        self._threshold = 32768.0 * (10.0 ** (threshold_db / 20.0))
        self._hold_samples = int(sample_rate * (hold_ms / 1000.0))
        self._hold_remaining = 0
        self._attack_coeff = math.exp(-1.0 / max(1.0, sample_rate * (attack_ms / 1000.0)))
        self._release_coeff = math.exp(-1.0 / max(1.0, sample_rate * (release_ms / 1000.0)))
        self._gain = 1.0

    def reset(self) -> None:
        self._prev_in = [0.0] * self._channels
        self._prev_out = [0.0] * self._channels
        self._hold_remaining = 0
        self._gain = 1.0

    def process(self, pcm_bytes: bytes) -> bytes:
        if len(pcm_bytes) < 2:
            return pcm_bytes

        # Garante tamanho múltiplo de 2 bytes (int16)
        usable_len = len(pcm_bytes) - (len(pcm_bytes) % 2)
        samples = array("h")
        samples.frombytes(pcm_bytes[:usable_len])
        total = len(samples)
        ch = self._channels
        alpha = self._hp_alpha
        prev_in = self._prev_in
        prev_out = self._prev_out

        # 1) Passa-alta por canal + cálculo de energia (RMS) do frame
        sum_sq = 0.0
        hp = [0.0] * total
        for i in range(total):
            c = i % ch
            x = float(samples[i])
            y = alpha * (prev_out[c] + x - prev_in[c])
            prev_in[c] = x
            prev_out[c] = y
            hp[i] = y
            sum_sq += y * y

        rms = math.sqrt(sum_sq / total) if total > 0 else 0.0
        frames = total // ch
        if rms >= self._threshold:
            target_gain = 1.0
            self._hold_remaining = self._hold_samples
        elif self._hold_remaining > 0:
            target_gain = 1.0
            self._hold_remaining = max(0, self._hold_remaining - frames)
        else:
            target_gain = 0.0

        # 2) Noise gate suave (envelope por frame de amostra para evitar estalos)
        gain = self._gain
        coeff = self._attack_coeff if target_gain > gain else self._release_coeff
        for i in range(0, total, ch):
            gain = coeff * gain + (1.0 - coeff) * target_gain
            if gain < 0.0005 and target_gain == 0.0:
                gain = 0.0
            for c in range(ch):
                idx = i + c
                if idx >= total:
                    break
                val = int(hp[idx] * gain)
                if val > 32767:
                    val = 32767
                elif val < -32768:
                    val = -32768
                samples[idx] = val

        self._gain = gain
        return samples.tobytes()


def compute_audio_level(pcm_bytes: bytes, floor_db: float = -55.0, ceil_db: float = -6.0) -> float:
    """Calcula o nível normalizado (0.0..1.0) de um frame PCM s16le para VU meter."""
    usable_len = len(pcm_bytes) - (len(pcm_bytes) % 2)
    if usable_len < 2:
        return 0.0
    samples = array("h")
    samples.frombytes(pcm_bytes[:usable_len])
    total = len(samples)
    if total == 0:
        return 0.0

    # Subamostra a cada 4 amostras para manter custo de CPU desprezível.
    step = 4 if total >= 16 else 1
    sum_sq = 0.0
    count = 0
    for i in range(0, total, step):
        val = float(samples[i])
        sum_sq += val * val
        count += 1

    rms = math.sqrt(sum_sq / count) if count > 0 else 0.0
    if rms < 1.0:
        return 0.0
    db = 20.0 * math.log10(rms / 32768.0)
    if db <= floor_db:
        return 0.0
    if db >= ceil_db:
        return 1.0
    return (db - floor_db) / (ceil_db - floor_db)
