"""Silero VAD (MIT) vía ONNX — segmentos con voz, independiente del ASR.

Cada inferencia recibe 512 muestras nuevas precedidas por las 64 anteriores
(contexto): sin ese contexto el modelo casi no detecta voz. Variantes:
- v5 oficial: entradas ``input`` (1, 576), ``state`` (2, 1, 128), ``sr``.
- v6 incluida en faster-whisper: ``input`` (1, 576), ``h`` y ``c`` (1, 1, 128).

El audio entra como generador de bloques float32 mono (RAM constante).
El VAD corre en CPU (modelo de ~2 MB; no merece VRAM).
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from pathlib import Path

import numpy as np

logger = logging.getLogger(__name__)

WINDOW_SAMPLES = 512
CONTEXT_SAMPLES = 64


class SileroVAD:
    """Detector de actividad de voz en streaming."""

    def __init__(self, model_path: Path, *, threshold_on: float = 0.5, threshold_off: float = 0.35) -> None:
        import onnxruntime as ort

        if not model_path.is_file():
            raise FileNotFoundError(f"Silero VAD no encontrado: {model_path}")
        options = ort.SessionOptions()
        options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        self.session = ort.InferenceSession(str(model_path), providers=["CPUExecutionProvider"], sess_options=options)

        inputs = {item.name: item for item in self.session.get_inputs()}
        self.mode = "state" if "state" in inputs else "lstm"
        self._has_sample_rate = "sr" in inputs
        # Tamaño del estado según el modelo; las dimensiones libres son el lote.
        self._state_shapes = {
            name: tuple(size if isinstance(size, int) else 1 for size in inputs[name].shape)
            for name in ("state", "h", "c")
            if name in inputs
        }
        self.window = WINDOW_SAMPLES
        self.reset()
        self.threshold_on = threshold_on
        self.threshold_off = threshold_off
        logger.info("Silero VAD cargado [cpu] modo=%s ventana=%d", self.mode, self.window)

    def reset(self) -> None:
        self._context = np.zeros(CONTEXT_SAMPLES, dtype=np.float32)
        self._states = {
            name: np.zeros(shape, dtype=np.float32) for name, shape in self._state_shapes.items()
        }

    def _window_prob(self, window: np.ndarray) -> float:
        samples = np.concatenate([self._context, window.astype(np.float32)])
        self._context = samples[-CONTEXT_SAMPLES:]
        feed = {"input": samples.reshape(1, -1), **self._states}
        if self._has_sample_rate:
            feed["sr"] = np.array(16000, dtype=np.int64)
        probability, *states = self.session.run(None, feed)
        self._states = dict(zip(self._state_shapes, states, strict=True))
        return float(probability.reshape(-1)[0])

    def speech_segments(
        self,
        pcm_blocks: Iterator[np.ndarray],
        *,
        sample_rate: int = 16000,
        min_speech_seconds: float = 0.25,
        min_silence_seconds: float = 0.35,
        pad_seconds: float = 0.06,
    ) -> list[tuple[float, float]]:
        """Recorre el audio en streaming y devuelve segmentos (inicio, fin) con voz."""
        self.reset()
        buffer = np.zeros(0, dtype=np.float32)
        probs: list[float] = []
        consumed = 0
        for block in pcm_blocks:
            buffer = np.concatenate([buffer, block.astype(np.float32)])
            while len(buffer) >= self.window:
                window = buffer[: self.window]
                buffer = buffer[self.window :]
                probs.append(self._window_prob(window))
                consumed += self.window

        # Histéresis sobre la serie de probabilidades.
        seconds_per_window = self.window / sample_rate
        segments: list[tuple[float, float]] = []
        speech_start: float | None = None
        silence_run = 0.0
        for index, probability in enumerate(probs):
            timestamp = index * seconds_per_window
            if probability >= self.threshold_on:
                if speech_start is None:
                    speech_start = timestamp
                silence_run = 0.0
            elif speech_start is not None:
                silence_run += seconds_per_window
                if probability < self.threshold_off and silence_run >= min_silence_seconds:
                    end = timestamp - silence_run + seconds_per_window
                    if end - speech_start >= min_speech_seconds:
                        segments.append((speech_start, end))
                    speech_start = None
                    silence_run = 0.0
        if speech_start is not None:
            end = len(probs) * seconds_per_window
            if end - speech_start >= min_speech_seconds:
                segments.append((speech_start, end))

        # Padding simétrico y fusión de adyacentes.
        padded: list[tuple[float, float]] = []
        for start, end in segments:
            start = max(0.0, start - pad_seconds)
            end = end + pad_seconds
            if padded and start <= padded[-1][1]:
                padded[-1] = (padded[-1][0], max(padded[-1][1], end))
            else:
                padded.append((start, end))
        return [(round(start, 3), round(end, 3)) for start, end in padded]
