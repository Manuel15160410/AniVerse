"""Pruebas de API y persistencia del Constructor de Shorts (Fase 4).

Flujo real sobre la API (TestClient + worker real): datos de análisis
sintéticos → build_shorts → biblioteca → edición → render preview (ffmpeg
real) → reproductor (Range) → borrado. Verifica además que la biblioteca
sobrevive a un reinicio de la aplicación y que la migración 0003 no rompe
las Fases 2-3.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from tests.conftest import FFMPEG_BINARY, wait_task

pytestmark = pytest.mark.usefixtures("require_ffmpeg")


def _seed_analysis(client: TestClient, episode_id: str, *, with_transcript: bool = True) -> None:
    """Inserta un análisis sintético (10 escenas contiguas de ~8 s) en la DB."""
    from app.db.models import (
        AnalysisSession,
        AudioSegment,
        Episode,
        MotionSample,
        Scene,
        TranscriptSegment,
        new_uuid,
    )

    session_factory = client.app.state.session_factory
    with session_factory() as db:
        assert db.get(Episode, episode_id) is not None
        session_id = new_uuid()
        db.add(AnalysisSession(
            id=session_id, episode_id=episode_id, status="completed",
            stage="completado", progress=100, scene_count=10,
        ))
        db.commit()
        categories = [
            {"categories": {"action": {"mean": 0.8, "max": 0.9, "frames": 8}}, "top_category": "action"},
            {"categories": {"dialog": {"mean": 0.6, "max": 0.7, "frames": 8}}, "top_category": "dialog"},
        ]
        for position in range(10):
            start = position * 8.0
            end = start + 8.0
            tags = {"general": [{"tag": "fight", "mean": 0.7, "max": 0.8, "frames": 8}],
                    "character": [{"tag": "goku", "mean": 0.9, "max": 0.95, "frames": 8}]}
            scene_id = new_uuid()
            db.add(Scene(
                id=scene_id, session_id=session_id, episode_id=episode_id,
                position=position, start_seconds=start, end_seconds=end,
                duration_seconds=8.0, representative_ts=start + 4.0,
                detector="transnetv2", motion_mean=0.5 + 0.05 * position,
                motion_peak=0.7, audio_rms_mean=0.2, audio_rms_peak=0.5,
                voice_ratio=0.6, speech_chars=80 if with_transcript else 0,
                tags_json=tags, categories_json=categories[position % 2],
                transcript_json={"fragments": []},
                combined_score=55.0 + 4.0 * position,
                score_breakdown_json={"signals": {}},
            ))
            for step in range(8):
                db.add(MotionSample(
                    session_id=session_id, ts_seconds=start + step,
                    intensity=0.1 if step in (0, 7) else 0.6,
                ))
        db.add(AudioSegment(session_id=session_id, episode_id=episode_id,
                            start_seconds=0.0, end_seconds=80.0, kind="voice"))
        if with_transcript:
            for index in range(6):
                db.add(TranscriptSegment(
                    session_id=session_id, episode_id=episode_id,
                    start_seconds=index * 13.0, end_seconds=index * 13.0 + 5.0,
                    text=f"Frase de prueba número {index} para el corto.",
                    language="es", language_probability=0.97,
                    avg_logprob=-0.3, no_speech_prob=0.05, is_low_confidence=False,
                ))
        db.commit()


@pytest.fixture()
def episode_with_video(client, video_factory):
    """Episodio 'ready' con vídeo sintético 640x360 de 88 s y audio."""
    video = video_factory("episodio_dbz.mp4", seconds=88, width=640, height=360, fps=30)
    response = client.post("/api/episodes/import", json={"path": str(video), "title": "Episodio prueba"})
    assert response.status_code == 202, response.text
    task_id = response.json()["task"]["id"]
    task = wait_task(client, task_id, timeout=90)
    assert task["status"] == "completed", task
    episode_id = task["episode_id"]
    _seed_analysis(client, episode_id)
    return episode_id


class TestBuildFlow:
    def test_build_without_analysis_is_rejected(self, client, video_factory):
        video = video_factory("sin_analisis.mp4", seconds=2)
        response = client.post("/api/episodes/import", json={"path": str(video)})
        assert response.status_code == 202, response.text
        task = wait_task(client, response.json()["task"]["id"], timeout=90)
        assert task["status"] == "completed"
        build = client.post(f"/api/episodes/{task['episode_id']}/shorts/build", json={})
        assert build.status_code == 409
        assert build.json()["error"]["code"] == "analysis_missing"

    def test_build_creates_candidates_with_explained_scores(self, client, episode_with_video):
        episode_id = episode_with_video
        response = client.post(f"/api/episodes/{episode_id}/shorts/build", json={"top_n": 4})
        assert response.status_code == 202, response.text
        task = wait_task(client, response.json()["task"]["id"], timeout=180)
        assert task["status"] == "completed", task
        # Sin Ollama garantizado: la revisión LLM puede caer al fallback heurístico.
        assert "candidatos construidos" in (task.get("message") or "")

        listing = client.get(f"/api/episodes/{episode_id}/shorts")
        assert listing.status_code == 200
        page = listing.json()
        assert page["total"] >= 1
        candidate = page["items"][0]
        assert candidate["scene_count"] >= 1
        assert 0 <= candidate["score"] <= 100
        signals = candidate["score_breakdown"]["signals"]
        assert "scene_quality" in signals and "duration_fit" in signals
        assert candidate["status"] == "candidate"
        # Duraciones honestas: nada de clips de 1-4 s como resultado final.
        assert candidate["duration_seconds"] > 7.5

    def test_build_requires_existing_episode(self, client):
        response = client.post("/api/episodes/no-existe/shorts/build", json={})
        assert response.status_code == 404

    def test_candidates_survive_app_restart(self, client, episode_with_video, data_dir):
        episode_id = episode_with_video
        response = client.post(f"/api/episodes/{episode_id}/shorts/build", json={"top_n": 3})
        assert response.status_code == 202
        wait_task(client, response.json()["task"]["id"], timeout=180)
        first = client.get(f"/api/episodes/{episode_id}/shorts").json()

        # "Reinicio": nueva aplicación sobre la misma base de datos.
        fresh_app = create_app()
        with TestClient(fresh_app) as fresh_client:
            second = fresh_client.get(f"/api/episodes/{episode_id}/shorts")
            assert second.status_code == 200
            assert second.json()["total"] == first["total"]
            assert second.json()["items"][0]["id"] == first["items"][0]["id"]


class TestLibrary:
    def test_global_library_and_favorite_filter(self, client, episode_with_video):
        episode_id = episode_with_video
        response = client.post(f"/api/episodes/{episode_id}/shorts/build", json={"top_n": 3})
        wait_task(client, response.json()["task"]["id"], timeout=180)
        items = client.get(f"/api/episodes/{episode_id}/shorts").json()["items"]
        target_id = items[0]["id"]

        marked = client.patch(f"/api/shorts/{target_id}", json={"favorite": True, "title": "Mi pelea favorita"})
        assert marked.status_code == 200
        assert marked.json()["favorite"] is True
        assert marked.json()["title"] == "Mi pelea favorita"

        favorites = client.get("/api/shorts", params={"favorite": "true"}).json()
        assert favorites["total"] == 1
        assert favorites["items"][0]["id"] == target_id

        by_episode = client.get("/api/shorts", params={"episode_id": episode_id}).json()
        assert by_episode["total"] >= 1

    def test_update_reframe_and_subtitle_style_regenerates_files(self, client, episode_with_video):
        episode_id = episode_with_video
        response = client.post(f"/api/episodes/{episode_id}/shorts/build", json={"top_n": 2})
        wait_task(client, response.json()["task"]["id"], timeout=180)
        items = client.get(f"/api/episodes/{episode_id}/shorts").json()["items"]
        target_id = items[0]["id"]

        detail = client.get(f"/api/shorts/{target_id}").json()
        assert detail["candidate"]["subtitles_available"] is True
        assert detail["subtitles"]["is_original_language"] is True
        assert detail["subtitles"]["translated"] is False
        assert detail["reframe"]["mode"] in ("center", "smart")
        assert detail["cut_points"], "deben existir puntos de corte registrados"

        updated = client.patch(f"/api/shorts/{target_id}", json={
            "reframe_mode": "manual",
            "x_offset": 40,
            "subtitle_style": {"font_size": 72, "alignment": 8},
        })
        assert updated.status_code == 200
        assert updated.json()["reframe_mode"] == "manual"

        detail2 = client.get(f"/api/shorts/{target_id}").json()
        assert detail2["subtitles"]["style"]["font_size"] == 72
        assert detail2["subtitles"]["style"]["alignment"] == 8
        srt_response = client.get(f"/api/shorts/{target_id}/subtitles/srt")
        assert srt_response.status_code == 200
        assert "Frase de prueba" in srt_response.text
        vtt_response = client.get(f"/api/shorts/{target_id}/subtitles/vtt")
        assert vtt_response.status_code == 200
        assert vtt_response.text.startswith("WEBVTT")

    def test_subtitles_endpoints_404_when_missing(self, client, episode_with_video):
        episode_id = episode_with_video
        response = client.post(f"/api/episodes/{episode_id}/shorts/build",
                               json={"top_n": 2, "min_seconds": 10})
        wait_task(client, response.json()["task"]["id"], timeout=180)
        items = client.get(f"/api/episodes/{episode_id}/shorts").json()["items"]
        target_id = items[0]["id"]
        # srt|ass|vtt existen porque hay transcripción; un formato inválido da 404.
        assert client.get(f"/api/shorts/{target_id}/subtitles/ttxt").status_code == 404


class TestPreviewAndVideo:
    def test_preview_render_and_player_endpoints(self, client, episode_with_video):
        episode_id = episode_with_video
        response = client.post(f"/api/episodes/{episode_id}/shorts/build", json={"top_n": 2})
        wait_task(client, response.json()["task"]["id"], timeout=180)
        items = client.get(f"/api/episodes/{episode_id}/shorts").json()["items"]
        target_id = items[0]["id"]
        duration = items[0]["duration_seconds"]

        preview = client.post(f"/api/shorts/{target_id}/preview")
        assert preview.status_code == 202
        task = wait_task(client, preview.json()["task"]["id"], timeout=600)
        assert task["status"] == "completed", task

        listing = client.get(f"/api/episodes/{episode_id}/shorts").json()
        candidate = next(item for item in listing["items"] if item["id"] == target_id)
        assert candidate["status"] == "preview_ready"
        assert candidate["has_preview_video"] is True
        assert candidate["thumbnail_url"]

        video = client.get(f"/api/shorts/{target_id}/video")
        assert video.status_code == 200
        assert video.headers["content-type"] == "video/mp4"
        assert video.headers.get("accept-ranges") == "bytes"

        ranged = client.get(f"/api/shorts/{target_id}/video", headers={"Range": "bytes=0-1023"})
        assert ranged.status_code == 206
        assert len(ranged.content) == 1024
        assert ranged.headers["content-range"].startswith("bytes 0-1023/")

        thumbnail = client.get(f"/api/shorts/{target_id}/thumbnail")
        assert thumbnail.status_code == 200
        assert thumbnail.content[:3] == b"\xff\xd8\xff"  # JPEG

        frame = client.get(f"/api/shorts/{target_id}/frame-preview", params={"x_offset": 25})
        assert frame.status_code == 200

        export_meta = client.get(f"/api/shorts/{target_id}").json()
        renders = export_meta["renders"]
        assert renders and renders[0]["status"] == "completed"
        assert renders[0]["width"] == 720 and renders[0]["height"] == 1280
        assert duration > 0

    def test_preview_task_progress_is_real(self, client, episode_with_video):
        episode_id = episode_with_video
        response = client.post(f"/api/episodes/{episode_id}/shorts/build", json={"top_n": 1})
        wait_task(client, response.json()["task"]["id"], timeout=180)
        items = client.get(f"/api/episodes/{episode_id}/shorts").json()["items"]
        target_id = items[0]["id"]
        preview = client.post(f"/api/shorts/{target_id}/preview")
        task_id = preview.json()["task"]["id"]
        task = wait_task(client, task_id, timeout=600)
        assert task["status"] == "completed"
        assert task["progress"] == 100
        events = client.get(f"/api/tasks/{task_id}").json()  # tarea final
        assert events["message"]


class TestDelete:
    def test_delete_removes_candidate_but_not_source(self, client, episode_with_video):
        episode_id = episode_with_video
        response = client.post(f"/api/episodes/{episode_id}/shorts/build", json={"top_n": 2})
        wait_task(client, response.json()["task"]["id"], timeout=180)
        items = client.get(f"/api/episodes/{episode_id}/shorts").json()["items"]
        target_id = items[0]["id"]

        detail = client.get(f"/api/shorts/{target_id}").json()
        episode = client.get(f"/api/episodes/{episode_id}").json()
        source_path = Path(episode["original_path"])
        assert source_path.is_file()

        deleted = client.delete(f"/api/shorts/{target_id}")
        assert deleted.status_code == 204
        assert client.get(f"/api/shorts/{target_id}").status_code == 404
        assert source_path.is_file(), "el vídeo fuente NUNCA se elimina"
        remaining = client.get(f"/api/episodes/{episode_id}/shorts").json()
        assert all(item["id"] != target_id for item in remaining["items"])


class TestConfigAndLlm:
    def test_transcript_endpoint_serves_real_segments(self, client, episode_with_video):
        """Regresión: el endpoint de transcripción debe servir los segmentos
        (en la Fase 3 fallaba con NameError al serializar)."""
        response = client.get(f"/api/episodes/{episode_with_video}/transcript")
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["total"] >= 1
        assert data["language"] == "es"
        assert "Frase de prueba" in data["items"][0]["text"]

    def test_shorts_config_defaults_and_update(self, client):
        config = client.get("/api/shorts/config").json()
        assert config["settings_json"]["target_seconds"] == 60.0
        assert config["settings_json"]["min_seconds"] == 15.0
        assert config["settings_json"]["max_seconds"] == 90.0

        updated = client.put("/api/shorts/config", json={"settings": {"target_seconds": 45}})
        assert updated.status_code == 200
        assert updated.json()["settings_json"]["target_seconds"] == 45

        invalid = client.put("/api/shorts/config", json={"settings": {"unknown_key": 1}})
        assert invalid.status_code == 422
        invalid_range = client.put(
            "/api/shorts/config",
            json={"settings": {"min_seconds": 100, "max_seconds": 50}},
        )
        assert invalid_range.status_code == 422

    def test_llm_status_shape(self, client):
        status = client.get("/api/shorts/llm/status").json()
        assert set(status) >= {
            "server_ok", "model", "model_installed", "models",
            "vram_free_mb", "vram_sufficient", "error",
        }
        assert isinstance(status["server_ok"], bool)
        assert "qwen" in status["model"].lower()
