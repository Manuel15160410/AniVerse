"""Encuadre inteligente: DÓNDE ocurre la acción en cada plano del clip.

Se decodifica el clip a baja resolución (gris, FFmpeg por tubería) y se mide
en qué columnas se concentra el movimiento. El resultado es una posición
horizontal fija por plano: al cambiar de plano el encuadre salta con el corte
y dentro del plano permanece quieto, sin temblores.

No reconoce rostros ni personajes. En planos casi estáticos usa el detalle de
la imagen (contornos) con preferencia por el centro.
"""

from __future__ import annotations

import logging
import subprocess
import sys
import tempfile
from collections import deque
from pathlib import Path

import numpy as np

from app.config import Settings

logger = logging.getLogger(__name__)

_CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0

SAMPLE_WIDTH = 160
SAMPLE_HEIGHT = 90
MAX_SAMPLE_FPS = 30.0
MIN_SHOT_SECONDS = 0.4
MERGE_DISTANCE = 0.05
MAX_SHOTS = 80
#: Diferencia media (0-255) mínima para considerar un cambio de plano.
_CUT_THRESHOLD = 28.0
#: Entre planos de brillo parecido basta un salto muy superior al movimiento reciente.
_RELATIVE_CUT_THRESHOLD = 8.0
_RELATIVE_CUT_RATIO = 6.0
#: Movimiento medio (0-255) por debajo del cual el plano se trata como estático.
_STATIC_THRESHOLD = 0.35

Track = list[tuple[float, float]]


class _ShotAccumulator:
    def __init__(self, start: float) -> None:
        self.start = start
        self.motion = np.zeros(SAMPLE_WIDTH)
        self.detail = np.zeros(SAMPLE_WIDTH)
        self.motion_total = 0.0
        self.frames = 0

    def add(self, frame: np.ndarray, difference: np.ndarray | None) -> None:
        self.frames += 1
        self.detail += np.abs(np.diff(frame, axis=1, append=frame[:, -1:])).mean(axis=0)
        if difference is not None:
            columns = difference.mean(axis=0)
            self.motion_total += float(columns.mean())
            # Restar la mediana descuenta el movimiento global de cámara.
            self.motion += np.clip(columns - np.median(columns), 0.0, None)

    def center(self) -> float:
        positions = (np.arange(SAMPLE_WIDTH) + 0.5) / SAMPLE_WIDTH
        moving = self.motion_total / max(1, self.frames) >= _STATIC_THRESHOLD
        weights = self.motion**2 if moving else np.zeros(SAMPLE_WIDTH)
        if weights.sum() <= 1e-6:
            prior = np.exp(-(((positions - 0.5) / 0.5) ** 2))
            weights = np.clip(self.detail - np.median(self.detail), 0.0, None) ** 2 * prior
        total = float(weights.sum())
        return float((weights * positions).sum() / total) if total > 1e-6 else 0.5


def track_from_frames(frames, fps: float) -> Track:
    """Centro horizontal (0-1) por plano: ``[(segundo_inicio, centro), …]``."""
    track: Track = []
    shot = _ShotAccumulator(0.0)
    previous: np.ndarray | None = None

    recent: deque[float] = deque(maxlen=12)

    def is_cut(change: float) -> bool:
        if change >= _CUT_THRESHOLD:
            return True
        usual = float(np.median(recent)) if recent else 0.0
        return change >= max(_RELATIVE_CUT_THRESHOLD, usual * _RELATIVE_CUT_RATIO)

    def close(finished: _ShotAccumulator) -> None:
        center = round(finished.center(), 4)
        if track and (abs(track[-1][1] - center) < MERGE_DISTANCE or len(track) >= MAX_SHOTS):
            return
        track.append((round(finished.start, 3), center))

    for index, raw in enumerate(frames):
        frame = raw.astype(np.float32)
        difference = np.abs(frame - previous) if previous is not None else None
        # Medio fotograma de margen: el primer fotograma del plano nuevo ya
        # debe usar el encuadre nuevo aunque la marca de tiempo redondee.
        timestamp = max(0.0, (index - 0.5) / fps)
        change = float(difference.mean()) if difference is not None else 0.0
        if is_cut(change):
            if timestamp - shot.start >= MIN_SHOT_SECONDS:
                close(shot)
                shot = _ShotAccumulator(timestamp)
            else:
                # Resto de un plano demasiado breve: manda el plano siguiente.
                shot = _ShotAccumulator(shot.start)
            # El propio corte no es movimiento.
            difference = None
            recent.clear()
        elif index:
            recent.append(change)
        shot.add(frame, difference)
        previous = frame
    if shot.frames:
        close(shot)
    return track or [(0.0, 0.5)]


def compute_track(
    settings: Settings,
    source: Path,
    start_seconds: float,
    duration_seconds: float,
    *,
    fps: float | None = None,
    cancel_check=None,
) -> Track:
    """Analiza el clip real. Ante cualquier fallo de FFmpeg centra el encuadre."""
    from app.shorts.render import kill_process, resolve_binary

    sample_fps = min(MAX_SAMPLE_FPS, fps if fps and fps > 0 else 24.0)
    command = [
        resolve_binary(settings, settings.ffmpeg_path),
        "-nostdin", "-v", "error",
        "-ss", f"{max(0.0, start_seconds):.3f}",
        "-t", f"{duration_seconds:.3f}",
        "-i", str(source),
        "-map", "0:v:0",
        "-vf", f"fps={sample_fps:.4f},scale={SAMPLE_WIDTH}:{SAMPLE_HEIGHT}:flags=area,format=gray",
        "-f", "rawvideo", "pipe:1",
    ]
    frame_size = SAMPLE_WIDTH * SAMPLE_HEIGHT
    with tempfile.TemporaryFile() as errors:
        process = subprocess.Popen(
            command, stdout=subprocess.PIPE, stderr=errors, creationflags=_CREATE_NO_WINDOW
        )
        assert process.stdout is not None

        def frames():
            count = 0
            while True:
                data = process.stdout.read(frame_size)
                if len(data) < frame_size:
                    return
                if cancel_check is not None and count % 30 == 0:
                    cancel_check()
                count += 1
                yield np.frombuffer(data, dtype=np.uint8).reshape(SAMPLE_HEIGHT, SAMPLE_WIDTH)

        try:
            track = track_from_frames(frames(), sample_fps)
            process.wait(timeout=30)
        except subprocess.TimeoutExpired:
            track = [(0.0, 0.5)]
        finally:
            if process.poll() is None:
                kill_process(process)
                process.wait()
            process.stdout.close()
        if process.returncode != 0:
            errors.seek(0)
            detail = errors.read(300).decode("utf-8", "replace")
            logger.warning("Encuadre inteligente no disponible, se centra: %s", detail)
            return [(0.0, 0.5)]
    return track


def center_at(track: Track, seconds: float) -> float:
    """Centro vigente en un instante del clip."""
    current = track[0][1] if track else 0.5
    for start, center in track:
        if start > seconds:
            break
        current = center
    return current
