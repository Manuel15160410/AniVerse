"""Integración con FFmpeg/ffprobe (100% local, sin servicios externos).

Principios de seguridad y rendimiento:
- Los binarios se invocan con listas de argumentos (nunca shell) y con
  ``CREATE_NO_WINDOW`` en Windows para no abrir consolas.
- Todos los procesos tienen tiempo máximo de espera (timeout).
- ffprobe lee únicamente cabeceras/metadatos: el vídeo NUNCA se carga en RAM.
- La miniatura decodifica un único fotograma escalado a 270 px de alto.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from app.config import Settings
from app.core.errors import AppError

logger = logging.getLogger(__name__)

_TIMEOUT_PROBE_SECONDS = 90
_TIMEOUT_VERSION_SECONDS = 10
_TIMEOUT_THUMBNAIL_SECONDS = 60

_CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


@dataclass(frozen=True)
class FFmpegInfo:
    """Estado de los binarios de FFmpeg detectados en el sistema."""

    ffmpeg_path: str | None
    ffprobe_path: str | None
    version: str | None
    ffprobe_version: str | None

    @property
    def found(self) -> bool:
        return bool(self.ffmpeg_path and self.ffprobe_path)


def _resolve_binary(binary: str) -> str | None:
    """Resuelve un binario: ruta absoluta tal cual o búsqueda en PATH."""
    if not binary:
        return None
    as_path = Path(binary)
    if as_path.is_absolute():
        return str(as_path) if as_path.is_file() else None
    return shutil.which(binary)


def _first_line(text: str | None) -> str | None:
    if not text:
        return None
    for line in text.splitlines():
        stripped = line.strip()
        if stripped:
            return stripped
    return None


def _read_version(binary_path: str | None) -> str | None:
    if not binary_path:
        return None
    try:
        result = subprocess.run(
            [binary_path, "-version"],
            capture_output=True,
            text=True,
            timeout=_TIMEOUT_VERSION_SECONDS,
            creationflags=_CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return _first_line(result.stdout)


def locate_binaries(settings: Settings) -> FFmpegInfo:
    """Localiza ffmpeg/ffprobe y captura sus versiones (para /api/system/status)."""
    ffmpeg_path = _resolve_binary(settings.ffmpeg_path)
    ffprobe_path = _resolve_binary(settings.ffprobe_path)
    return FFmpegInfo(
        ffmpeg_path=ffmpeg_path,
        ffprobe_path=ffprobe_path,
        version=_read_version(ffmpeg_path),
        ffprobe_version=_read_version(ffprobe_path),
    )


async def probe_file(settings: Settings, path: Path) -> dict:
    """Ejecuta ``ffprobe -show_format -show_streams`` y devuelve el JSON."""
    ffprobe = _resolve_binary(settings.ffprobe_path)
    if not ffprobe:
        raise AppError(
            503,
            "ffmpeg_not_found",
            "ffprobe no está disponible. Instala FFmpeg y comprueba que está en el PATH.",
        )

    command = [
        ffprobe,
        "-v", "error",
        "-print_format", "json",
        "-show_format",
        "-show_streams",
        str(path),
    ]
    process = await asyncio.create_subprocess_exec(
        *command,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        creationflags=_CREATE_NO_WINDOW,
    )
    try:
        stdout, stderr = await asyncio.wait_for(
            process.communicate(), timeout=_TIMEOUT_PROBE_SECONDS
        )
    except asyncio.TimeoutError:
        process.kill()
        raise AppError(
            504,
            "probe_timeout",
            "ffprobe tardó demasiado en responder; el archivo podría estar dañado.",
        ) from None

    if process.returncode != 0:
        detail = stderr.decode("utf-8", "replace").strip()[:300]
        raise AppError(
            422,
            "probe_failed",
            f"ffprobe no pudo leer el archivo: {detail or 'formato no reconocido'}",
        )

    try:
        return json.loads(stdout.decode("utf-8", "replace"))
    except json.JSONDecodeError as exc:
        raise AppError(
            422,
            "probe_invalid_output",
            "ffprobe devolvió una salida no válida.",
        ) from exc


def _parse_fraction(value: object) -> float | None:
    """Convierte '30000/1001' o '30' en float redondeado (o None)."""
    if value is None:
        return None
    match = re.match(r"^(\d+(?:\.\d+)?)/(\d+(?:\.\d+)?)$", str(value))
    if match:
        numerator = float(match.group(1))
        denominator = float(match.group(2))
        if not denominator:
            return None
        return round(numerator / denominator, 3)
    try:
        return round(float(value), 3)
    except (TypeError, ValueError):
        return None


def parse_metadata(probe: dict, file_size: int | None = None) -> dict:
    """Extrae los metadatos relevantes del JSON de ffprobe."""
    fmt = probe.get("format") or {}
    streams = probe.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)

    duration: float | None = None
    candidates = [fmt.get("duration")]
    if video is not None:
        candidates.append(video.get("duration"))
    for raw in candidates:
        try:
            duration = float(raw)
            break
        except (TypeError, ValueError):
            continue

    fps: float | None = None
    if video is not None:
        fps = _parse_fraction(video.get("avg_frame_rate") or video.get("r_frame_rate"))
        if fps is not None and fps <= 0:
            fps = None

    bitrate: int | None = None
    try:
        bitrate = int(fmt.get("bit_rate"))
    except (TypeError, ValueError):
        bitrate = None

    size = file_size
    if size is None:
        try:
            size = int(fmt.get("size"))
        except (TypeError, ValueError):
            size = None

    return {
        "duration_seconds": duration,
        "width": video.get("width") if video else None,
        "height": video.get("height") if video else None,
        "fps": fps,
        "video_codec": video.get("codec_name") if video else None,
        "audio_codec": audio.get("codec_name") if audio else None,
        "has_audio": audio is not None,
        "bitrate": bitrate,
        "size_bytes": size,
    }


def compute_thumbnail_seek(duration_seconds: float | None) -> float:
    """Punto del vídeo para la miniatura: 10% de la duración (máx. 90 s)."""
    if not duration_seconds or duration_seconds <= 4:
        return 0.0
    return min(duration_seconds * 0.1, 90.0)


async def make_thumbnail(
    settings: Settings,
    source: Path,
    output: Path,
    seek_seconds: float = 0.0,
) -> None:
    """Genera un JPEG (alto 270 px) con un único fotograma del vídeo."""
    ffmpeg = _resolve_binary(settings.ffmpeg_path)
    if not ffmpeg:
        raise AppError(
            503,
            "ffmpeg_not_found",
            "ffmpeg no está disponible. Instala FFmpeg y comprueba que está en el PATH.",
        )

    output.parent.mkdir(parents=True, exist_ok=True)
    command = [
        ffmpeg,
        "-y",
        "-v", "error",
        "-ss", f"{max(0.0, seek_seconds):.2f}",
        "-i", str(source),
        "-frames:v", "1",
        "-vf", "scale=-2:270",
        "-q:v", "3",
        str(output),
    ]
    process = await asyncio.create_subprocess_exec(
        *command,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        creationflags=_CREATE_NO_WINDOW,
    )
    try:
        _, stderr = await asyncio.wait_for(process.communicate(), timeout=_TIMEOUT_THUMBNAIL_SECONDS)
    except asyncio.TimeoutError:
        process.kill()
        raise AppError(
            504,
            "thumbnail_timeout",
            "La generación de la miniatura tardó demasiado.",
        ) from None

    if process.returncode != 0 or not output.is_file():
        detail = stderr.decode("utf-8", "replace").strip()[:200]
        raise AppError(
            422,
            "thumbnail_failed",
            f"No se pudo generar la miniatura: {detail or 'error desconocido'}",
        )
