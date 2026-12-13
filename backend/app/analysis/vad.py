"""Silero VAD (MIT) vía ONNX — segmentos con voz, independiente del ASR.

Adapta dinámicamente la variante del modelo:
- v4: entradas ``input`` (1, 576 = 64 contexto + 512), ``h``, ``c``, ``sr``.
- v5: entradas ``input`` (1, 512), ``state`` (2,1,128), ``sr``.

El audio entra como generador de bloques float32 mono (RAM constante).
El VAD corre en CPU (modelo de ~2 MB; no merece VRAM).
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from pathlib import Path

import numpy as np

logger = logging.getLogger(__name__)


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
        if "state" in inputs:  # v5
            self.mode = "v5"
            shape = inputs["input"].shape
            self.window = int(shape[1]) if isinstance(shape[1], int) else 512
            self._state = np.zeros((2, 1, 128), dtype=np.float32)
        else:  # v4 con h/c
            self.mode = "v4"
            shape = inputs["input"].shape
            self.window = int(shape[1]) if isinstance(shape[1], int) else 576
            self._h = np.zeros((2, 1, 128), dtype=np.float32)
            self._c = np.zeros((2, 1, 128), dtype=np.float32)
        self._sr = np.array(16000, dtype=np.int64)
        self.threshold_on = threshold_on
        self.threshold_off = threshold_off
        logger.info("Silero VAD cargado [cpu] modo=%s ventana=%d", self.mode, self.window)

    def reset(self) -> None:
        if self.mode == "v5":
            self._state = np.zeros((2, 1, 128), dtype=np.float32)
        else:
            self._h = np.zeros((2, 1, 128), dtype=np.float32)
            self._c = np.zeros((2, 1, 128), dtype=np.float32)

    def _window_prob(self, window: np.ndarray) -> float:
        tensor = window.astype(np.float32).reshape(1, -1)
        if self.mode == "v5":
            outputs = self.session.run(
                None, {"input": tensor, "state": self._state, "sr": self._sr}
            )
            self._state = outputs[1]
            return float(outputs[0].reshape(-1)[0])
        outputs = self.session.run(
            None, {"input": tensor, "h": self._h, "c": self._c, "sr": self._sr}
        )
        self._h, self._c = outputs[1], outputs[2]
        return float(outputs[0].reshape(-1)[0])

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
