"""Pruebas de seguridad del importador y del token opcional.

- Rutas relativas, URLs, UNC y nombres reservados se rechazan.
- Solo extensiones de vídeo permitidas.
- El archivo nunca se interpreta como programa: se rechaza .exe/.bat.
- Token opcional: si ANIVERSE_API_TOKEN está definido, /api exige Bearer.
"""

from __future__ import annotations

import pytest


@pytest.fixture()
def sample_video(video_factory, require_ffmpeg):
    return video_factory("real.mp4")


def test_reject_relative_path(client) -> None:
    response = client.post("/api/episodes/import", json={"path": "relativo.mp4"})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_path"


def test_reject_urls(client) -> None:
    for url in ("http://servidor/video.mp4", "https://servidor/video.mkv", "ftp://x/v.avi"):
        response = client.post("/api/episodes/import", json={"path": url})
        assert response.status_code == 400, url
        assert response.json()["error"]["code"] == "invalid_path"


def test_reject_unc_network_paths(client) -> None:
    response = client.post(
        "/api/episodes/import", json={"path": "\\\\SERVIDOR\\share\\video.mp4"}
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_path"


def test_reject_unsupported_extensions(client, tmp_path) -> None:
    for name in ("programa.exe", "script.bat", "nota.txt", "archivo.mp5"):
        fake = tmp_path / name
        fake.write_bytes(b"no es un video")
        response = client.post("/api/episodes/import", json={"path": str(fake)})
        assert response.status_code == 400, name
        assert response.json()["error"]["code"] == "unsupported_extension"


def test_reject_windows_reserved_names(client, tmp_path) -> None:
    fake = tmp_path / "CON.mp4"
    fake.write_bytes(b"x")
    response = client.post("/api/episodes/import", json={"path": str(fake)})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_path"


def test_reject_missing_file(client, tmp_path) -> None:
    response = client.post(
        "/api/episodes/import", json={"path": str(tmp_path / "no-existe.mp4")}
    )
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "file_not_found"


def test_reject_extra_fields_on_import(client, sample_video) -> None:
    response = client.post(
        "/api/episodes/import",
        json={"path": str(sample_video), "cmd": "malicioso"},
    )
    assert response.status_code == 422


def test_unknown_route_uses_error_envelope(client) -> None:
    response = client.get("/api/esta-ruta-no-existe")
    assert response.status_code == 404
    body = response.json()
    assert set(body["error"].keys()) >= {"code", "message"}


class TestOptionalApiToken:
    """El token es opcional; si se define, protege todas las rutas /api."""

    @pytest.fixture()
    def token_client(self, data_dir, monkeypatch):
        monkeypatch.setenv("ANIVERSE_API_TOKEN", "secreto-local-123")
        from app.config import get_settings
        from app.main import create_app
        from fastapi.testclient import TestClient

        get_settings.cache_clear()
        app = create_app()
        try:
            with TestClient(app) as test_client:
                yield test_client
        finally:
            get_settings.cache_clear()

    def test_requests_without_token_are_rejected(self, token_client) -> None:
        response = token_client.get("/api/system/status")
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "unauthorized"

    def test_requests_with_valid_token_pass(self, token_client) -> None:
        response = token_client.get(
            "/api/system/status", headers={"Authorization": "Bearer secreto-local-123"}
        )
        assert response.status_code == 200

    def test_health_remains_open_for_electron(self, token_client) -> None:
        response = token_client.get("/api/health")
        assert response.status_code == 200
