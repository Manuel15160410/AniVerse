"""Localiza opening y ending: son el mismo audio repetido entre episodios.

Cada episodio se resume en una huella espectral pequeña. Al comparar dos
capítulos de la misma serie, los tramos largos que coinciden son opening,
ending y cortinillas, y no deben convertirse en un Short.

Sin otro capítulo con el que comparar, en episodios de duración televisiva se
descartan por prudencia los márgenes donde suelen estar.
"""

from __future__ import annotations

import logging
import re
import subprocess
import sys
import unicodedata
from pathlib import Path

import numpy as np

from app.config import Settings

logger = logging.getLogger(__name__)

_CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0

_RATE = 8000
_HOP = 2000  # 4 huellas por segundo
_WINDOW = 4096
_PER_SECOND = _RATE / _HOP
_MATCH_SECONDS = 10
_MATCH_SIMILARITY = 0.8
#: Cortinillas: audio idéntico durante pocos segundos.
_BUMPER_WINDOW_SECONDS = 5
_BUMPER_SIMILARITY = 0.9
_MIN_BUMPER_SECONDS = 6.5
#: Más corto que esto suele ser música de fondo reutilizada, no un opening.
_MIN_THEME_SECONDS = 30.0
#: Más coincidencia que esto = el mismo episodio repetido, no un opening.
_SAME_EPISODE_FRACTION = 0.4
#: Márgenes por defecto cuando no hay con qué comparar.
FALLBACK_MARGIN_SECONDS = 110.0
FALLBACK_MIN_DURATION = 15 * 60.0

#: Margen alrededor de la locución: la imagen fija empieza antes y acaba después.
_ANNOUNCEMENT_PADDING_SECONDS = 1.5
_ANNOUNCEMENT_GAP_SECONDS = 8.0
_BREAK_PHRASE = re.compile(
    r"no (?:se|te|os) (?:vayan|vayas|vayais)\b.*\b(?:momento|regres|volve)"
    r"|(?:stay tuned|don.?t go away|we.?ll be right back)"
)
_RESUME_WORD = re.compile(
    r"\b(?:regres|volvemos|volveremos|continua|segunda parte|we.?ll be back|we now return|back to)"
)

Ranges = list[tuple[float, float]]


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(char for char in text if not unicodedata.combining(char))
    return " ".join(re.sub(r"[^\w']+", " ", text).split())


def announcement_ranges(transcript: list[dict], title: str) -> Ranges:
    """Cortinillas de publicidad reconocidas por lo que dice el locutor.

    El locutor cambia la frase en cada capítulo, así que la huella de audio no
    las ve. Se exige una despedida típica o que nombre la propia serie, para no
    confundirlas con un personaje que dice «quiero regresar».
    """
    series = _plain(re.split(r"\s[-–]\s|\bS\d+E\d+|\d", title, maxsplit=1)[0])
    ranges: Ranges = []
    for segment in transcript:
        text = _plain(segment.get("text") or "")
        names_series = len(series) >= 4 and re.search(rf"\b{re.escape(series)}\b", text)
        if _BREAK_PHRASE.search(text) or (names_series and _RESUME_WORD.search(text)):
            ranges.append((
                max(0.0, segment["start_seconds"] - _ANNOUNCEMENT_PADDING_SECONDS),
                segment["end_seconds"] + _ANNOUNCEMENT_PADDING_SECONDS,
            ))
    return _merge(ranges, _ANNOUNCEMENT_GAP_SECONDS)


def fingerprint_samples(samples: np.ndarray) -> np.ndarray:
    """Forma del espectro (24 bandas) por instante, normalizada."""
    count = (len(samples) - _WINDOW) // _HOP + 1
    if count < 2:
        return np.zeros((0, 23), dtype=np.float32)
    window = np.hanning(_WINDOW).astype(np.float32)
    frequencies = np.fft.rfftfreq(_WINDOW, 1 / _RATE)
    edges = np.searchsorted(frequencies, np.geomspace(150, 3500, 25))
    bands = np.empty((count, 24), dtype=np.float32)
    for start in range(0, count, 512):
        positions = np.arange(start, min(count, start + 512))[:, None] * _HOP + np.arange(_WINDOW)
        power = np.abs(np.fft.rfft(samples[positions] * window, axis=1)) ** 2
        for band in range(24):
            low, high = edges[band], max(edges[band] + 1, edges[band + 1])
            bands[start : start + len(power), band] = np.log(power[:, low:high].mean(axis=1) + 1e-7)
    shape = np.diff(bands, axis=1)
    shape -= shape.mean(axis=0)
    return shape / (np.linalg.norm(shape, axis=1, keepdims=True) + 1e-6)


def common_ranges(first: np.ndarray, second: np.ndarray) -> Ranges:
    """Tramos de ``first`` (segundos) que también suenan en ``second``."""
    if min(len(first), len(second)) < _MATCH_SECONDS * _PER_SECOND:
        return []
    similarity = first @ second.T
    themes = _matching(similarity, _MATCH_SECONDS, _MATCH_SIMILARITY)
    if themes.mean() > _SAME_EPISODE_FRACTION:
        return []
    bumpers = _matching(similarity, _BUMPER_WINDOW_SECONDS, _BUMPER_SIMILARITY)
    return _merge(
        _runs(themes, _MIN_THEME_SECONDS) + _runs(bumpers, _MIN_BUMPER_SECONDS)
    )


def _matching(similarity: np.ndarray, seconds: float, threshold: float) -> np.ndarray:
    """Instantes del primer episodio dentro de algún tramo coincidente."""
    rows, columns = similarity.shape
    width = int(seconds * _PER_SECOND)
    matched = np.zeros(rows, dtype=bool)
    for lag in range(-(rows - width), columns - width + 1):
        totals = np.cumsum(np.insert(np.diagonal(similarity, lag), 0, 0.0))
        averages = (totals[width:] - totals[:-width]) / width
        for start in np.flatnonzero(averages > threshold):
            offset = start + max(0, -lag)
            matched[offset : offset + width] = True
    return matched


def _runs(matched: np.ndarray, minimum: float) -> Ranges:
    merged = _merge(
        [(index / _PER_SECOND, (index + 1) / _PER_SECOND) for index in np.flatnonzero(matched)]
    )
    return [(start, end) for start, end in merged if end - start >= minimum]


def _merge(ranges: Ranges, gap: float = 3.0) -> Ranges:
    merged: Ranges = []
    for start, end in sorted(ranges):
        if merged and start <= merged[-1][1] + gap:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((float(start), float(end)))
    return merged


def episode_fingerprint(settings: Settings, episode_id: str, source: Path) -> np.ndarray:
    """Huella del episodio, calculada una sola vez (unos segundos)."""
    from app.shorts.render import resolve_binary

    cache = settings.data_dir / "fingerprints" / f"{episode_id}.npy"
    if cache.is_file():
        return np.load(cache, allow_pickle=False).astype(np.float32)
    result = subprocess.run(
        [
            resolve_binary(settings, settings.ffmpeg_path), "-nostdin", "-v", "error",
            "-i", str(source), "-map", "0:a:0?", "-ac", "1", "-ar", str(_RATE), "-f", "s16le", "-",
        ],
        capture_output=True,
        timeout=600,
        creationflags=_CREATE_NO_WINDOW,
    )
    samples = np.frombuffer(result.stdout[: len(result.stdout) // 2 * 2], dtype=np.int16)
    fingerprint = fingerprint_samples(samples.astype(np.float32) / 32768.0)
    cache.parent.mkdir(parents=True, exist_ok=True)
    np.save(cache, fingerprint.astype(np.float16), allow_pickle=False)
    return fingerprint


def find_theme_ranges(
    settings: Settings,
    episode: tuple[str, Path],
    others: list[tuple[str, Path]],
    duration: float,
    *,
    cancel_check=None,
) -> Ranges:
    """Tramos a descartar en ``episode`` comparándolo con ``others``."""
    ranges: Ranges = []
    try:
        reference = episode_fingerprint(settings, *episode) if others else None
        for other in others:
            if cancel_check is not None:
                cancel_check()
            ranges += common_ranges(reference, episode_fingerprint(settings, *other))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        logger.warning("No se pudo comparar el audio entre episodios: %s", exc)
    if ranges:
        return _merge(ranges)
    if duration >= FALLBACK_MIN_DURATION:
        return [(0.0, FALLBACK_MARGIN_SECONDS), (duration - FALLBACK_MARGIN_SECONDS, duration)]
    return []
