"""Extracción y muestreo de fotogramas con ffmpeg (local, con timeout).

El vídeo NUNCA se carga completo en RAM: ffmpeg escribe JPEGs escalados a un
directorio temporal que se limpia tras el análisis.

NOTA: es SÍNCRONO a propósito — el pipeline de análisis corre en un hilo de
trabajo propio (``asyncio.to_thread``), donde bloquear es correcto y no
afecta al bucle de eventos (SSE/API).
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from app.config import Settings
from app.core.errors import AppError
from app.services.ffmpeg_service import _CREATE_NO_WINDOW, _resolve_binary  # noqa: PLC2701

_DEFAULT_TIMEOUT = 600


def extract_frames(
    settings: Settings,
    video_path: Path,
    out_dir: Path,
    *,
    fps: float,
    width: int,
    height: int | None = None,
    jpeg_quality: int = 3,
    timeout: float = _DEFAULT_TIMEOUT,
) -> list[Path]:
    """Extrae fotogramas escalados como JPEG ``f%06d.jpg`` y los devuelve ordenados.

    ``fps`` define el muestreo (p. ej. 2.0 para visión, 25.0 para TransNetV2).
    Los timestamps correspondientes son ``index / fps``.
    """
    ffmpeg = _resolve_binary(settings.ffmpeg_path)
    if not ffmpeg:
        raise AppError(503, "ffmpeg_not_found", "ffmpeg no está disponible.")
    out_dir.mkdir(parents=True, exist_ok=True)

    scale = f"scale={width}:{height}" if height else f"scale={width}:-2"
    pattern = str(out_dir / "f%06d.jpg")
    command = [
        ffmpeg, "-y", "-v", "error",
        "-i", str(video_path),
        "-vf", f"fps={fps},{scale}",
        "-q:v", str(jpeg_quality),
        pattern,
    ]
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            timeout=timeout,
            creationflags=_CREATE_NO_WINDOW,
        )
    except subprocess.TimeoutExpired:
        raise AppError(504, "frames_timeout", "La extracción de fotogramas tardó demasiado.") from None
    if result.returncode != 0:
        detail = (result.stderr or b"").decode("utf-8", "replace").strip()[:300]
        raise AppError(422, "frames_failed", f"ffmpeg no pudo extraer fotogramas: {detail}")

    frames = sorted(out_dir.glob("f*.jpg"))
    if not frames:
        raise AppError(422, "frames_empty", "No se pudo extraer ningún fotograma del vídeo.")
    return frames


def frame_timestamps(frame_count: int, fps: float) -> list[float]:
    """Timestamp (s) de cada fotograma extraído: ``index / fps``."""
    return [index / fps for index in range(frame_count)]


def cleanup_dir(path: Path) -> None:
    """Elimina un directorio temporal de forma segura (solo dentro de data/tmp)."""
    try:
        resolved = path.resolve()
        if resolved.is_dir() and "tmp" in resolved.parts:
            import shutil

            shutil.rmtree(resolved, ignore_errors=True)
    except OSError:  # pragma: no cover
        pass


def _windows_guard() -> int:  # pragma: no cover — utilidad exportada
    return getattr(sys, "platform", "") == "win32"
