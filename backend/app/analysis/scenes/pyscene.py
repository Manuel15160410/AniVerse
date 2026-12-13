"""Respaldo de detección de escenas: PySceneDetect AdaptiveDetector (BSD-3).

Se usa cuando TransNetV2 no está descargado o su inferencia falla. Funciona
en CPU decodificando el vídeo original (más lento pero fiable).
"""

from __future__ import annotations

import logging
from pathlib import Path

logger = logging.getLogger(__name__)


def detect_cut_timestamps_pyscenedetect(
    video_path: Path,
    *,
    adaptive_threshold: float = 3.0,
) -> list[float]:
    """Devuelve los cortes (s) detectados con AdaptiveDetector.

    ``scenedetect`` se importa de forma perezosa: si no está instalado se
    lanza RuntimeError con mensaje claro (el pipeline registra el fallo y
    usa su fallback final: un solo segmento por episodio).
    """
    try:
        from scenedetect import AdaptiveDetector, detect
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError(
            "PySceneDetect no está instalado; añade 'scenedetect' al entorno."
        ) from exc

    scene_list = detect(str(video_path), AdaptiveDetector(adaptive_threshold=adaptive_threshold))
    cuts: list[float] = []
    for index, (start, _end) in enumerate(scene_list):
        if index == 0:
            continue  # el primer start es el 0 del vídeo
        cuts.append(round(start.get_seconds(), 3))
    logger.info("PySceneDetect: %d cortes en %s", len(cuts), video_path.name)
    return cuts
