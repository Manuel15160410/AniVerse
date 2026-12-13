"""Pruebas de /api/health y /api/system/status."""

from __future__ import annotations


def test_health(client) -> None:
    response = client.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["app"] == "AniVerse Shorts Generator"


def test_system_status_reports_storage(client, data_dir) -> None:
    response = client.get("/api/system/status")
    assert response.status_code == 200
    body = response.json()

    assert body["app"]["version"]
    assert body["storage"]["data_dir"] == str(data_dir)
    assert body["storage"]["db_path"].endswith("aniverse.db")
    assert body["storage"]["project_count"] == 0
    assert body["storage"]["episode_count"] == 0

    # FFmpeg está instalado en la máquina de desarrollo; si no lo estuviera,
    # found=False es un resultado válido (no debe colgarse la petición).
    ffmpeg = body["ffmpeg"]
    assert isinstance(ffmpeg["found"], bool)
    if ffmpeg["found"]:
        assert "ffmpeg" in (ffmpeg["version"] or "").lower()
        assert ffmpeg["ffmpeg_path"]
