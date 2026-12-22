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
import os
import subprocess
import sys
import tempfile
import threading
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
    speed: float = 1.0
    volume: float = 1.0
    normalize_audio: bool = False
    fade_seconds: float = 0.0
    color: str = "none"
    remaster: bool = False
    music_path: Path | None = None
    music_volume: float = 0.25

    @property
    def output_seconds(self) -> float:
        """Duración del archivo final (tras aplicar la velocidad)."""
        return self.duration_seconds / self.speed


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
            # Codificar de verdad: el encoder puede estar compilado sin haber GPU.
            [
                ffmpeg, "-hide_banner", "-v", "error",
                "-f", "lavfi", "-i", "color=size=256x256:rate=30:duration=0.2",
                "-c:v", "h264_nvenc", "-f", "null", "-",
            ],
            capture_output=True,
            timeout=20,
            creationflags=_CREATE_NO_WINDOW,
        )
        return result.returncode == 0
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


#: Ajustes de color predefinidos.
COLOR_FILTERS = {
    "none": None,
    "vivid": "eq=saturation=1.25:contrast=1.06",
    "cinematic": "eq=saturation=0.9:contrast=1.12:gamma=0.96",
}


#: Limpieza de ruido/compresión y realce suave de líneas (no usa IA).
REMASTER_FILTER = "hqdn3d=1.5:1.5:4:4,unsharp=5:5:0.7:5:5:0"


def _image_filter(request: RenderRequest) -> str | None:
    if request.color not in COLOR_FILTERS:
        raise RenderError(f"Ajuste de color desconocido: {request.color}")
    filters = [REMASTER_FILTER if request.remaster else None, COLOR_FILTERS[request.color]]
    return ",".join(item for item in filters if item) or None


def _fade_window(request: RenderRequest) -> tuple[float, float] | None:
    if request.fade_seconds <= 0:
        return None
    length = min(request.fade_seconds, request.output_seconds / 3)
    return length, request.output_seconds - length


def _timing_filters(request: RenderRequest) -> list[str]:
    """Van al final: subtítulos y encuadre trabajan en el tiempo del clip."""
    filters: list[str] = []
    if abs(request.speed - 1.0) > 1e-3:
        filters.append(f"setpts=PTS/{request.speed:.3f}")
    if window := _fade_window(request):
        length, start = window
        filters += [f"fade=t=in:st=0:d={length:.3f}", f"fade=t=out:st={start:.3f}:d={length:.3f}"]
    return filters


def _audio_fades(request: RenderRequest) -> list[str]:
    window = _fade_window(request)
    if window is None:
        return []
    length, start = window
    return [f"afade=t=in:st=0:d={length:.3f}", f"afade=t=out:st={start:.3f}:d={length:.3f}"]


def _music_graph(request: RenderRequest) -> str:
    """Mezcla la música (entrada 1, en bucle) bajando cuando suena el episodio."""
    shared = "aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo"
    ending = ",".join(["alimiter=limit=0.95:level=false", *_audio_fades(request)])
    music = f"[1:a:0]{shared},volume={request.music_volume:.3f}"
    if not request.source_has_audio:
        return f"{music},{ending}[aout]"
    voice = ",".join([*_audio_filters(request, fades=False), shared])
    return (
        f"[0:a:0]{voice},asplit=2[voice][key];{music}[music];"
        "[music][key]sidechaincompress=threshold=0.03:ratio=6:attack=20:release=400[ducked];"
        f"[voice][ducked]amix=inputs=2:duration=first:normalize=0,{ending}[aout]"
    )


def _audio_filters(request: RenderRequest, *, fades: bool = True) -> list[str]:
    filters: list[str] = []
    if abs(request.speed - 1.0) > 1e-3:
        filters.append(f"atempo={request.speed:.3f}")  # conserva el tono
    if request.normalize_audio:
        filters.append("loudnorm=I=-14:TP=-1.5:LRA=11")
    if abs(request.volume - 1.0) > 1e-3:
        filters += [f"volume={request.volume:.3f}", "alimiter=limit=0.95:level=false"]
    return filters + (_audio_fades(request) if fades else [])


def _audio_args(request: RenderRequest) -> list[str]:
    if request.music_path is not None:  # los filtros ya van en el grafo de mezcla
        return ["-c:a", "aac", "-b:a", _AUDIO_BITRATE, "-ar", "44100", "-ac", "2"]
    if not request.source_has_audio:
        return ["-an"]
    if filters := _audio_filters(request):
        return ["-af", ",".join(filters), "-c:a", "aac", "-b:a", _AUDIO_BITRATE, "-ar", "44100", "-ac", "2"]
    if (request.source_audio_codec or "").lower() == "aac" and request.kind == "preview":
        return ["-c:a", "copy"]
    return ["-c:a", "aac", "-b:a", _AUDIO_BITRATE, "-ar", "44100", "-ac", "2"]


def build_render_args(settings: Settings, request: RenderRequest) -> list[str]:
    """Construye el comando FFmpeg completo (lista, sin shell)."""
    ffmpeg = resolve_binary(settings, settings.ffmpeg_path)
    vf, filter_complex = build_render_filter(
        request.plan,
        subtitles_path=str(request.subtitles_path) if request.subtitles_path else None,
        color=_image_filter(request),
        extra_filters=_timing_filters(request),
    )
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
    graphs = [filter_complex] if filter_complex else []
    if request.music_path is not None:
        command += ["-stream_loop", "-1", "-i", str(request.music_path)]
        graphs.append(_music_graph(request))
    if graphs:
        command += ["-filter_complex", ";".join(graphs)]
    command += ["-map", "[out]"] if filter_complex else ["-vf", str(vf), "-map", "0:v:0"]
    if request.music_path is not None:
        # La música está en bucle: el final lo marca la duración del Short.
        command += ["-map", "[aout]", "-t", f"{request.output_seconds:.3f}"]
    elif request.source_has_audio:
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
    """Render del fotograma en ``start_seconds`` con el mismo encuadre."""
    ffmpeg = resolve_binary(settings, settings.ffmpeg_path)
    vf, filter_complex = build_render_filter(
        request.plan, subtitles_path=None, color=_image_filter(request)
    )
    seek = max(0.0, request.start_seconds)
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
    # Se escribe en un archivo parcial: un fallo o una cancelación nunca
    # destruyen el render bueno anterior.
    output = request.output_path
    partial = output.with_name(f"{output.stem}.part{output.suffix}")
    command = build_render_args(settings, request)
    command[-1] = str(partial)
    output.parent.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    rendered_seconds = 0.0
    last_reported = -1.0
    expected_seconds = max(0.2, (total_duration_hint or request.duration_seconds) / request.speed)
    timed_out = threading.Event()

    try:
        # stderr a archivo: una tubería sin leer bloquearía FFmpeg al llenarse.
        with tempfile.TemporaryFile() as errors:
            process = subprocess.Popen(
                command,
                stdout=subprocess.PIPE,
                stderr=errors,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=_CREATE_NO_WINDOW,
            )

            def on_timeout() -> None:
                timed_out.set()
                kill_process(process)

            watchdog = threading.Timer(_RENDER_TIMEOUT_SECONDS, on_timeout)
            watchdog.daemon = True
            watchdog.start()
            try:
                assert process.stdout is not None
                for line in process.stdout:
                    if cancel_check is not None:
                        cancel_check()
                    key, _, value = line.strip().partition("=")
                    if key != "out_time_us":
                        continue
                    try:
                        rendered_seconds = max(0.0, float(value) / 1_000_000.0)
                    except ValueError:
                        continue
                    percent = min(99.0, 100.0 * rendered_seconds / expected_seconds)
                    if on_progress is not None and percent - last_reported >= 1.5:
                        last_reported = percent
                        on_progress(percent, rendered_seconds)
                process.wait()
            finally:
                watchdog.cancel()
                if process.poll() is None:
                    kill_process(process)
                process.wait()
                process.stdout.close()

            if timed_out.is_set():
                raise RenderError("El render excedió el tiempo máximo permitido.")
            if process.returncode != 0:
                errors.seek(0)
                detail = errors.read(800).decode("utf-8", "replace").strip()
                raise RenderError(f"FFmpeg falló (código {process.returncode}): {detail or 'sin detalle'}")
        if not partial.is_file():
            raise RenderError("FFmpeg terminó sin crear el archivo de salida.")
        _replace_output(partial, output)
    except BaseException:
        _cleanup_partial(partial)
        raise

    if on_progress is not None:
        on_progress(100.0, request.output_seconds)
    return {
        "seconds_rendered": round(rendered_seconds, 2),
        "wall_seconds": round(time.monotonic() - started, 1),
        "output_bytes": output.stat().st_size,
    }


def _replace_output(partial: Path, output: Path) -> None:
    """Publica el render. En Windows el reproductor puede retener el anterior."""
    for attempt in range(20):
        try:
            os.replace(partial, output)
            return
        except PermissionError as exc:
            if attempt == 19:
                raise RenderError(
                    f"No se pudo reemplazar {output.name}: ciérralo en otros programas y reintenta."
                ) from exc
            time.sleep(0.25)


def kill_process(process: subprocess.Popen) -> None:
    """Termina FFmpeg de verdad.

    En Windows, Chocolatey y Scoop instalan un lanzador que abre el FFmpeg real
    como hijo: matar solo el lanzador lo dejaría renderizando y con el archivo
    de salida bloqueado, así que se cierra el árbol completo.
    """
    if sys.platform == "win32":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                capture_output=True,
                timeout=15,
                creationflags=_CREATE_NO_WINDOW,
            )
        except (OSError, subprocess.TimeoutExpired):
            logger.warning("taskkill no pudo cerrar FFmpeg (pid %s)", process.pid)
    try:
        process.kill()
    except OSError:
        pass  # ya había terminado


def _cleanup_partial(output: Path) -> None:
    """Elimina el archivo parcial de un render cancelado (nunca queda a medias).

    En Windows TerminateProcess libera el descriptor de forma asíncrona: se
    reintenta el borrado unos instantes antes de rendirse.
    """
    for _ in range(20):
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
