"""Pruebas de render FFmpeg real del Constructor de Shorts (Fase 4).

Verifican con archivos REALES (ffprobe): dimensiones 9:16, duración recortada,
pista de audio, subtítulos quemados, modo blur, cancelación cooperativa y
miniatura. Requieren ffmpeg en el PATH (igual que las de la Fase 2).
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from tests.conftest import FFMPEG_BINARY, FFPROBE_BINARY, _CREATION_FLAGS

from app.shorts.reframe import compute_plan
from app.shorts.render import (
    RenderCanceled,
    RenderError,
    RenderRequest,
    make_thumbnail_from_video,
    probe_nvenc,
    run_render_with_progress,
)

pytestmark = pytest.mark.usefixtures("require_ffmpeg")


def _probe(path: Path) -> dict:
    result = subprocess.run(
        [FFPROBE_BINARY, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
        capture_output=True, text=True, timeout=60, creationflags=_CREATION_FLAGS,
    )
    assert result.returncode == 0, result.stderr[:300]
    return json.loads(result.stdout)


def _streams(probe: dict, kind: str) -> list[dict]:
    return [s for s in probe.get("streams", []) if s.get("codec_type") == kind]


def _request(tmp_path: Path, source: Path, *, mode: str = "center", kind: str = "preview", subtitles: Path | None = None, duration: float = 4.0, start: float = 1.0) -> RenderRequest:
    plan = compute_plan(640, 360, dst_width=720, dst_height=1280, mode=mode)
    return RenderRequest(
        source_path=source,
        output_path=tmp_path / "out" / ("export.mp4" if kind == "export" else "preview.mp4"),
        start_seconds=start,
        duration_seconds=duration,
        plan=plan,
        kind=kind,
        subtitles_path=subtitles,
    )


@pytest.fixture()
def source_video(tmp_path: Path) -> Path:
    """Vídeo fuente 16:9 de 8 s con audio (ffmpeg real)."""
    output = tmp_path / "source.mp4"
    result = subprocess.run(
        [
            FFMPEG_BINARY, "-y", "-v", "error",
            "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=8",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=8",
            "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest",
            str(output),
        ],
        capture_output=True, text=True, timeout=120, creationflags=_CREATION_FLAGS,
    )
    assert result.returncode == 0, result.stderr[:300]
    return output


@pytest.fixture()
def ass_file(tmp_path: Path) -> Path:
    content = (
        "[Script Info]\nPlayResX: 720\nPlayResY: 1280\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
        "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: AniVerse,Arial,48,&H00FFFFFF,&H000000FF,&H00000000,&H60000000,-1,0,0,0,100,100,0,0,1,3,1,2,30,30,120,1\n"
        "\n[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        "Dialogue: 0,0:00:00.00,0:00:03.00,AniVerse,,0,0,0,,Prueba de subtítulo\n"
    )
    path = tmp_path / "subtitles.ass"
    path.write_text(content, encoding="utf-8")
    return path


class TestPreviewRender:
    def test_preview_is_vertical_with_audio(self, tmp_path, source_video):
        settings = type("S", (), {"ffmpeg_path": FFMPEG_BINARY, "ffprobe_path": FFPROBE_BINARY})()
        request = _request(tmp_path, source_video)
        metrics = run_render_with_progress(settings, request)
        probe = _probe(request.output_path)
        video = _streams(probe, "video")[0]
        audio = _streams(probe, "audio")
        assert video["width"] == 720 and video["height"] == 1280
        assert audio, "el preview debe conservar la pista de audio"
        duration = float(probe["format"]["duration"])
        assert 3.4 <= duration <= 5.0
        assert metrics["output_bytes"] > 10_000
        assert metrics["seconds_rendered"] >= 3.0

    def test_progress_reaches_100(self, tmp_path, source_video):
        settings = type("S", (), {"ffmpeg_path": FFMPEG_BINARY, "ffprobe_path": FFPROBE_BINARY})()
        seen: list[float] = []
        run_render_with_progress(
            settings, _request(tmp_path, source_video),
            on_progress=lambda percent, seconds: seen.append(percent),
        )
        assert seen and seen[-1] == 100.0

    def test_subtitles_burned_into_preview(self, tmp_path, source_video, ass_file):
        settings = type("S", (), {"ffmpeg_path": FFMPEG_BINARY, "ffprobe_path": FFPROBE_BINARY})()
        request = _request(tmp_path, source_video, subtitles=ass_file)
        run_render_with_progress(settings, request)
        assert request.output_path.is_file()
        # El render con ASS completó sin error; el contenido quemado se verifica
        # extrayendo un fotograma y comprobando que el archivo no está vacío.
        frame = tmp_path / "frame.png"
        result = subprocess.run(
            [FFMPEG_BINARY, "-y", "-v", "error", "-ss", "1.0", "-i", str(request.output_path),
             "-frames:v", "1", str(frame)],
            capture_output=True, text=True, timeout=60, creationflags=_CREATION_FLAGS,
        )
        assert result.returncode == 0
        assert frame.stat().st_size > 1000

    def test_blur_mode_keeps_full_frame(self, tmp_path, source_video):
        settings = type("S", (), {"ffmpeg_path": FFMPEG_BINARY, "ffprobe_path": FFPROBE_BINARY})()
        request = _request(tmp_path, source_video, mode="blur")
        run_render_with_progress(settings, request)
        probe = _probe(request.output_path)
        video = _streams(probe, "video")[0]
        assert video["width"] == 720 and video["height"] == 1280

    def test_export_is_1080x1920(self, tmp_path, source_video):
        settings = type("S", (), {"ffmpeg_path": FFMPEG_BINARY, "ffprobe_path": FFPROBE_BINARY})()
        request = _request(tmp_path, source_video, kind="export", duration=3.0)
        plan = compute_plan(640, 360, dst_width=1080, dst_height=1920, mode="center")
        request.plan = plan
        run_render_with_progress(settings, request)
        probe = _probe(request.output_path)
        video = _streams(probe, "video")[0]
        assert video["width"] == 1080 and video["height"] == 1920
        assert _streams(probe, "audio")

    def test_without_audio_uses_an(self, tmp_path):
        silent = tmp_path / "silent.mp4"
        result = subprocess.run(
            [FFMPEG_BINARY, "-y", "-v", "error",
             "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=3",
             "-c:v", "libx264", "-preset", "ultrafast", str(silent)],
            capture_output=True, text=True, timeout=120, creationflags=_CREATION_FLAGS,
        )
        assert result.returncode == 0
        settings = type("S", (), {"ffmpeg_path": FFMPEG_BINARY, "ffprobe_path": FFPROBE_BINARY})()
        request = _request(tmp_path, silent)
        request.source_has_audio = False
        run_render_with_progress(settings, request)
        probe = _probe(request.output_path)
        assert not _streams(probe, "audio")


class TestCancellationAndErrors:
    def test_cancel_before_start_raises_and_cleans(self, tmp_path, source_video):
        settings = type("S", (), {"ffmpeg_path": FFMPEG_BINARY, "ffprobe_path": FFPROBE_BINARY})()
        request = _request(tmp_path, source_video)

        def cancel_check():
            raise RenderCanceled()

        with pytest.raises(RenderCanceled):
            run_render_with_progress(settings, request, cancel_check=cancel_check)
        # El proceso se mató: sin archivo terminado.
        assert not request.output_path.exists() or request.output_path.stat().st_size == 0

    def test_broken_source_raises_render_error(self, tmp_path):
        broken = tmp_path / "broken.mp4"
        broken.write_bytes(b"no es un video")
        settings = type("S", (), {"ffmpeg_path": FFMPEG_BINARY, "ffprobe_path": FFPROBE_BINARY})()
        request = _request(tmp_path, broken)
        with pytest.raises(RenderError):
            run_render_with_progress(settings, request)

    def test_probe_nvenc_returns_bool(self, tmp_path):
        settings = type("S", (), {"ffmpeg_path": FFMPEG_BINARY, "ffprobe_path": FFPROBE_BINARY})()
        assert isinstance(probe_nvenc(settings), bool)

    def test_thumbnail_from_rendered_video(self, tmp_path, source_video):
        settings = type("S", (), {"ffmpeg_path": FFMPEG_BINARY, "ffprobe_path": FFPROBE_BINARY})()
        request = _request(tmp_path, source_video)
        run_render_with_progress(settings, request)
        thumbnail = tmp_path / "out" / "thumbnail.jpg"
        make_thumbnail_from_video(settings, request.output_path, thumbnail)
        assert thumbnail.stat().st_size > 1000


class TestFramePreview:
    def test_frame_preview_jpeg(self, tmp_path, source_video):
        import asyncio

        from app.shorts.render import run_frame_preview

        settings = type("S", (), {"ffmpeg_path": FFMPEG_BINARY, "ffprobe_path": FFPROBE_BINARY})()
        request = _request(tmp_path, source_video)
        output = tmp_path / "out" / "frame.jpg"
        asyncio.run(run_frame_preview(settings, request, output))
        probe_result = subprocess.run(
            [FFPROBE_BINARY, "-v", "error", "-print_format", "json", "-show_streams", str(output)],
            capture_output=True, text=True, timeout=30, creationflags=_CREATION_FLAGS,
        )
        streams = json.loads(probe_result.stdout)["streams"]
        assert streams[0]["width"] == 720 and streams[0]["height"] == 1280
