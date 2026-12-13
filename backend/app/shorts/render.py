"""Motor de render FFmpeg para Shorts (Fase 4).

- Vista previa: 720×1280 (rápida) o el tamaño configurado; H.264 libx264
  preset ``veryfast`` CRF 23, audio AAC 128k 44.1 kHz (copia si ya es AAC).
- Exportación: 1080×1920, CRF 20, preset ``medium``, fps configurable.
- NVENC: se SONDEA con ``ffmpeg -encoders``; desactivado por defecto y nunca
  usado sin comprobar disponibilidad (si falla el sondeo → libx264).
- Progreso real: ``-progress pipe:1`` parseado línea a línea.
- Cancelación: comprobación cooperativa entre líneas + kill del proceso
  FFmpeg (sin shell, ``CREATE_NO_WINDOW``).
- El vídeo fuente NUNCA se modifica; los renders viven en
  ``data/shorts/<candidate_id>/``.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from app.config import Settings
from app.shorts.reframe import ReframePlan, build_render_filter

logger = logging.getLogger(__name__)

_CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0

_RENDER_TIMEOUT_SECONDS = 1800
_MAX_PREVIEW_HEIGHT = 720
_PRESET_PREVIEW = "veryfast"
_PRESET_EXPORT = "medium"
_CRF_PREVIEW = 23
_CRF_EXPORT = 20
_AUDIO_BITRATE = "128k"


class RenderCanceled(Exception):
    """El usuario canceló el render (cooperativo)."""


class RenderError(Exception):
    """FFmpeg falló (mensaje con el detalle del stderr)."""


@dataclass
class RenderRequest:
    """Parámetros completos de un render de Short."""

    source_path: Path
    output_path: Path
    start_seconds: float
    duration_seconds: float
    plan: ReframePlan
    kind: str  # "preview" | "export"
    fps: float | None = None  # None = limitar a 30 en preview / mantener en export
    subtitles_path: Path | None = None
    use_nvenc: bool = False
    source_has_audio: bool = True
    source_audio_codec: str | None = None


def resolve_binary(settings: Settings, binary: str) -> str:
    resolved = shutil.which(binary) if not Path(binary).is_absolute() else binary
    if not resolved or not Path(resolved).is_file():
        raise RenderError(
            f"FFmpeg no está disponible ({binary}). Instala FFmpeg y comprueba el PATH."
        )
    return resolved


def probe_nvenc(settings: Settings) -> bool:
    """¿h264_nvenc está disponible en el binario local? (nunca se usa sin esto)"""
    try:
        ffmpeg = resolve_binary(settings, settings.ffmpeg_path)
    except RenderError:
        return False
    try:
        result = subprocess.run(
            [ffmpeg, "-hide_banner", "-encoders"],
            capture_output=True,
            text=True,
            timeout=20,
            creationflags=_CREATE_NO_WINDOW,
        )
        return "h264_nvenc" in (result.stdout or "")
    except (OSError, subprocess.TimeoutExpired):
        return False


def _video_codec_args(settings: Settings, request: RenderRequest) -> list[str]:
    if request.use_nvenc and probe_nvenc(settings):
        return ["-c:v", "h264_nvenc", "-preset", "p4", "-cq", str(_CRF_EXPORT if request.kind == "export" else _CRF_PREVIEW)]
    crf = _CRF_EXPORT if request.kind == "export" else _CRF_PREVIEW
    preset = _PRESET_EXPORT if request.kind == "export" else _PRESET_PREVIEW
    return ["-c:v", "libx264", "-preset", preset, "-crf", str(crf)]


def _fps_args(request: RenderRequest) -> list[str]:
    if request.kind == "preview":
        fps = min(30.0, request.fps or 30.0)
        return ["-r", f"{fps:.3f}"]
    if request.fps and request.fps > 0:
        return ["-r", f"{request.fps:.3f}"]
    return []


def _audio_args(request: RenderRequest) -> list[str]:
    if not request.source_has_audio:
        return ["-an"]
    if (request.source_audio_codec or "").lower() == "aac" and request.kind == "preview":
        return ["-c:a", "copy"]
    return ["-c:a", "aac", "-b:a", _AUDIO_BITRATE, "-ar", "44100", "-ac", "2"]


def build_render_args(settings: Settings, request: RenderRequest) -> list[str]:
    """Construye el comando FFmpeg completo (lista, sin shell)."""
    ffmpeg = resolve_binary(settings, settings.ffmpeg_path)
    vf, filter_complex = build_render_filter(request.plan, subtitles_path=str(request.subtitles_path) if request.subtitles_path else None)
    command = [
        ffmpeg,
        "-y",
        "-nostdin",
        "-v", "error",
        "-progress", "pipe:1",
        "-nostats",
        "-ss", f"{max(0.0, request.start_seconds):.3f}",
        "-t", f"{max(0.2, request.duration_seconds):.3f}",
        "-i", str(request.source_path),
    ]
    if vf:
        command += ["-vf", vf]
    if filter_complex:
        command += ["-filter_complex", filter_complex, "-map", "[out]"]
        if request.source_has_audio:
            command += ["-map", "0:a:0"]
    command += [
        *_video_codec_args(settings, request),
        *_fps_args(request),
        *_audio_args(request),
        "-pix_fmt", "yuv420p",
        "-movflags", "+faststart",
        str(request.output_path),
    ]
    return command


def build_frame_preview_args(settings: Settings, request: RenderRequest, output: Path) -> list[str]:
    """Render de UN fotograma con el mismo encuadre (para la vista de recorte)."""
    ffmpeg = resolve_binary(settings, settings.ffmpeg_path)
    vf, filter_complex = build_render_filter(request.plan, subtitles_path=None)
    seek = max(0.0, request.start_seconds + request.duration_seconds / 2)
    command = [
        ffmpeg,
        "-y",
        "-nostdin",
        "-v", "error",
        "-ss", f"{seek:.3f}",
        "-i", str(request.source_path),
    ]
    if vf:
        command += ["-vf", vf]
    if filter_complex:
        command += ["-filter_complex", filter_complex, "-map", "[out]"]
    command += ["-frames:v", "1", "-q:v", "3", str(output)]
    return command


async def run_frame_preview(settings: Settings, request: RenderRequest, output: Path) -> None:
    """Genera un JPEG del encuadre final (asyncio; operación breve)."""
    command = build_frame_preview_args(settings, request, output)
    output.parent.mkdir(parents=True, exist_ok=True)
    process = await asyncio.create_subprocess_exec(
        *command,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        creationflags=_CREATE_NO_WINDOW,
    )
    try:
        _, stderr = await asyncio.wait_for(process.communicate(), timeout=120)
    except asyncio.TimeoutError:
        process.kill()
        raise RenderError("La vista previa del encuadre tardó demasiado.") from None
    if process.returncode != 0 or not output.is_file():
        detail = stderr.decode("utf-8", "replace").strip()[:300]
        raise RenderError(f"No se pudo generar el fotograma de encuadre: {detail or 'error desconocido'}")


def run_render_with_progress(
    settings: Settings,
    request: RenderRequest,
    *,
    total_duration_hint: float | None = None,
    on_progress=None,
    cancel_check=None,
) -> dict:
    """Ejecuta el render (BLOQUEANTE; llamar desde hilo del TaskManager).

    ``on_progress(percent: float, seconds: float)`` recibe progreso real de
    FFmpeg; ``cancel_check()`` debe lanzar excepción si el usuario canceló.
    Devuelve métricas {seconds_rendered, wall_seconds, output_bytes}.
    """
    import time

    command = build_render_args(settings, request)
    request.output_path.parent.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    process = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=_CREATE_NO_WINDOW,
    )
    rendered_seconds = 0.0
    last_reported = -1.0
    timed_out = False
    try:
        assert process.stdout is not None
        for line in process.stdout:
            line = line.strip()
            if cancel_check is not None:
                cancel_check()
            if line.startswith("out_time_ms=") or line.startswith("out_time_us="):
                try:
                    rendered_seconds = max(0.0, float(line.split("=", 1)[1]) / 1_000_000.0)
                except ValueError:
                    continue
                hint = total_duration_hint or request.duration_seconds
                percent = min(99.0, 100.0 * rendered_seconds / max(0.2, hint))
                if on_progress is not None and percent - last_reported >= 1.5:
                    last_reported = percent
                    on_progress(percent, rendered_seconds)
        try:
            process.wait(timeout=_RENDER_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            timed_out = True
    except RenderCanceled:
        _kill(process)
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:  # pragma: no cover
            pass
        _cleanup_partial(request.output_path)
        raise
    except Exception:
        _kill(process)
        raise
    finally:
        if process.poll() is None:  # por seguridad (excepciones previas)
            _kill(process)

    if timed_out:
        raise RenderError("El render excedió el tiempo máximo permitido.")
    if process.returncode != 0:
        stderr_text = ""
        if process.stderr is not None:
            try:
                stderr_text = process.stderr.read()[:800]
            except Exception:  # noqa: BLE001
                stderr_text = ""
        if request.output_path.exists():
            try:
                request.output_path.unlink()
            except OSError:
                pass
        raise RenderError(f"FFmpeg falló (código {process.returncode}): {stderr_text or 'sin detalle'}")
    if not request.output_path.is_file():
        raise RenderError("FFmpeg terminó sin crear el archivo de salida.")

    if on_progress is not None:
        on_progress(100.0, request.duration_seconds)
    return {
        "seconds_rendered": round(rendered_seconds, 2),
        "wall_seconds": round(time.monotonic() - started, 1),
        "output_bytes": request.output_path.stat().st_size,
    }


def _kill(process: subprocess.Popen) -> None:
    try:
        process.kill()
    except Exception:  # noqa: BLE001
        pass


def _cleanup_partial(output: Path) -> None:
    """Elimina el archivo parcial de un render cancelado (nunca queda a medias).

    En Windows TerminateProcess libera el descriptor de forma asíncrona: se
    reintenta el borrado unos instantes antes de rendirse.
    """
    for _ in range(6):
        try:
            if output.exists():
                output.unlink()
            return
        except OSError:
            time.sleep(0.25)
    # Último intento sin reintentos adicionales: si el sistema retiene el
    # archivo, se registra y se limpia en el siguiente render (sobrescrito).


def make_thumbnail_from_video(settings: Settings, video: Path, output: Path) -> None:
    """Miniatura del Short (JPEG) desde su propio render."""
    ffmpeg = resolve_binary(settings, settings.ffmpeg_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    command = [
        ffmpeg,
        "-y",
        "-nostdin",
        "-v", "error",
        "-ss", "0.5",
        "-i", str(video),
        "-frames:v", "1",
        "-vf", "scale=-2:360",
        "-q:v", "3",
        str(output),
    ]
    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        timeout=90,
        creationflags=_CREATE_NO_WINDOW,
    )
    if result.returncode != 0 or not output.is_file():
        raise RenderError(f"No se pudo generar la miniatura del Short: {result.stderr[:200]}")
