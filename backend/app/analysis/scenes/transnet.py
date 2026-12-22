"""TransNetV2 (ONNX, MIT) para detección de cortes de cámara.

Fuente del modelo: https://huggingface.co/elya5/transnetv2 (MIT), derivado del
repositorio original https://github.com/soCzech/TransNetV2 (MIT, T. Souček).

Entrada del ONNX: ventana de 100 fotogramas de 48x27 píxeles RGB
(salida: probabilidad de corte por fotograma). Implementación de inferencia
propiamente dicha, con ventana deslizante (stride 50), padding por reflexión
en los extremos y promediado de las zonas solapadas — el mismo enfoque del
repositorio original. La decodificación se hace con ffmpeg a 25 fps (48x27),
barata y fiel al formato de entrenamiento.
"""

from __future__ import annotations

import logging
from pathlib import Path

import cv2
import numpy as np

logger = logging.getLogger(__name__)

_WINDOW = 100
_STRIDE = 50
_THRESHOLD = 0.5
_MIN_CUT_GAP_SECONDS = 0.2


def _sigmoid(values: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-values))


class TransNetV2Detector:
    """Detector de cortes con TransNetV2 ONNX (DirectML con fallback CPU)."""

    def __init__(self, model_path: Path, *, prefer_gpu: bool = True) -> None:
        import onnxruntime as ort

        if not model_path.is_file():
            raise FileNotFoundError(f"Modelo TransNetV2 no encontrado: {model_path}")

        providers: list[str]
        if prefer_gpu and "DmlExecutionProvider" in ort.get_available_providers():
            providers = ["DmlExecutionProvider", "CPUExecutionProvider"]
            self.device = "dml-gpu"
        else:
            providers = ["CPUExecutionProvider"]
            self.device = "cpu"
        options = ort.SessionOptions()
        options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        self.session = ort.InferenceSession(str(model_path), providers=providers, sess_options=options)

        model_input = self.session.get_inputs()[0]
        self.input_name = model_input.name
        self.input_shape = list(model_input.shape)
        logger.info(
            "TransNetV2 cargado [%s] input=%s shape=%s", self.device, self.input_name, self.input_shape
        )

    def _infer_window(self, window: np.ndarray) -> np.ndarray:
        """Infiere una ventana (1,100,27,48,3) y devuelve probabilidades (100,)."""
        model_input = self.session.get_inputs()[0]
        tensor = window.astype(np.float32) if model_input.type == "tensor(float)" else window
        outputs = self.session.run(None, {self.input_name: tensor})
        predictions = np.asarray(outputs[0])

        # Formatos posibles: (1,100,2) [single, all] o (1,100,1) o (1,100).
        if predictions.ndim == 3 and predictions.shape[-1] >= 2:
            predictions = predictions[0, :, 1]
        elif predictions.ndim == 3:
            predictions = predictions[0, :, 0]
        elif predictions.ndim == 2:
            predictions = predictions[0]
        if predictions.min() < 0.0 or predictions.max() > 1.0:
            predictions = _sigmoid(predictions)
        return np.asarray(predictions, dtype=np.float64).reshape(-1)

    def detect_cut_timestamps(
        self,
        frames_dir: Path,
        *,
        video_fps: float = 25.0,
        progress_callback=None,  # noqa: ANN001 — reporte opcional de progreso
    ) -> list[float]:
        """Detecta cortes sobre los fotogramas JPEG ya extraídos a 25 fps.

        ``frames_dir`` debe contener ``f%06d.jpg`` producidos por
        ``frames.extract_frames`` con fps=25, width=48, height=27.
        """
        frame_paths = sorted(frames_dir.glob("f*.jpg"))
        total = len(frame_paths)
        if total < 2:
            return []

        # Decodificación ligera: 48x27 RGB.
        frames = np.zeros((total, 27, 48, 3), dtype=np.uint8)
        for index, path in enumerate(frame_paths):
            image = cv2.imread(str(path), cv2.IMREAD_COLOR)
            if image is None:
                image = np.zeros((27, 48, 3), dtype=np.uint8)
            else:
                image = cv2.cvtColor(cv2.resize(image, (48, 27), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2RGB)
            frames[index] = image

        # Ventanas con padding por reflexión: cubre todo el vídeo.
        pad = _WINDOW - _STRIDE
        padded = np.concatenate(
            [frames[:pad][::-1], frames, frames[-pad:][::-1]], axis=0
        )
        predictions = np.full(total, np.nan, dtype=np.float64)
        coverage = np.zeros(total, dtype=np.int32)

        window_starts = list(range(0, max(1, total - _WINDOW) + 1, _STRIDE))
        if window_starts[-1] + _WINDOW < total:
            window_starts.append(max(0, total - _WINDOW))

        for done, start in enumerate(window_starts):
            window = padded[start : start + _WINDOW]
            if window.shape[0] < _WINDOW:  # seguridad; el padding lo evita
                continue
            probs = self._infer_window(window[np.newaxis, ...])
            # Zona válida de la ventana: descarta el padding por reflexión.
            valid_lo = pad if start == 0 else 0
            valid_hi = _WINDOW if start + _WINDOW <= pad + total else pad + total - start
            for offset in range(valid_lo, min(valid_hi, _WINDOW)):
                global_index = start + offset - pad
                if 0 <= global_index < total:
                    if np.isnan(predictions[global_index]):
                        predictions[global_index] = probs[offset]
                    else:
                        predictions[global_index] += probs[offset]
                    coverage[global_index] += 1
            if progress_callback and (done % 20 == 0):
                progress_callback(done, len(window_starts))

        covered = coverage > 0
        predictions[covered] /= coverage[covered]
        predictions[~covered] = 0.0

        # Umbral + supresión de cortes demasiado próximos.
        cuts: list[float] = []
        last_cut = -10.0
        for index in range(1, total):
            if (
                predictions[index] >= _THRESHOLD
                and predictions[index - 1] < _THRESHOLD
                and (index / video_fps) - last_cut >= _MIN_CUT_GAP_SECONDS
            ):
                # El pico marca el ÚLTIMO fotograma del plano saliente.
                cuts.append(round((index + 1) / video_fps, 3))
                last_cut = index / video_fps
        return cuts
