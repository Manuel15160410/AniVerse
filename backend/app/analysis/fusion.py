"""Fusión multimodal: convierte las señales de todas las etapas en fichas de
escena con puntuación EXPLICABLE.

Señales por escena (crudo conservado + normalizado por percentil del
episodio) → pesos configurables → 0-100. Las escenas SIN diálogo pueden
puntuar alto si movimiento/visión/audio lo justifican (el diálogo es una
señal más, no un requisito).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.analysis.prompts import SEMANTIC_CATEGORIES
from app.analysis.scoring import duration_signal, percentile_ranks, score_scene

_CATEGORY_LABELS = {category.id: category.label_es for category in SEMANTIC_CATEGORIES}
_CATEGORY_RELEVANCE = {category.id: category.action_relevance for category in SEMANTIC_CATEGORIES}


@dataclass
class SceneDraft:
    """Ficha de escena antes de persistir."""

    position: int
    start: float
    end: float
    duration: float
    representative_ts: float | None
    detector: str
    raw: dict[str, Any] = field(default_factory=dict)
    tags: dict[str, Any] = field(default_factory=dict)
    categories: dict[str, Any] = field(default_factory=dict)
    transcript_fragments: list[dict] = field(default_factory=list)
    combined_score: float = 0.0
    breakdown: dict[str, Any] = field(default_factory=dict)


def _overlap_fraction(seg_start: float, seg_end: float, start: float, end: float) -> float:
    overlap = min(seg_end, end) - max(seg_start, start)
    duration = end - start
    return max(0.0, overlap) / duration if duration > 0 else 0.0


def _wd14_action_raw(action_evidence: dict[str, dict]) -> float:
    """Evidencia de acción/efectos: pico de etiqueta + bonus por variedad.

    NO es un detector de acciones: son huellas visuales (motion_lines,
    explosion, sparks…) que respaldan la hipótesis de acción.
    """
    if not action_evidence:
        return 0.0
    strongest = max(evidence["score_max"] for evidence in action_evidence.values())
    distinct = sum(1 for evidence in action_evidence.values() if evidence["frames"] >= 2)
    return min(1.0, float(strongest) + 0.15 * max(0, distinct - 1))


def _semantic_raw(categories: dict[str, dict]) -> float:
    """Mejor categoría por relevancia de acción × puntuación media del modelo."""
    if not categories:
        return 0.0
    return max(
        float(data.get("mean", 0.0)) * float(_CATEGORY_RELEVANCE.get(category_id, 0.3))
        for category_id, data in categories.items()
    )


def fuse_scenes(
    *,
    scenes: list[tuple[float, float]],
    detector: str,
    motion_timestamps: list[float],
    motion_values: list[float],
    audio_series: dict,
    voice_segments: list[tuple[float, float]],
    transcript: dict,
    wd14_by_scene: dict[int, dict],
    siglip_by_scene: dict[int, dict],
    weights: dict[str, float] | None = None,
) -> list[SceneDraft]:
    """Combina todas las señales y produce las fichas con puntuación."""
    from app.analysis.audio_features import scene_audio_metrics
    from app.analysis.motion import scene_motion_metrics

    drafts: list[SceneDraft] = []
    for position, (start, end) in enumerate(scenes):
        duration = max(0.0, end - start)

        motion_metrics = scene_motion_metrics(motion_timestamps, motion_values, start, end)
        audio_metrics = scene_audio_metrics(
            audio_series.get("rms_series", []),
            audio_series.get("rms_timestamps", []),
            start,
            end,
        )
        voice_ratio = sum(
            _overlap_fraction(v_start, v_end, start, end) for v_start, v_end in voice_segments
        )

        fragments: list[dict] = []
        speech_chars = 0
        for segment in transcript.get("segments", []):
            fraction = _overlap_fraction(segment["start"], segment["end"], start, end)
            if fraction > 0.2:
                speech_chars += int(len(segment["text"]) * fraction)
                if len(fragments) < 10:
                    fragments.append(
                        {
                            "start": segment["start"],
                            "end": segment["end"],
                            "text": segment["text"],
                            "is_low_confidence": segment.get("is_low_confidence", False),
                        }
                    )

        tags = wd14_by_scene.get(position, {})
        categories = siglip_by_scene.get(position, {})

        # Fotograma representativo: el de mayor movimiento dentro de la escena
        # (fallback: centro de la escena).
        inside = [
            (ts, intensity)
            for ts, intensity in zip(motion_timestamps, motion_values, strict=False)
            if start <= ts < end
        ]
        representative_ts = round(max(inside, key=lambda pair: pair[1])[0], 3) if inside else (
            round((start + end) / 2, 3) if duration > 0 else round(start, 3)
        )

        draft = SceneDraft(
            position=position,
            start=round(start, 3),
            end=round(end, 3),
            duration=round(duration, 3),
            representative_ts=representative_ts,
            detector=detector,
            raw={
                "motion": motion_metrics,
                "audio": audio_metrics,
                "voice_ratio": round(min(1.0, voice_ratio), 4),
                "speech_chars": speech_chars,
                "wd14_action_raw": None,  # se fija abajo
                "semantic_raw": None,
            },
            tags=tags,
            categories=categories,
            transcript_fragments=fragments,
        )
        draft.raw["wd14_action_raw"] = round(_wd14_action_raw(tags.get("action_evidence", {})), 4)
        draft.raw["semantic_raw"] = round(_semantic_raw(categories.get("categories", {})), 5)
        drafts.append(draft)

    _apply_scores(drafts, weights)
    return drafts


def _apply_scores(drafts: list[SceneDraft], weights: dict[str, float] | None) -> None:
    """Normaliza señales por percentil del episodio y aplica la puntuación."""
    if not drafts:
        return

    def series(getter) -> list[float]:
        return [float(getter(draft) or 0.0) for draft in drafts]

    motion_ranks = percentile_ranks(series(lambda d: (d.raw["motion"] or {}).get("mean")))
    audio_ranks = percentile_ranks(series(lambda d: (d.raw["audio"] or {}).get("rms_peak")))
    wd14_ranks = percentile_ranks(series(lambda d: d.raw["wd14_action_raw"]))
    semantic_ranks = percentile_ranks(series(lambda d: d.raw["semantic_raw"]))
    dialog_ranks = percentile_ranks(
        series(lambda d: (d.raw["speech_chars"] or 0) / max(0.5, d.duration))
    )

    for index, draft in enumerate(drafts):
        normalized = {
            "motion": round(motion_ranks[index], 4),
            "wd14_action": round(wd14_ranks[index], 4),
            "semantic": round(semantic_ranks[index], 4),
            "audio": round(audio_ranks[index], 4),
            "dialog": round(dialog_ranks[index], 4),
            "duration": round(duration_signal(draft.duration), 4),
        }
        score, breakdown = score_scene(normalized, weights)
        draft.combined_score = score
        draft.breakdown = {
            "signals": breakdown["signals"],
            "weights_sum": breakdown.get("weights_sum"),
            "raw": draft.raw,
            "note": "Interés relativo DENTRO del episodio (percentiles). No es una probabilidad de viralidad.",
        }
