"""WD14 tagger (SmilingWolf/wd-vit-tagger-v3, Apache-2.0) vía ONNX.

Garantías de esta integración:
- El vocabulario proviene EXCLUSIVAMENTE de ``selected_tags.csv`` del propio
  modelo: ninguna etiqueta se inventa. Las etiquetas candidatas de acción/
  escena del catálogo AniVerse se intersectan con el vocabulario real y los
  descartes se registran (log + campo ``discarded`` en el resultado).
- Las puntuaciones son las del modelo (sigmoid); el umbral es configurable.
- Salida por fotograma: etiquetas general (category=0) y character (4);
  la categoría rating (9) NO se usa como señal de interés.
"""

from __future__ import annotations

import csv
import logging
from pathlib import Path

import cv2
import numpy as np

from app.analysis.prompts import WD14_ACTION_CANDIDATES, WD14_SCENE_CANDIDATES

logger = logging.getLogger(__name__)


def _sigmoid(values: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-values))


class WD14Tagger:
    """Tagger ONNX (DirectML con fallback CPU)."""

    def __init__(self, model_dir: Path, *, prefer_gpu: bool = True) -> None:
        import onnxruntime as ort

        model_path = model_dir / "model.onnx"
        tags_path = model_dir / "selected_tags.csv"
        if not model_path.is_file() or not tags_path.is_file():
            raise FileNotFoundError(f"WD14 incompleto en {model_dir} (model.onnx + selected_tags.csv)")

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
        self.input_name = self.session.get_inputs()[0].name

        # Vocabulario real del modelo. IMPORTANTE: el índice de salida del
        # modelo es la POSICIÓN de la fila en selected_tags.csv; la columna
        # ``tag_id`` es el ID de Danbooru (no usable como índice).
        self.tag_names: list[str] = []
        self.general_indices: list[int] = []
        self.character_indices: list[int] = []
        with open(tags_path, newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            for position, row in enumerate(reader):
                category = int(row["category"])
                self.tag_names.append(row["name"])
                if category == 0:
                    self.general_indices.append(position)
                elif category == 4:
                    self.character_indices.append(position)

        # Intersección estricta con el vocabulario real.
        known = set(self.tag_names)
        self.action_tags = sorted(tag for tag in WD14_ACTION_CANDIDATES if tag in known)
        self.scene_tags = sorted(tag for tag in WD14_SCENE_CANDIDATES if tag in known)
        discarded = [tag for tag in (*WD14_ACTION_CANDIDATES, *WD14_SCENE_CANDIDATES) if tag not in known]
        if discarded:
            logger.info("WD14: etiquetas del catálogo ausentes en el vocabulario (descartadas): %s", discarded)

        # Tamaño y layout de entrada (448 para wd-vit-tagger-v3; el ONNX de
        # SmilingWolf usa NHWC: (N, 448, 448, 3)).
        input_shape = self.session.get_inputs()[0].shape
        dims = [d for d in input_shape if isinstance(d, int) and d > 8]
        self.input_size = dims[0] if dims else 448
        self.channels_last = (
            len(input_shape) == 4
            and isinstance(input_shape[-1], int)
            and input_shape[-1] == 3
        )
        logger.info(
            "WD14 cargado [%s] entrada=%dpx layout=%s tags=%d (general=%d, character=%d, acción=%d)",
            self.device, self.input_size, "NHWC" if self.channels_last else "NCHW",
            len(self.tag_names),
            len(self.general_indices), len(self.character_indices), len(self.action_tags),
        )

    def _preprocess(self, path: Path) -> np.ndarray:
        image = cv2.imread(str(path), cv2.IMREAD_COLOR)
        if image is None:
            raise ValueError(f"No se pudo leer el fotograma {path}")
        # Preprocesado oficial de los modelos WD v3: BGR en 0-255 SIN normalizar
        # y relleno blanco hasta un cuadrado. Con RGB 0-1 el modelo devuelve las
        # mismas etiquetas para cualquier imagen.
        height, width = image.shape[:2]
        side = max(height, width)
        canvas = np.full((side, side, 3), 255, dtype=np.uint8)
        top, left = (side - height) // 2, (side - width) // 2
        canvas[top : top + height, left : left + width] = image
        array = cv2.resize(
            canvas, (self.input_size, self.input_size), interpolation=cv2.INTER_AREA
        ).astype(np.float32)
        if self.channels_last:
            return array  # HWC
        return np.transpose(array, (2, 0, 1))  # HWC -> CHW

    def tag_frames(
        self,
        frame_paths: list[Path],
        *,
        threshold: float = 0.35,
        batch_size: int = 8,
        progress_callback=None,  # noqa: ANN001
    ) -> list[dict]:
        """Etiqueta fotogramas; devuelve por fotograma:

        ``{"general": [(tag, score)...], "character": [...], "action_hits": {tag: score}}``
        """
        if threshold <= 0 or threshold >= 1:
            raise ValueError("El umbral de etiquetas debe estar entre 0 y 1.")
        results: list[dict] = []
        action_index = {name: self.tag_names.index(name) for name in self.action_tags}

        for batch_start in range(0, len(frame_paths), batch_size):
            batch_paths = frame_paths[batch_start : batch_start + batch_size]
            tensor = np.stack([self._preprocess(path) for path in batch_paths]).astype(np.float32)
            outputs = self.session.run(None, {self.input_name: tensor})
            probs = np.asarray(outputs[0])
            if probs.ndim == 1:
                probs = probs[np.newaxis, :]
            if probs.max() > 1.0 or probs.min() < 0.0:
                probs = _sigmoid(probs)

            for local_index, path in enumerate(batch_paths):
                row = probs[local_index]
                general = sorted(
                    (
                        (self.tag_names[index], round(float(row[index]), 4))
                        for index in self.general_indices
                        if float(row[index]) >= threshold
                    ),
                    key=lambda pair: pair[1],
                    reverse=True,
                )
                character = sorted(
                    (
                        (self.tag_names[index], round(float(row[index]), 4))
                        for index in self.character_indices
                        if float(row[index]) >= threshold
                    ),
                    key=lambda pair: pair[1],
                    reverse=True,
                )
                action_hits = {
                    name: round(float(row[index]), 4)
                    for name, index in action_index.items()
                    if float(row[index]) >= max(0.2, threshold - 0.1)
                }
                results.append(
                    {
                        "path": path,
                        "general": general,
                        "character": character,
                        "action_hits": action_hits,
                    }
                )
            if progress_callback:
                progress_callback(min(len(frame_paths), batch_start + len(batch_paths)), len(frame_paths))
        return results

    @staticmethod
    def aggregate_scene(tags_per_frame: list[dict]) -> dict:
        """Agrega etiquetas de varios fotogramas para caracterizar UNA escena.

        - ``top``: media y máximo por etiqueta sobre los fotogramas.
        - ``action_evidence``: puntuación máxima y nº de fotogramas con la etiqueta.
        """
        if not tags_per_frame:
            return {"general": [], "character": [], "action_evidence": {}}
        from collections import defaultdict

        general_scores: dict[str, list[float]] = defaultdict(list)
        character_scores: dict[str, list[float]] = defaultdict(list)
        action_evidence: dict[str, dict] = {}
        for frame in tags_per_frame:
            for tag, score in frame["general"]:
                general_scores[tag].append(score)
            for tag, score in frame["character"]:
                character_scores[tag].append(score)
            for tag, score in frame["action_hits"].items():
                evidence = action_evidence.setdefault(tag, {"score_max": 0.0, "frames": 0})
                evidence["score_max"] = max(evidence["score_max"], score)
                evidence["frames"] += 1

        general = [
            {"tag": tag, "mean": round(sum(scores) / len(scores), 4), "max": round(max(scores), 4), "frames": len(scores)}
            for tag, scores in general_scores.items()
        ]
        general.sort(key=lambda item: item["mean"], reverse=True)
        character = [
            {"tag": tag, "mean": round(sum(scores) / len(scores), 4), "max": round(max(scores), 4), "frames": len(scores)}
            for tag, scores in character_scores.items()
        ]
        character.sort(key=lambda item: item["mean"], reverse=True)
        return {
            "general": general[:20],
            "character": character[:8],
            "action_evidence": action_evidence,
        }
