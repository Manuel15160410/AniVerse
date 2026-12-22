"""Pruebas de integración del motor de análisis.

- Migraciones versionadas sobre una base Fase 2 EXISTENTE (datos intactos).
- Pipeline completo con MODELOS REALES cuando están descargados (si no,
  se omiten — nunca se simulan inferencias).
- Cancelación y recuperación del análisis.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from tests.conftest import FFMPEG_BINARY, wait_task  # noqa: E402

MODELS_DIR_REQUIRED = {
    "transnetv2": "transnetv2.onnx",
    "wd14-vit-v3": "model.onnx",
    "siglip-base-16-224": "vision_model.onnx",
    "faster-whisper-large-v3-turbo": "model.bin",
    "silero-vad": "silero_vad.onnx",
}


# ------------------------------------------------------------------ migraciones
def test_migration_0002_preserves_fase2_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Una base con SOLO la migración 0001 (Fase 2) recibe 0002 sin perder filas."""
    from sqlalchemy import text

    from app.config import get_settings
    from app.db.database import create_engine_for, init_db, make_session_factory
    from app.db.models import Episode, Project
    from app.db.migrations import _m0001_fase2_base

    monkeypatch.setenv("ANIVERSE_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    settings = get_settings()
    engine = create_engine_for(settings.db_path)

    # Simular una instalación de Fase 2: migración 0001 + datos reales.
    _m0001_fase2_base(engine)
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE IF NOT EXISTS schema_migrations ("
                "version TEXT PRIMARY KEY, name TEXT NOT NULL, applied_at TEXT NOT NULL)"
            )
        )
        conn.execute(
            text("INSERT INTO schema_migrations (version, name, applied_at) VALUES ('0001','fase2_base','x')")
        )
    with make_session_factory(engine)() as session:
        project = Project(name="Proyecto preservado")
        session.add(project)
        session.commit()
        session.add(Episode(project_id=project.id, title="Episodio preservado", original_path="C:\\v.mp4", file_name="v.mp4", extension=".mp4", status="ready"))
        session.commit()
        project_id, episode_id = project.id, None
        episode_id = session.query(Episode).first().id
    engine.dispose()

    # "Reinicio" con el esquema completo: la migración 0002 debe aplicarse.
    engine2 = create_engine_for(settings.db_path)
    applied = init_db(engine2)
    assert any("0002" in entry for entry in applied)
    with make_session_factory(engine2)() as session:
        assert session.query(Project).count() == 1
        preserved = session.get(Episode, episode_id)
        assert preserved is not None and preserved.title == "Episodio preservado"
        # Tablas nuevas presentes y vacías.
        count = session.execute(text("SELECT COUNT(*) FROM scenes")).scalar()
        assert count == 0
        assert session.execute(text("SELECT COUNT(*) FROM model_registry")).scalar() == 0
    engine2.dispose()
    get_settings.cache_clear()


# ------------------------------------------------------------------ modelos reales
# (el fixture require_models vive en conftest: junction de data/models real)


def _make_multiscene_video(path: Path, segments: list[tuple[str, float]], width=320, height=180) -> None:
    """Vídeo sintético con cortes duros entre colores + tono por segmento."""
    import subprocess

    assert FFMPEG_BINARY
    inputs: list[str] = []
    for color, seconds in segments:
        inputs += ["-f", "lavfi", "-i", f"color=c={color}:size={width}x{height}:rate=25:duration={seconds}"]
    total = sum(seconds for _, seconds in segments)
    command = [FFMPEG_BINARY, "-y", "-v", "error", *inputs]
    # Audio tonal presente: ejercita RMS/VAD/ASR con pista real.
    total = sum(seconds for _, seconds in segments)
    command += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={total}"]
    audio_index = len(segments)
    if len(segments) > 1:
        filter_parts = (
            "".join(f"[{i}:v]" for i in range(len(segments)))
            + f"concat=n={len(segments)}:v=1:a=0[outv]"
        )
        command += [
            "-filter_complex", filter_parts,
            "-map", "[outv]", "-map", f"{audio_index}:a",
            "-c:a", "aac", "-shortest",
        ]
    else:
        command += ["-map", "0:v", "-map", f"{audio_index}:a", "-c:a", "aac", "-shortest"]
    command.append(str(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(command, capture_output=True, text=True, timeout=120, creationflags=0x08000000 if sys.platform == "win32" else 0)
    if result.returncode != 0:
        raise RuntimeError(
            f"ffmpeg no pudo crear el vídeo multiescena:\nCMD: {command}\nSTDERR: {result.stderr[:600]}"
        )


def test_transnetv2_finds_known_cuts(tmp_path: Path, data_dir, require_models) -> None:
    from app.analysis.scenes.transnet import TransNetV2Detector
    from app.analysis import frames as frames_mod
    from app.config import get_settings

    settings = get_settings()
    video = tmp_path / "multiescena.mp4"
    _make_multiscene_video(video, [("red", 4.0), ("blue", 4.0), ("green", 4.0), ("yellow", 4.0)])
    tnet_dir = tmp_path / "tnet"
    frames_mod.extract_frames(settings, video, tnet_dir, fps=25.0, width=48, height=27, jpeg_quality=2)
    detector = TransNetV2Detector(settings.models_path / "transnetv2" / "transnetv2.onnx")
    cuts = detector.detect_cut_timestamps(tnet_dir, video_fps=25.0)
    # Cortes verdaderos en t=4, 8, 12 (±0.5 s de tolerancia).
    assert 2 <= len(cuts) <= 6
    assert any(abs(cut - 4.0) <= 0.6 for cut in cuts)
    assert any(abs(cut - 8.0) <= 0.6 for cut in cuts)


def test_wd14_real_inference(tmp_path: Path, data_dir, require_models) -> None:
    from app.analysis.vision.wd14 import WD14Tagger
    from app.config import get_settings

    settings = get_settings()
    _make_multiscene_video(tmp_path / "f.mp4", [("red", 1.0)])
    from app.analysis import frames as frames_mod

    frames = frames_mod.extract_frames(settings, tmp_path / "f.mp4", tmp_path / "fr", fps=2.0, width=448, height=448)
    tagger = WD14Tagger(settings.models_path / "wd14-vit-v3")
    results = tagger.tag_frames(frames[:2], threshold=0.35)
    assert len(results) == 2
    for result in results:
        assert isinstance(result["general"], list)
        assert isinstance(result["action_hits"], dict)
        # Nada inventado: las etiquetas de acción usadas existen en el vocabulario.
        assert set(result["action_hits"]).issubset(set(tagger.action_tags))


def test_siglip_real_inference(tmp_path: Path, data_dir, require_models) -> None:
    from app.analysis.vision.siglip import SiglipScorer
    from app.config import get_settings
    from app.analysis import frames as frames_mod

    settings = get_settings()
    _make_multiscene_video(tmp_path / "g.mp4", [("blue", 1.0)])
    frames = frames_mod.extract_frames(settings, tmp_path / "g.mp4", tmp_path / "fr2", fps=2.0, width=256, height=256)
    scorer = SiglipScorer(settings.models_path / "siglip-base-16-224")
    results = scorer.score_frames(frames[:2])
    assert len(results) == 2
    categories = results[0]["categories"]
    assert len(categories) == 14  # catálogo completo de categorías
    assert all(0.0 <= score <= 1.0 for score in categories.values())


def test_vad_true_negative_on_sine(tmp_path: Path, data_dir, require_models) -> None:
    """Un tono puro no es voz: Silero VAD no debe producir segmentos de voz."""
    from app.analysis.audio_features import iter_pcm
    from app.analysis.vad import SileroVAD
    from app.config import get_settings

    settings = get_settings()
    video = tmp_path / "tono.mp4"
    import subprocess

    assert FFMPEG_BINARY
    subprocess.run(
        [FFMPEG_BINARY, "-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=3", "-f", "lavfi", "-i", "color=c=black:size=160x90:rate=10:duration=3", "-shortest", "-c:v", "libx264", "-preset", "ultrafast", str(video)],
        capture_output=True, timeout=60, creationflags=0x08000000 if sys.platform == "win32" else 0,
    )
    vad = SileroVAD(settings.models_path / "silero-vad" / "silero_vad.onnx")
    segments = vad.speech_segments(iter_pcm(settings, video))
    assert segments == [] or max((e - s for s, e in segments), default=0.0) < 0.5


def test_full_pipeline_with_real_models(client, video_factory, require_models) -> None:
    """Análisis end-to-end REAL: importar → analizar → resultados en SQLite."""
    video = video_factory("analisis_e2e.mp4", seconds=12.0)
    _make_multiscene_video(video, [("red", 3.0), ("blue", 3.0), ("green", 3.0), ("yellow", 3.0)])
    body = client.post("/api/episodes/import", json={"path": str(video)}).json()
    assert wait_task(client, body["task"]["id"])["status"] == "completed"
    episode_id = body["episode"]["id"]

    analyze = client.post(f"/api/episodes/{episode_id}/analyze", json={"language": "auto"})
    assert analyze.status_code == 202, analyze.text
    task = wait_task(client, analyze.json()["task"]["id"], timeout=600)
    assert task["status"] == "completed", task

    sessions = client.get(f"/api/episodes/{episode_id}/analysis").json()
    assert sessions["total"] >= 1
    session = sessions["items"][0]
    assert session["status"] == "completed"
    assert session["scene_count"] >= 3
    assert session["timings_json"]["stages_seconds"]["transnet_inferencia"] >= 0
    assert session["vram_peak_mb"] is not None and session["vram_peak_mb"] < 7000

    scenes = client.get(f"/api/episodes/{episode_id}/scenes", params={"order": "score_desc"}).json()
    assert scenes["total"] >= 3
    first = scenes["items"][0]
    assert first["combined_score"] > 0
    assert first["score_breakdown"]["signals"]["motion"]["normalized"] >= 0.0
    assert first["representative_frame_url"]
    frame = client.get(first["representative_frame_url"])
    assert frame.status_code == 200 and frame.content.startswith(b"\xff\xd8")

    # Filtrado por categoría semántica (aunque sin resultados: 0 es válido).
    filtered = client.get(
        f"/api/episodes/{episode_id}/scenes", params={"category": "fight"}
    ).json()
    assert filtered["total"] <= scenes["total"]

    # Marcado manual persistente.
    marked = client.patch(f"/api/scenes/{first['id']}/mark", json={"marked": True, "note": "buena"})
    assert marked.status_code == 200 and marked.json()["user_marked"] is True

    # Candidatos = top por puntuación (página de 2; 'total' cuenta todo).
    candidates = client.get(f"/api/episodes/{episode_id}/candidates", params={"top": 2}).json()
    assert len(candidates["items"]) <= 2
    if len(candidates["items"]) == 2:
        assert candidates["items"][0]["combined_score"] >= candidates["items"][1]["combined_score"]
    assert candidates["total"] == scenes["total"]  # el conteo no se pagina

    # Los resultados sobreviven a un "reinicio" (nueva app, misma BD).
    from app.config import get_settings
    from app.main import create_app
    from fastapi.testclient import TestClient

    app = create_app()
    with TestClient(app) as client2:
        again = client2.get(f"/api/episodes/{episode_id}/scenes").json()
        assert again["total"] == scenes["total"]
    get_settings.cache_clear()


def test_cancel_analysis_queued(client, video_factory, require_models) -> None:
    video = video_factory("cancelable.mp4", seconds=8.0)
    _make_multiscene_video(video, [("red", 4.0), ("blue", 4.0)])
    body = client.post("/api/episodes/import", json={"path": str(video)}).json()
    wait_task(client, body["task"]["id"])
    analyze = client.post(f"/api/episodes/{body['episode']['id']}/analyze", json={})
    task_id = analyze.json()["task"]["id"]
    cancel = client.post(f"/api/tasks/{task_id}/cancel")
    assert cancel.status_code == 200
    final = wait_task(client, task_id)
    assert final["status"] in {"canceled", "completed"}  # cancelada o ya terminada
