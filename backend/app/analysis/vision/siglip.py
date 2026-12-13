"""SigLIP base-patch16-224 (Apache-2.0, conversión ONNX de Xenova).

Señales semánticas RELATIVAS: los embeddings imagen/texto se comparan por
similitud coseno y se normalizan (ranking por percentil) DENTRO de cada
episodio. SigLIP no fue entrenado en anime: sus valores jamás se usan como
verdad absoluta (documentado también en la interfaz).

Estructura esperada en ``model_dir`` (descargada por model_manager):
- vision_model.onnx (371 MB) · text_model.onnx (441 MB) · tokenizer.json
- preprocessor_config.json (mean/std del preprocesado oficial)
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

import cv2
import numpy as np

from app.analysis.prompts import SEMANTIC_CATEGORIES

logger = logging.getLogger(__name__)

_PROMPTS_TOP_K = 2  # media de las mejores formulaciones por categoría
_MAX_TEXT_LENGTH = 64


def _l2_normalize(matrix: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(matrix, axis=-1, keepdims=True)
    norms[norms == 0] = 1.0
    return matrix / norms


class SiglipScorer:
    """Scorer ONNX (DirectML con fallback CPU) con multi-prompt por categoría."""

    def __init__(self, model_dir: Path, *, prefer_gpu: bool = True) -> None:
        import onnxruntime as ort
        from tokenizers import Tokenizer

        vision_path = model_dir / "vision_model.onnx"
        text_path = model_dir / "text_model.onnx"
        tokenizer_path = model_dir / "tokenizer.json"
        for required in (vision_path, text_path, tokenizer_path):
            if not required.is_file():
                raise FileNotFoundError(f"SigLIP incompleto en {model_dir}: falta {required.name}")

        providers: list[str]
        if prefer_gpu and "DmlExecutionProvider" in ort.get_available_providers():
            providers = ["DmlExecutionProvider", "CPUExecutionProvider"]
            self.device = "dml-gpu"
        else:
            providers = ["CPUExecutionProvider"]
            self.device = "cpu"
        options = ort.SessionOptions()
        options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        self.vision_session = ort.InferenceSession(str(vision_path), providers=providers, sess_options=options)
        self.text_session = ort.InferenceSession(str(text_path), providers=providers, sess_options=options)

        # Preprocesado oficial del modelo (preprocessor_config.json).
        mean, std = [0.5, 0.5, 0.5], [0.5, 0.5, 0.5]
        size = 224
        preprocessor = model_dir / "preprocessor_config.json"
        if preprocessor.is_file():
            config = json.loads(preprocessor.read_text(encoding="utf-8"))
            mean = config.get("image_mean", mean)
            std = config.get("image_std", std)
            size = int((config.get("size") or {}).get("shortest_edge", size) if isinstance(config.get("size"), dict) else config.get("size", size))
        self.mean = np.asarray(mean, dtype=np.float32).reshape(1, 3, 1, 1)
        self.std = np.asarray(std, dtype=np.float32).reshape(1, 3, 1, 1)
        self.size = size

        # Tokenizer (tokenizers, sin torch). Padding a max_length con pad id.
        self.tokenizer: Tokenizer = Tokenizer.from_file(str(tokenizer_path))
        pad_candidates = ("<pad>", "[PAD]", "</s>")
        pad_id = 1
        for token in pad_candidates:
            candidate = self.tokenizer.token_to_id(token)
            if candidate is not None:
                pad_id = candidate
                break
        self.pad_id = pad_id

        # Prompts planos: (categoria_id, prompt).
        self.prompt_index: list[tuple[str, int]] = []
        flat_prompts: list[str] = []
        for category in SEMANTIC_CATEGORIES:
            for prompt in category.prompts:
                self.prompt_index.append((category.id, len(flat_prompts)))
                flat_prompts.append(prompt)
        self.category_ids = [category.id for category in SEMANTIC_CATEGORIES]
        self.text_embeddings = _l2_normalize(self._encode_text(flat_prompts))
        logger.info(
            "SigLIP cargado [%s] prompts=%d categorías=%d", self.device, len(flat_prompts), len(self.category_ids)
        )

    # ------------------------------------------------------------------ texto
    def _encode_text(self, prompts: list[str]) -> np.ndarray:
        encodings = self.tokenizer.encode_batch(prompts)
        input_ids = np.full((len(prompts), _MAX_TEXT_LENGTH), self.pad_id, dtype=np.int64)
        attention = np.zeros((len(prompts), _MAX_TEXT_LENGTH), dtype=np.int64)
        for row, encoding in enumerate(encodings):
            ids = encoding.ids[:_MAX_TEXT_LENGTH]
            mask = encoding.attention_mask[:_MAX_TEXT_LENGTH]
            input_ids[row, : len(ids)] = ids
            attention[row, : len(mask)] = mask

        available = {item.name for item in self.text_session.get_inputs()}
        feeds: dict[str, np.ndarray] = {}
        if "input_ids" in available:
            feeds["input_ids"] = input_ids
        if "attention_mask" in available:
            feeds["attention_mask"] = attention
        if "position_ids" in available:
            feeds["position_ids"] = np.tile(
                np.arange(_MAX_TEXT_LENGTH, dtype=np.int64), (len(prompts), 1)
            )
        missing = available - set(feeds)
        if missing:
            raise RuntimeError(f"El text_model exige entradas no previstas: {sorted(missing)}")

        outputs = self.text_session.run(None, feeds)
        embeddings = np.asarray(outputs[0])
        if embeddings.ndim == 3:  # last_hidden_state → pooler aproximado por media enmascarada
            mask = attention.astype(np.float32)[..., None]
            embeddings = (embeddings * mask).sum(axis=1) / np.clip(mask.sum(axis=1), 1.0, None)
        return embeddings.reshape(len(prompts), -1).astype(np.float32)

    # ------------------------------------------------------------------ imagen
    def _preprocess(self, path: Path) -> np.ndarray:
        image = cv2.imread(str(path), cv2.IMREAD_COLOR)
        if image is None:
            raise ValueError(f"No se pudo leer el fotograma {path}")
        image = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
        height, width = image.shape[:2]
        scale = self.size / min(height, width)
        resized = cv2.resize(image, (max(1, int(round(width * scale))), max(1, int(round(height * scale)))), interpolation=cv2.INTER_LINEAR)
        height, width = resized.shape[:2]
        top, left = max(0, (height - self.size) // 2), max(0, (width - self.size) // 2)
        cropped = resized[top : top + self.size, left : left + self.size]
        if cropped.shape[0] != self.size or cropped.shape[1] != self.size:
            cropped = cv2.resize(cropped, (self.size, self.size), interpolation=cv2.INTER_LINEAR)
        array = cropped.astype(np.float32) / 255.0
        array = np.transpose(array, (2, 0, 1))[np.newaxis, ...]
        return (array - self.mean) / self.std

    def _encode_images(self, paths: list[Path], batch_size: int = 8) -> np.ndarray:
        embeddings: list[np.ndarray] = []
        vision_input_name = self.vision_session.get_inputs()[0].name
        for batch_start in range(0, len(paths), batch_size):
            batch = paths[batch_start : batch_start + batch_size]
            tensor = np.concatenate([self._preprocess(path) for path in batch], axis=0).astype(np.float32)
            outputs = self.vision_session.run(None, {vision_input_name: tensor})
            embeds = np.asarray(outputs[0])
            if embeds.ndim == 3:  # (B, tokens, D) → media de tokens como respaldo
                embeds = embeds.mean(axis=1)
            embeddings.append(embeds.reshape(len(batch), -1).astype(np.float32))
        return np.concatenate(embeddings, axis=0)

    # ------------------------------------------------------------------ API
    def score_frames(
        self,
        frame_paths: list[Path],
        *,
        batch_size: int = 8,
        progress_callback=None,  # noqa: ANN001
    ) -> list[dict]:
        """Similitud coseno imagen↔categoría; por categoría: media de top-2 prompts.

        Devuelve por fotograma: ``{"categories": {cat_id: score}, "top": (cat_id, score)}``.
        """
        if not frame_paths:
            return []
        image_embeddings = _l2_normalize(self._encode_images(frame_paths, batch_size))
        results: list[dict] = []
        for local_index in range(len(frame_paths)):
            sims = image_embeddings[local_index] @ self.text_embeddings.T  # (n_prompts,)
            category_scores: dict[str, float] = {}
            for category_id in self.category_ids:
                prompt_scores = [
                    float(sims[prompt_slot])
                    for cat, prompt_slot in self.prompt_index
                    if cat == category_id
                ]
                best = sorted(prompt_scores, reverse=True)[:_PROMPTS_TOP_K]
                category_scores[category_id] = round(sum(best) / len(best), 5) if best else 0.0
            top = max(category_scores.items(), key=lambda pair: pair[1])
            results.append({"categories": category_scores, "top": top})
            if progress_callback and (local_index % 200 == 0):
                progress_callback(local_index, len(frame_paths))
        return results

    @staticmethod
    def aggregate_scene(scores_per_frame: list[dict]) -> dict:
        """Agrega puntuaciones de varios fotogramas por escena (media y máx)."""
        if not scores_per_frame:
            return {"categories": {}, "top_category": None}
        from collections import defaultdict

        values: dict[str, list[float]] = defaultdict(list)
        for frame in scores_per_frame:
            for category_id, score in frame["categories"].items():
                values[category_id].append(score)
        categories = {
            category_id: {
                "mean": round(sum(scores) / len(scores), 5),
                "max": round(max(scores), 5),
                "frames": len(scores),
            }
            for category_id, scores in values.items()
        }
        top_category = max(categories.items(), key=lambda pair: pair[1]["mean"])[0] if categories else None
        return {"categories": categories, "top_category": top_category}
