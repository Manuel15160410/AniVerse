"""Agrupación de escenas contiguas en «momentos» narrativos (Fase 4).

Una escena detectada por TransNetV2 (a menudo 1-6 s) NO es un Short. Este
módulo agrupa escenas CONTIGUAS relacionadas usando:

- continuidad temporal (un hueco real entre escenas rompe el grupo);
- superposición de categorías semánticas (SigLIP) y de personajes (WD14);
- continuidad de movimiento (diferencia de intensidad media);
- continuidad de diálogo: si un fragmento de transcripción cruza la frontera
  entre dos escenas, cortar ahí rompería una frase → unión fuerte.

El resultado es determinista y explicable: cada unión conserva su puntuación
para el desglose del candidato.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

#: Umbral mínimo de puntuación de unión para agrupar dos escenas.
DEFAULT_JOIN_THRESHOLD = 0.45
#: Unirse con puntuación débil se permite solo para alcanzar la duración mínima.
WEAK_JOIN_THRESHOLD = 0.30
#: Hueco máximo (s) entre escenas para considerarse continuas.
DEFAULT_GAP_TOLERANCE = 0.6
#: Medido con episodios reales: los aciertos rondan 0,7-0,99; un personaje que el
#: modelo no conoce sale como otro parecido con 0,35-0,55.
CHARACTER_MIN_CONFIDENCE = 0.65


@dataclass
class SceneLite:
    """Vista ligera e inmutable de una escena de la Fase 3 (testeable)."""

    id: str
    position: int
    start: float
    end: float
    duration: float
    combined_score: float
    motion_mean: float | None = None
    motion_peak: float | None = None
    audio_rms_mean: float | None = None
    audio_rms_peak: float | None = None
    voice_ratio: float | None = None
    speech_chars: int = 0
    top_categories: list[str] = field(default_factory=list)
    top_characters: list[str] = field(default_factory=list)
    top_tags: list[str] = field(default_factory=list)

    @classmethod
    def from_model(cls, scene: Any) -> "SceneLite":
        tags = scene.tags_json or {}
        categories = scene.categories_json or {}
        category_names = sorted(
            (categories.get("categories") or {}).items(),
            key=lambda item: float(item[1].get("mean", 0.0)),
            reverse=True,
        )
        top_categories = [name for name, _ in category_names[:4]]
        characters = [
            entry.get("tag", "")
            for entry in sorted(
                tags.get("character") or [], key=lambda e: float(e.get("mean", 0.0)), reverse=True
            )[:5]
            if float(entry.get("mean", 0.0)) >= CHARACTER_MIN_CONFIDENCE
            and int(entry.get("frames", 2)) >= 2
        ]
        general = [
            entry.get("tag", "")
            for entry in sorted(
                tags.get("general") or [], key=lambda e: float(e.get("mean", 0.0)), reverse=True
            )[:8]
        ]
        return cls(
            id=scene.id,
            position=scene.position,
            start=float(scene.start_seconds),
            end=float(scene.end_seconds),
            duration=float(scene.duration_seconds),
            combined_score=float(scene.combined_score),
            motion_mean=scene.motion_mean,
            motion_peak=scene.motion_peak,
            audio_rms_mean=scene.audio_rms_mean,
            audio_rms_peak=scene.audio_rms_peak,
            voice_ratio=scene.voice_ratio,
            speech_chars=int(scene.speech_chars or 0),
            top_categories=[name for name in top_categories if name],
            top_characters=[name for name in characters if name],
            top_tags=[name for name in general if name],
        )


@dataclass
class Join:
    """Puntuación de unión entre dos escenas contiguas (explicable)."""

    score: float
    dialog_crosses: bool
    semantic: float
    motion: float
    characters: float
    gap: float


@dataclass
class Moment:
    """Grupo de escenas contiguas relacionadas."""

    scenes: list[SceneLite]
    joins: list[Join] = field(default_factory=list)  # joins[i] une scenes[i] y scenes[i+1]

    @property
    def start(self) -> float:
        return self.scenes[0].start

    @property
    def end(self) -> float:
        return self.scenes[-1].end

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)

    @property
    def mean_join(self) -> float:
        if not self.joins:
            return 1.0
        return sum(join.score for join in self.joins) / len(self.joins)

    @property
    def mean_scene_score(self) -> float:
        return sum(scene.combined_score for scene in self.scenes) / len(self.scenes)


def _jaccard(a: list[str], b: list[str]) -> float:
    set_a, set_b = set(a), set(b)
    if not set_a or not set_b:
        return 0.0
    return len(set_a & set_b) / len(set_a | set_b)


def _dialog_crosses(
    a: SceneLite, b: SceneLite, transcript_segments: list[tuple[float, float]]
) -> bool:
    """¿Hay un fragmento de voz/transcripción que cruza la frontera a|b?"""
    boundary = b.start
    for seg_start, seg_end in transcript_segments:
        if seg_start < boundary - 0.05 and seg_end > boundary + 0.05:
            return True
    return False


def compute_join(
    a: SceneLite,
    b: SceneLite,
    transcript_segments: list[tuple[float, float]],
    *,
    gap_tolerance: float = DEFAULT_GAP_TOLERANCE,
) -> Join:
    """Puntuación de unión 0-1 entre dos escenas contiguas."""
    gap = max(0.0, b.start - a.end)
    if gap > gap_tolerance:
        return Join(0.0, False, 0.0, 0.0, 0.0, gap)

    semantic = _jaccard(a.top_categories, b.top_categories)
    characters = _jaccard(a.top_characters, b.top_characters)

    motion_a = a.motion_mean or 0.0
    motion_b = b.motion_mean or 0.0
    scale = max(0.05, max(abs(motion_a), abs(motion_b)))
    motion = max(0.0, 1.0 - abs(motion_a - motion_b) / scale)

    dialog_crosses = _dialog_crosses(a, b, transcript_segments)
    if dialog_crosses:
        score = 1.0
    elif not (a.top_categories or b.top_categories or a.top_characters or b.top_characters):
        # Sin modelos de visión descargados solo hay movimiento: con los pesos
        # normales ninguna unión llegaría al umbral y no saldría ningún Short.
        score = motion
    else:
        score = 0.45 * semantic + 0.30 * characters + 0.25 * motion
    return Join(round(score, 4), dialog_crosses, round(semantic, 4), round(motion, 4), round(characters, 4), round(gap, 4))


def group_scenes_into_moments(
    scenes: list[SceneLite],
    transcript_segments: list[tuple[float, float]],
    *,
    join_threshold: float = DEFAULT_JOIN_THRESHOLD,
    gap_tolerance: float = DEFAULT_GAP_TOLERANCE,
    max_duration: float,
) -> list[Moment]:
    """Agrupa escenas contiguas en momentos según las señales descritas.

    ``transcript_segments``: pares (inicio, fin) de voz/transcripción del
    episodio. ``max_duration`` cierra el grupo aunque la unión sea fuerte
    (ningún momento excede la duración máxima configurable).
    """
    if not scenes:
        return []
    ordered = sorted(scenes, key=lambda scene: (scene.start, scene.position))
    moments: list[Moment] = []
    current = Moment(scenes=[ordered[0]])

    for scene in ordered[1:]:
        previous = current.scenes[-1]
        join = compute_join(previous, scene, transcript_segments, gap_tolerance=gap_tolerance)
        projected = scene.end - current.start
        crosses_dialog = join.dialog_crosses and projected <= max_duration
        if (join.score >= join_threshold or crosses_dialog) and projected <= max_duration:
            current.scenes.append(scene)
            current.joins.append(join)
        else:
            moments.append(current)
            current = Moment(scenes=[scene])
    moments.append(current)
    return moments


def merge_tiny_moments(
    moments: list[Moment],
    transcript_segments: list[tuple[float, float]],
    *,
    min_duration: float,
    max_duration: float,
    gap_tolerance: float = DEFAULT_GAP_TOLERANCE,
) -> list[Moment]:
    """Fusiona momentos más cortos que ``min_duration`` con su vecino mejor.

    La calidad tiene prioridad sobre la duración: si ningún vecino encaja
    (unión débil o excedería ``max_duration``), el momento corto se conserva
    tal cual (puede acabar en un candidato más corto, nunca rellenado).
    """
    result = [Moment(scenes=list(m.scenes), joins=list(m.joins)) for m in moments]
    merged_any = True
    while merged_any:
        merged_any = False
        for index, moment in enumerate(result):
            if moment.duration >= min_duration or len(result) == 1:
                continue
            options: list[tuple[float, int, bool]] = []  # (join, vecino, unir_antes)
            if index > 0:
                left = result[index - 1]
                if left.end and moment.scenes and left.end >= moment.start - gap_tolerance:
                    join = compute_join(
                        left.scenes[-1],
                        moment.scenes[0],
                        transcript_segments,
                        gap_tolerance=gap_tolerance,
                    )
                    if left.duration + moment.duration <= max_duration:
                        options.append((join.score, index - 1, True))
            if index < len(result) - 1:
                right = result[index + 1]
                if moment.end and right.scenes:
                    join = compute_join(
                        moment.scenes[-1],
                        right.scenes[0],
                        transcript_segments,
                        gap_tolerance=gap_tolerance,
                    )
                    if right.duration + moment.duration <= max_duration:
                        options.append((join.score, index + 1, False))
            if not options:
                continue
            options.sort(key=lambda item: item[0], reverse=True)
            best_score, neighbor_index, join_before = options[0]
            if best_score < WEAK_JOIN_THRESHOLD:
                continue
            neighbor = result[neighbor_index]
            if join_before:
                join = compute_join(
                    neighbor.scenes[-1],
                    moment.scenes[0],
                    transcript_segments,
                    gap_tolerance=gap_tolerance,
                )
                neighbor.scenes.extend(moment.scenes)
                neighbor.joins.append(join)
                neighbor.joins.extend(moment.joins)
            else:
                join = compute_join(
                    moment.scenes[-1],
                    neighbor.scenes[0],
                    transcript_segments,
                    gap_tolerance=gap_tolerance,
                )
                moment.scenes.extend(neighbor.scenes)
                moment.joins.extend(neighbor.joins)
                moment.joins.append(join)
            del result[neighbor_index]
            merged_any = True
            break
    return result
