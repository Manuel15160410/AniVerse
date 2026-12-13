"""Características de audio en streaming: RMS, picos, onsets y silencios.

- ffmpeg decodifica a PCM mono 16 kHz float32 por STDOUT y se procesa por
  bloques: la RAM usada es constante (nunca se carga el vídeo ni el audio
  completo en memoria).
- Serie de RMS por ventana (0,5 s) + onsets por saltos de energía.
- Silero VAD (módulo ``vad.py``) clasifica segmentos con voz encima de esta
  serie; aquí solo hay energía.
"""

from __future__ import annotations

import asyncio
import logging
import math
from collections.abc import Iterator
from pathlib import Path

import numpy as np

from app.services.ffmpeg_service import _CREATE_NO_WINDOW, _resolve_binary  # noqa: PLC2701
from app.config import Settings

logger = logging.getLogger(__name__)

_CHUNK_FRAMES = 16000  # 1 s de audio float32 mono (64 KB por lectura)


def iter_pcm(settings: Settings, video_path: Path, sample_rate: int = 16000) -> Iterator[np.ndarray]:
    """Generador de bloques float32 mono a ``sample_rate`` (sin shell)."""
    import asyncio

    ffmpeg = _resolve_binary(settings.ffmpeg_path)
    if not ffmpeg:
        raise RuntimeError("ffmpeg no está disponible")

    async def _run() -> list[np.ndarray]:
        process = await asyncio.create_subprocess_exec(
            ffmpeg, "-v", "error", "-i", str(video_path),
            # '0:a:0?' → tolerante a vídeos sin pista de audio (salida vacía).
            "-map", "0:a:0?", "-ac", "1", "-ar", str(sample_rate),
            "-f", "f32le", "-",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            creationflags=_CREATE_NO_WINDOW,
            limit=_CHUNK_FRAMES * 8,
        )
        blocks: list[np.ndarray] = []
        assert process.stdout is not None
        while True:
            raw = await process.stdout.read(_CHUNK_FRAMES * 4)
            if not raw:
                break
            blocks.append(np.frombuffer(raw, dtype=np.float32).copy())
        await process.wait()
        if process.returncode not in (0, None):
            stderr = (await process.stderr.read()).decode("utf-8", "replace")[:200] if process.stderr else ""
            if not blocks:
                raise RuntimeError(f"ffmpeg no pudo leer el audio: {stderr}")
        return blocks

    # El trabajo real es I/O de subprocesso; se ejecuta en un loop dedicado.
    loop = asyncio.new_event_loop()
    try:
        blocks = loop.run_until_complete(_run())
    finally:
        loop.close()
    yield from blocks


def compute_audio_series(
    settings: Settings,
    video_path: Path,
    *,
    window_seconds: float = 0.5,
    sample_rate: int = 16000,
) -> dict:
    """Serie de RMS por ventana + onsets + métricas globales (RAM constante)."""
    samples_per_window = int(sample_rate * window_seconds)
    window_rms: list[float] = []
    buffer = np.zeros(0, dtype=np.float32)

    for block in iter_pcm(settings, video_path, sample_rate):
        buffer = np.concatenate([buffer, block])
        while len(buffer) >= samples_per_window:
            chunk = buffer[:samples_per_window]
            buffer = buffer[samples_per_window:]
            rms = float(np.sqrt(np.mean(np.square(chunk))) if len(chunk) else 0.0)
            window_rms.append(rms)

    if len(buffer):
        rms = float(np.sqrt(np.mean(np.square(buffer))))
        window_rms.append(rms)

    timestamps = [round(index * window_seconds, 3) for index in range(len(window_rms))]
    onsets = detect_onsets(window_rms, window_seconds)
    series = np.asarray(window_rms, dtype=np.float64)

    global_mean = float(series.mean()) if len(series) else 0.0
    return {
        "window_seconds": window_seconds,
        "rms_series": [round(value, 6) for value in window_rms],
        "rms_timestamps": timestamps,
        "rms_mean_global": round(global_mean, 6),
        "rms_peak_global": round(float(series.max()) if len(series) else 0.0, 6),
        "onsets": onsets,
        "onset_rate_per_min": round(len(onsets) / max(0.1, (len(window_rms) * window_seconds) / 60.0), 2),
        "has_audio": len(window_rms) > 0,
    }


def detect_onsets(rms_series: list[float], window_seconds: float) -> list[float]:
    """Saltos de energía significativos (umbral adaptativo sobre la mediana)."""
    if len(rms_series) < 3:
        return []
    array = np.asarray(rms_series, dtype=np.float64)
    deltas = np.abs(np.diff(array))
    median_delta = float(np.median(deltas))
    threshold = max(median_delta * 4.0, float(np.percentile(deltas, 97)))
    onsets: list[float] = []
    last = -10.0
    for index, delta in enumerate(deltas):
        ts = round(index * window_seconds, 3)
        if delta >= threshold and ts - last >= 1.0:
            onsets.append(ts)
            last = ts
    return onsets


def scene_audio_metrics(
    rms_series: list[float],
    rms_timestamps: list[float],
    start: float,
    end: float,
) -> dict:
    """RMS medio/pico dentro de una escena (valores crudos conservados)."""
    inside = [
        value
        for ts, value in zip(rms_timestamps, rms_series, strict=False)
        if start <= ts < end
    ]
    if not inside:
        return {"rms_mean": None, "rms_peak": None}
    return {
        "rms_mean": round(math.fsum(inside) / len(inside), 6),
        "rms_peak": round(max(inside), 6),
    }
