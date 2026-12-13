"""Métricas de movimiento con OpenCV (CPU, sobre JPEGs ya extraídos).

- Diferencia absoluta entre fotogramas consecutivos (escala reducida).
- Intensidad media por fotograma (0-1).
- Picos de actividad y transiciones intensas.
- Puntos de división para escenas demasiado largas (máximos locales).

Ojo: movimiento alto NO implica pelea — es una señal, no una etiqueta.
"""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np


def compute_motion_series(frame_paths: list[Path], downscale_width: int = 256) -> list[float]:
    """Intensidad de movimiento por fotograma (0-1; el primero vale 0)."""
    intensities: list[float] = []
    previous_gray: np.ndarray | None = None
    for path in frame_paths:
        image = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
        if image is None:
            intensities.append(0.0)
            previous_gray = None
            continue
        if downscale_width and image.shape[1] > downscale_width:
            scale = downscale_width / image.shape[1]
            size = (downscale_width, max(1, int(image.shape[0] * scale)))
            image = cv2.resize(image, size, interpolation=cv2.INTER_AREA)
        if previous_gray is None or previous_gray.shape != image.shape:
            intensities.append(0.0)
        else:
            diff = cv2.absdiff(image, previous_gray)
            intensities.append(float(np.mean(diff)) / 255.0)
        previous_gray = image
    return intensities


def smooth(values: list[float], window: int = 3) -> list[float]:
    """Media móvil simple (ventana impar) para estabilizar la serie."""
    if window <= 1 or not values:
        return list(values)
    half = window // 2
    smoothed: list[float] = []
    for index in range(len(values)):
        lo = max(0, index - half)
        hi = min(len(values), index + half + 1)
        smoothed.append(sum(values[lo:hi]) / (hi - lo))
    return smoothed


def scene_motion_metrics(
    timestamps: list[float],
    intensities: list[float],
    start: float,
    end: float,
) -> dict:
    """Métricas de movimiento dentro de [start, end] de la serie global."""
    inside = [
        intensity
        for ts, intensity in zip(timestamps, intensities, strict=False)
        if start <= ts < end
    ]
    if not inside:
        return {"mean": None, "peak": None, "std": None, "active_ratio": None}
    array = np.asarray(inside, dtype=np.float64)
    return {
        "mean": round(float(array.mean()), 5),
        "peak": round(float(array.max()), 5),
        "std": round(float(array.std()), 5),
        # Fracción de fotogramas con actividad notable (> 2x la media global).
        "active_ratio": round(
            float(np.mean(array > max(0.02, 2.0 * float(np.mean(intensities) or 0.0)))), 5
        ),
    }


def find_split_points(
    timestamps: list[float],
    intensities: list[float],
    start: float,
    end: float,
    max_scene_seconds: float,
    min_gap: float = 1.0,
) -> list[float]:
    """Divide [start, end] en máximos locales de movimiento cada ~max_scene/2.

    Devuelve timestamps de corte internos, separados al menos ``min_gap``.
    """
    target = max_scene_seconds / 2.0
    splits: list[float] = []
    cursor = start + target
    while cursor < end - target / 2.0:
        window_lo, window_hi = cursor - target / 2.0, cursor + target / 2.0
        candidates = [
            (intensity, ts)
            for ts, intensity in zip(timestamps, intensities, strict=False)
            if window_lo <= ts < window_hi
        ]
        if candidates:
            _, best_ts = max(candidates, key=lambda pair: pair[0])
            if all(abs(best_ts - existing) >= min_gap for existing in splits):
                splits.append(round(best_ts, 3))
        cursor += target
    return splits
