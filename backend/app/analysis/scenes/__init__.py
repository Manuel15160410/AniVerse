"""Detección de escenas y construcción de segmentos narrativos.

Un corte de cámara NO es necesariamente una escena narrativa: el módulo
``build_scenes`` fusiona segmentos demasiado cortos y divide los demasiado
largos usando picos de movimiento.
"""

from __future__ import annotations


def build_scenes(
    cuts: list[float],
    duration: float,
    *,
    min_scene_seconds: float = 1.0,
    max_scene_seconds: float = 12.0,
    motion_timestamps: list[float] | None = None,
    motion_values: list[float] | None = None,
) -> list[tuple[float, float]]:
    """Construye escenas (inicio, fin) a partir de cortes.

    1. Bordes = [0] + cortes + [duración].
    2. Fusiona escenas más cortas que ``min_scene_seconds`` con su vecina
       (la siguiente, o la anterior si es la última).
    3. Divide escenas más largas que ``max_scene_seconds`` en máximos locales
       de movimiento (si hay serie de movimiento disponible).
    """
    if duration <= 0:
        return []
    sorted_cuts = sorted({round(float(cut), 3) for cut in cuts if 0.0 < float(cut) < duration})
    edges = [0.0] + sorted_cuts + [round(float(duration), 3)]
    edges = sorted(set(edges))

    # Fusionar escenas demasiado cortas (iterativo; una escena puede encadenarse).
    merged: list[tuple[float, float]] = []
    for index in range(len(edges) - 1):
        start, end = edges[index], edges[index + 1]
        if merged and (end - start) < min_scene_seconds:
            # Extender la escena anterior.
            merged[-1] = (merged[-1][0], end)
        else:
            merged.append((start, end))

    # Segunda pasada por si la fusión dejó segmentos cortos pegados al final.
    final: list[tuple[float, float]] = []
    for start, end in merged:
        if final and (end - start) < min_scene_seconds:
            final[-1] = (final[-1][0], end)
        else:
            final.append((start, end))

    # Dividir escenas largas por picos de movimiento.
    if motion_timestamps and motion_values:
        from app.analysis.motion import find_split_points  # import perezoso

        result: list[tuple[float, float]] = []
        for start, end in final:
            if (end - start) <= max_scene_seconds:
                result.append((start, end))
                continue
            splits = find_split_points(
                motion_timestamps, motion_values, start, end, max_scene_seconds
            )
            piece_edges = [start] + splits + [end]
            for index in range(len(piece_edges) - 1):
                piece_start, piece_end = piece_edges[index], piece_edges[index + 1]
                if piece_end - piece_start >= min_scene_seconds:
                    result.append((piece_start, piece_end))
        return result

    return final
