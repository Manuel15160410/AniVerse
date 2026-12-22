"""Construcción y puntuación de candidatos a Short (Fase 4).

A partir de los momentos (``grouping``) se generan ventanas de escenas cuya
duración se aproxima al objetivo configurado, se ajustan los puntos de corte
(buscar inicios/fines «amables»: poca acción y sin voz cortada) y se puntúa
cada candidato de 0 a 100 con desglose explicable.

Política clave: la calidad manda. Un candidato de 35 s interesante se prefiere
a uno de 60 s rellenado; ``duration_fit`` refleja la cercanía al objetivo sin
sobrepenalizar un material bueno pero más corto.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.analysis.scoring import percentile_ranks
from app.shorts.grouping import Moment, SceneLite, compute_join

SIGNAL_LABELS_ES = {
    "scene_quality": "Calidad de las escenas",
    "narrative_continuity": "Continuidad narrativa",
    "motion_intensity": "Intensidad de movimiento",
    "audio_energy": "Energía de audio",
    "dialog_relevance": "Diálogo relevante",
    "start_quality": "Calidad del inicio",
    "end_quality": "Calidad del final",
    "duration_fit": "Ajuste a la duración objetivo",
}

DEFAULT_CANDIDATE_WEIGHTS: dict[str, float] = {
    "scene_quality": 0.24,
    "narrative_continuity": 0.07,
    "motion_intensity": 0.07,
    "audio_energy": 0.07,
    "dialog_relevance": 0.30,
    "start_quality": 0.06,
    "end_quality": 0.06,
    "duration_fit": 0.13,
}

#: Presets de duración objetivo (s) — el predeterminado es 60.
DURATION_PRESETS: dict[str, int] = {
    "corto": 30,
    "medio": 45,
    "estandar": 60,
    "largo": 75,
    "extendido": 90,
}
DEFAULT_TARGET_SECONDS = 60
DEFAULT_MIN_SECONDS = 15
DEFAULT_MAX_SECONDS = 90

#: Fuerza de diálogo por segundo que ya se considera excelente.
STAKES_PER_SECOND = 0.05

#: Percentil de calidad que marca un clímax, y cuánto puede alargarse el clip
#: sobre el objetivo para no cortarlo.
CLIMAX_QUALITY = 0.7
CLIMAX_STRETCH = 1.3

#: Solape máximo (fracción del candidato) respecto a uno mejor ya aceptado.
MAX_OVERLAP_FRACTION = 0.20


@dataclass
class CutPoint:
    """Punto de corte ajustado con su motivo y confianza (0-1)."""

    kind: str  # "start" | "end"
    seconds: float
    original: float
    confidence: float
    reason: str


@dataclass
class CandidateDraft:
    """Candidato a Short antes de persistir."""

    scenes: list[SceneLite]
    start: float
    end: float
    cut_start: CutPoint
    cut_end: CutPoint
    narrative_continuity: float
    score: float = 0.0
    breakdown: dict = field(default_factory=dict)
    overlap_penalty: float = 0.0

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)

    @property
    def scene_ids(self) -> list[str]:
        return [scene.id for scene in self.scenes]


# --------------------------------------------------------------------- cortes


def _is_in_voice(ts: float, voice_segments: list[tuple[float, float]], margin: float = 0.25) -> bool:
    return any(seg_start - margin <= ts <= seg_end + margin for seg_start, seg_end in voice_segments)


def find_cut_point(
    boundary: str,
    edge_scene: SceneLite,
    motion_timestamps: list[float],
    motion_values: list[float],
    voice_segments: list[tuple[float, float]],
    *,
    search_window: float = 1.5,
) -> CutPoint:
    """Busca un punto de corte «amable» cerca del borde del candidato.

    Criterios: mínimo local de movimiento y no solaparse con voz (VAD). Si el
    material no ofrece nada mejor, se conserva la frontera original (confianza
    0,5) y el motivo lo explica.
    """
    original = edge_scene.start if boundary == "start" else edge_scene.end
    inside = [
        (ts, value)
        for ts, value in zip(motion_timestamps, motion_values, strict=False)
        if (
            boundary == "start"
            and edge_scene.start - 0.1 <= ts <= edge_scene.start + search_window
        )
        or (
            boundary == "end"
            and edge_scene.end - search_window <= ts <= edge_scene.end + 0.1
        )
    ]
    if not inside:
        return CutPoint(boundary, round(original, 3), round(original, 3), 0.5, "Sin muestreo de movimiento cerca del borde; se conserva la frontera.")

    quiet = [(ts, value) for ts, value in inside if not _is_in_voice(ts, voice_segments)]
    pool = quiet or inside
    best_ts, best_value = min(pool, key=lambda pair: pair[1])
    mean_value = sum(value for _, value in inside) / len(inside)
    if quiet and best_value <= mean_value * 0.75:
        confidence = 0.9
        reason = "Mínimo de movimiento dentro del borde sin voz activa (VAD)."
    elif quiet:
        confidence = 0.7
        reason = "Punto sin voz dentro del borde; movimiento similar al medio local."
    else:
        best_ts = original
        confidence = 0.5
        reason = "Hay voz cerca del borde; se conserva la frontera original para no cortar diálogo."
    return CutPoint(boundary, round(float(best_ts), 3), round(original, 3), confidence, reason)


def snap_to_phrases(
    draft: "CandidateDraft",
    phrases: list[tuple[float, float]],
    *,
    max_seconds: float,
    excluded: list[tuple[float, float]] | None = None,
    reach: float = 2.5,
) -> None:
    """Mueve los cortes para que ninguna frase empiece o acabe a medias.

    Se prefiere incluir la frase entera; si queda lejos, si el clip se pasaría
    de largo o si invade el opening o una cortinilla, se deja fuera.
    """

    def blocked(start: float, end: float) -> bool:
        return any(start < b and a < end for a, b in excluded or [])

    for start, end in phrases:
        if start < draft.start - 0.05 and end > draft.start + 0.1:
            wider = max(0.0, start - 0.15)
            if (
                draft.start - wider <= reach
                and draft.end - wider <= max_seconds
                and not blocked(wider, draft.start)
            ):
                draft.start = round(wider, 3)
            elif end - draft.start <= reach:
                draft.start = round(end + 0.05, 3)
            break
    for start, end in reversed(phrases):
        if start < draft.end - 0.1 and end > draft.end - 0.05:
            wider = end + 0.25
            if (
                wider - draft.end <= reach
                and wider - draft.start <= max_seconds
                and not blocked(draft.end, wider)
            ):
                draft.end = round(wider, 3)
            elif draft.end - start <= reach:
                draft.end = round(start - 0.05, 3)
            break
    for cut, seconds in ((draft.cut_start, draft.start), (draft.cut_end, draft.end)):
        if abs(cut.seconds - seconds) > 1e-6:
            cut.seconds = seconds
            cut.reason = "Ajustado para no partir una frase."


# ------------------------------------------------------------------- ventanas


def _window_scores(scenes: list[SceneLite]) -> float:
    return sum(scene.combined_score for scene in scenes) / max(1, len(scenes))


def build_windows_for_moment(
    moment: Moment,
    *,
    target_seconds: float,
    min_seconds: float,
    max_seconds: float,
) -> list[list[SceneLite]]:
    """Ventanas candidatas de escenas dentro de un momento.

    - Momento que no pasa del objetivo (+10 %) → ventana completa.
    - Momento más largo → el tramo de 75-110 % del objetivo con mejor
      puntuación media de escena.
    """
    scenes = moment.scenes
    duration = moment.duration
    windows: list[list[SceneLite]] = []
    upper = min(max_seconds, target_seconds * 1.1)
    if duration <= upper:
        windows.append(list(scenes))
    else:
        best: list[SceneLite] | None = None
        best_key: tuple[float, float] | None = None
        for start_index in range(len(scenes)):
            accumulated: list[SceneLite] = []
            for end_index in range(start_index, len(scenes)):
                accumulated.append(scenes[end_index])
                total = accumulated[-1].end - accumulated[0].start
                if total >= min_seconds:
                    # Cerca del objetivo manda la calidad; fuera, la duración.
                    near = target_seconds * 0.75 <= total <= upper
                    deviation = 0.0 if near else abs(total - target_seconds)
                    key = (deviation, -_window_scores(accumulated))
                    if best_key is None or key < best_key:
                        best_key = key
                        best = list(accumulated)
                if total >= target_seconds * 1.35:
                    break
        if best is not None and best not in windows:
            windows.append(best)
    return windows


def sliding_windows(
    scenes: list[SceneLite],
    phrases: list[tuple[float, float]],
    *,
    target_seconds: float,
    min_seconds: float,
    max_seconds: float,
    limit: int = 40,
    strengths: list[float] | None = None,
) -> list[list[SceneLite]]:
    """Mejores tramos de duración cercana al objetivo en todo el episodio.

    Un combate o una conversación encadena planos muy distintos entre sí, así
    que agrupar por parecido deja trozos de pocos segundos. Aquí se prueban
    todos los tramos continuos y se premia: calidad de las escenas, diálogo (más
    cuanto más hay en juego en lo que se dice: ``strengths``, 0-1 por frase),
    empezar con gancho, no cortar en pleno clímax, y que los bordes caigan en un
    cambio de situación sin partir una frase.
    """
    low = max(min_seconds, target_seconds * 0.85)
    high = min(max_seconds, target_seconds * 1.1)
    ordered = sorted(scenes, key=lambda scene: scene.start)
    count = len(ordered)
    if high < low or not count:
        return []

    def cuts_speech(boundary: float, before: float, after: float) -> bool:
        """¿Parte una frase, o se queda pegado a la réplica anterior/siguiente?"""
        return any(start - after < boundary < end + before for start, end in phrases)

    # Limpieza de cada frontera: 1 = cambio claro de situación y nadie hablando.
    breaks = [1.0]
    for left, right in zip(ordered, ordered[1:]):
        gap = right.start - left.end > 0.6
        breaks.append(1.0 if gap else 1.0 - compute_join(left, right, []).score)
    breaks.append(1.0)
    bad_start = [cuts_speech(scene.start, 0.6, -0.1) for scene in ordered]
    bad_end = [cuts_speech(scene.end, -0.1, 2.0) for scene in ordered]
    quality = percentile_ranks([scene.combined_score for scene in ordered])

    hooks = []
    for index, scene in enumerate(ordered):
        opening = [i for i in range(index, count) if ordered[i].start < scene.start + 5.0]
        hooks.append(sum(quality[i] for i in opening) / len(opening))

    # Intensidad de lo que viene justo después: si es alta, el clip se queda
    # sin el desenlace.
    aftermath = []
    for index, scene in enumerate(ordered):
        following = [
            i for i in range(index + 1, count)
            if ordered[i].start < scene.end + 6.0 and ordered[i].start - ordered[i - 1].end <= 0.6
        ]
        aftermath.append(sum(quality[i] for i in following) / len(following) if following else 0.0)
    values = strengths if strengths and len(strengths) == len(phrases) else [0.4] * len(phrases)

    ranked: list[tuple[float, int, int]] = []
    for first in range(count):
        weighted = 0.0
        for last in range(first, count):
            if last > first and ordered[last].start - ordered[last - 1].end > 0.6:
                break  # opening, cortinilla o hueco: no es metraje continuo
            weighted += quality[last] * ordered[last].duration
            start, end = ordered[first].start, ordered[last].end
            duration = end - start
            if duration > high:
                break
            if duration < low:
                continue
            spoken = sum(max(0.0, min(end, b) - max(start, a)) for a, b in phrases)
            stakes = sum(value for value, (a, b) in zip(values, phrases) if start <= a and b <= end)
            score = (
                0.5 * weighted / duration
                + 0.15 * min(1.0, spoken / (duration * 0.4))
                + 0.3 * min(1.0, stakes / (duration * STAKES_PER_SECOND))
                - 0.2 * max(0.0, aftermath[last] - 0.5)
                + 0.1 * (breaks[first] + breaks[last + 1])
                # Los primeros segundos deciden si alguien se queda a verlo.
                + 0.15 * (hooks[first] - 0.5)
                - 0.25 * (bad_start[first] + bad_end[last])
            )
            ranked.append((score, first, last))

    ranked.sort(reverse=True)
    chosen: list[tuple[int, int]] = []
    for _, first, last in ranked:
        # Si justo después viene lo más intenso, el clip llega hasta el desenlace.
        while (
            last + 1 < count
            and aftermath[last] >= CLIMAX_QUALITY
            and ordered[last + 1].start - ordered[last].end <= 0.6
            and ordered[last + 1].end - ordered[first].start <= min(max_seconds, target_seconds * CLIMAX_STRETCH)
        ):
            last += 1
        start, end = ordered[first].start, ordered[last].end
        if any(
            _overlap_fraction(start, end, ordered[a].start, ordered[b].end) > 0.1 for a, b in chosen
        ):
            continue
        chosen.append((first, last))
        if len(chosen) >= limit:
            break
    return [ordered[first : last + 1] for first, last in chosen]


def draft_candidates_from_moments(
    moments: list[Moment],
    *,
    target_seconds: float = DEFAULT_TARGET_SECONDS,
    min_seconds: float = DEFAULT_MIN_SECONDS,
    max_seconds: float = DEFAULT_MAX_SECONDS,
    motion_timestamps: list[float] | None = None,
    motion_values: list[float] | None = None,
    voice_segments: list[tuple[float, float]] | None = None,
    extra_windows: list[list[SceneLite]] | None = None,
) -> list[CandidateDraft]:
    """Genera candidatos (sin puntuar) a partir de los momentos."""
    motion_timestamps = motion_timestamps or []
    motion_values = motion_values or []
    voice_segments = voice_segments or []
    drafts: list[CandidateDraft] = []
    if extra_windows:
        # Hay tramos con buena duración: los momentos sueltos y breves sobran.
        moments = [Moment(scenes=window) for window in extra_windows]
    for moment in moments:
        # Los tramos ya elegidos no se recortan otra vez (perderían el desenlace).
        windows = [moment.scenes] if extra_windows else build_windows_for_moment(
            moment, target_seconds=target_seconds, min_seconds=min_seconds, max_seconds=max_seconds
        )
        for window in windows:
            duration = window[-1].end - window[0].start
            if duration < min_seconds * 0.5 or duration > max_seconds + 1e-6:
                continue
            cut_start = find_cut_point(
                "start", window[0], motion_timestamps, motion_values, voice_segments
            )
            cut_end = find_cut_point(
                "end", window[-1], motion_timestamps, motion_values, voice_segments
            )
            # El corte ajustado nunca debe invadir la otra frontera ni dejar el
            # candidato por debajo de la duración mínima configurada.
            if cut_end.seconds - cut_start.seconds < min_seconds:
                cut_start = CutPoint("start", round(window[0].start, 3), round(window[0].start, 3), 0.5, "Frontera original (el ajuste dejaba el clip demasiado corto).")
                cut_end = CutPoint("end", round(window[-1].end, 3), round(window[-1].end, 3), 0.5, "Frontera original (el ajuste dejaba el clip demasiado corto).")
            continuity = moment.mean_join if moment.joins and len(window) == len(moment.scenes) else _window_continuity(window)
            drafts.append(
                CandidateDraft(
                    scenes=window,
                    start=cut_start.seconds,
                    end=cut_end.seconds,
                    cut_start=cut_start,
                    cut_end=cut_end,
                    narrative_continuity=round(max(0.0, min(1.0, continuity)), 4),
                )
            )
    return drafts


def _window_continuity(window: list[SceneLite]) -> float:
    """Continuidad aproximada de una ventana parcial: uniones reales entre
    escenas contiguas dentro de la ventana."""
    if len(window) < 2:
        return 1.0
    scores: list[float] = []
    for left, right in zip(window, window[1:]):
        join = compute_join(left, right, [], gap_tolerance=0.6)
        if join.dialog_crosses:
            scores.append(1.0)
        else:
            scores.append(join.score)
    return sum(scores) / len(scores)


# ------------------------------------------------------------------ puntuación


def _duration_fit(duration: float, target: float, minimum: float) -> float:
    """1,0 al clavar el objetivo; penaliza desviaciones y el material por
    debajo del mínimo (pero la calidad puede compensar: el peso es bajo)."""
    if duration <= 0:
        return 0.0
    if duration < minimum:
        # Por debajo del mínimo configurado: señal baja y decreciente
        # (un clip de 13 s con objetivo 45 s NO tiene buen ajuste).
        deficit = (minimum - duration) / max(1.0, minimum)
        return round(max(0.0, 0.5 * (1.0 - deficit)), 4)
    deviation = abs(duration - target)
    if deviation <= target * 0.15:
        return 1.0
    return round(max(0.0, 1.0 - deviation / max(1.0, target)), 4)


def _overlap_fraction(a_start: float, a_end: float, b_start: float, b_end: float) -> float:
    overlap = min(a_end, b_end) - max(a_start, b_start)
    duration = a_end - a_start
    if duration <= 0:
        return 0.0
    return max(0.0, overlap) / duration


def score_candidates(
    drafts: list[CandidateDraft],
    *,
    weights: dict[str, float] | None = None,
    target_seconds: float = DEFAULT_TARGET_SECONDS,
    min_seconds: float = DEFAULT_MIN_SECONDS,
    dialogue: list[tuple[float, float, float]] | None = None,
) -> list[CandidateDraft]:
    """Puntúa los candidatos (0-100) con desglose explicable.

    Las señales de contexto se normalizan por percentil DENTRO del episodio
    (igual que la Fase 3); continuidad, cortes y ajuste de duración son
    absolutas 0-1. No es una probabilidad de viralidad.
    """
    if not drafts:
        return []
    effective = _validate_candidate_weights(weights)

    def series(getter) -> list[float]:
        return [float(getter(draft) or 0.0) for draft in drafts]

    quality_ranks = percentile_ranks(
        series(lambda d: sum(s.combined_score for s in d.scenes) / len(d.scenes))
    )
    motion_ranks = percentile_ranks(
        series(lambda d: sum((s.motion_mean or 0.0) for s in d.scenes) / len(d.scenes))
    )
    audio_ranks = percentile_ranks(
        series(lambda d: sum((s.audio_rms_peak or 0.0) for s in d.scenes) / len(d.scenes))
    )
    dialog_ranks = percentile_ranks(
        series(
            lambda d: sum(s.speech_chars for s in d.scenes)
            / max(0.5, d.duration)
        )
    )

    if dialogue:
        # Importa más qué se dice que cuánto se habla. En términos absolutos: en
        # un episodio casi mudo, por percentil ganaría cualquier charla.
        stakes = [
            min(1.0, total / max(0.5, draft.duration) / STAKES_PER_SECOND)
            for draft in drafts
            for total in [sum(v for a, b, v in dialogue if draft.start <= a and b <= draft.end)]
        ]
        dialog_ranks = [0.3 * talk + 0.7 * value for talk, value in zip(dialog_ranks, stakes)]

    for index, draft in enumerate(drafts):
        normalized = {
            "scene_quality": round(quality_ranks[index], 4),
            "narrative_continuity": round(draft.narrative_continuity, 4),
            "motion_intensity": round(motion_ranks[index], 4),
            "audio_energy": round(audio_ranks[index], 4),
            "dialog_relevance": round(dialog_ranks[index], 4),
            "start_quality": round(draft.cut_start.confidence, 4),
            "end_quality": round(draft.cut_end.confidence, 4),
            "duration_fit": _duration_fit(draft.duration, target_seconds, min_seconds),
        }
        total = 0.0
        signals: dict[str, dict] = {}
        for name, weight in effective.items():
            value = max(0.0, min(1.0, float(normalized.get(name, 0.0))))
            contribution = value * weight
            total += contribution
            signals[name] = {
                "label_es": SIGNAL_LABELS_ES[name],
                "normalized": round(value, 4),
                "weight": round(weight, 4),
                "contribution": round(contribution, 4),
            }
        draft.score = round(max(0.0, min(100.0, total * 100.0)), 2)
        draft.breakdown = {
            "signals": signals,
            "weights_sum": round(sum(effective.values()), 4),
            "note": (
                "Interés relativo DENTRO del episodio (percentiles) + calidad de cortes y "
                "ajuste de duración. No es una probabilidad de viralidad."
            ),
            "start_cut": {
                "seconds": draft.cut_start.seconds,
                "original": draft.cut_start.original,
                "confidence": draft.cut_start.confidence,
                "reason": draft.cut_start.reason,
            },
            "end_cut": {
                "seconds": draft.cut_end.seconds,
                "original": draft.cut_end.original,
                "confidence": draft.cut_end.confidence,
                "reason": draft.cut_end.reason,
            },
        }
    return drafts


def _validate_candidate_weights(weights: dict[str, float] | None) -> dict[str, float]:
    merged = dict(DEFAULT_CANDIDATE_WEIGHTS)
    if weights:
        for key, value in weights.items():
            if key not in merged:
                raise ValueError(f"Peso de candidato desconocido: {key}")
            if not isinstance(value, (int, float)) or value < 0 or value > 1:
                raise ValueError(f"Peso inválido para {key}: {value}")
            merged[key] = float(value)
    total = sum(merged.values())
    if total <= 0:
        raise ValueError("La suma de los pesos de candidato debe ser positiva.")
    if abs(total - 1.0) > 1e-6:
        merged = {key: value / total for key, value in merged.items()}
    return merged


def deduplicate_candidates(
    drafts: list[CandidateDraft],
    *,
    max_count: int = 6,
    max_overlap: float = MAX_OVERLAP_FRACTION,
) -> list[CandidateDraft]:
    """Descarta ventanas muy solapadas con un candidato mejor y aplica top N."""
    ordered = sorted(drafts, key=lambda draft: draft.score, reverse=True)
    kept: list[CandidateDraft] = []
    for draft in ordered:
        redundant = any(
            _overlap_fraction(draft.start, draft.end, other.start, other.end) > max_overlap
            or _overlap_fraction(other.start, other.end, draft.start, draft.end) > max_overlap
            for other in kept
        )
        if redundant:
            continue
        kept.append(draft)
        if len(kept) >= max_count:
            break
    return kept
