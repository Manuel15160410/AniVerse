"""Pruebas del importador de episodios y la biblioteca.

Ejercitan ffprobe/ffmpeg REALES con vídeos sintéticos generados al vuelo:
metadatos (duración, resolución, fps, códecs), miniatura, deduplicación y
borrado sin tocar el archivo original.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.conftest import wait_task


@pytest.fixture()
def imported_episode(client, project, video_factory, require_ffmpeg):
    """Importa un vídeo sintético y espera a que la tarea termine."""
    video = video_factory("episodio_01.mp4")
    response = client.post(
        "/api/episodes/import",
        json={"path": str(video), "project_id": project["id"]},
    )
    assert response.status_code == 202, response.text
    body = response.json()
    task = wait_task(client, body["task"]["id"])
    assert task["status"] == "completed", task
    assert task["progress"] == 100
    episode = client.get(f"/api/episodes/{body['episode']['id']}").json()
    return episode, video


def test_import_extracts_real_metadata(client, project, video_factory, require_ffmpeg) -> None:
    video = video_factory("metadatos.mp4", seconds=3.0, width=640, height=360, fps=30)
    response = client.post(
        "/api/episodes/import", json={"path": str(video), "project_id": project["id"]}
    )
    assert response.status_code == 202
    body = response.json()

    # Respuesta inmediata: episodio en cola (pending) + tarea enqueued.
    assert body["episode"]["status"] == "pending"
    assert body["task"]["status"] in {"queued", "running"}

    task = wait_task(client, body["task"]["id"])
    assert task["status"] == "completed", task
    assert task["message"] == "Importación completada"

    detail = client.get(f"/api/episodes/{body['episode']['id']}")
    assert detail.status_code == 200
    episode = detail.json()

    # Metadatos REALES extraídos por ffprobe del vídeo sintético.
    assert episode["status"] == "ready"
    assert episode["extension"] == ".mp4"
    assert episode["file_name"] == "metadatos.mp4"
    assert episode["width"] == 640
    assert episode["height"] == 360
    assert episode["fps"] == pytest.approx(30.0, abs=0.01)
    assert episode["duration_seconds"] == pytest.approx(3.0, abs=0.5)
    assert episode["video_codec"]
    assert episode["has_audio"] is True
    assert episode["audio_codec"]
    assert episode["size_bytes"] == video.stat().st_size

    # La biblioteca lista el episodio con su miniatura disponible.
    listing = client.get("/api/episodes", params={"project_id": project["id"]})
    assert listing.status_code == 200
    page = listing.json()
    assert page["total"] == 1
    assert page["items"][0]["id"] == episode["id"]
    assert page["items"][0]["has_thumbnail"] is True
    assert page["items"][0]["thumbnail_url"]


def test_thumbnail_endpoint_serves_jpeg(client, imported_episode) -> None:
    episode, _ = imported_episode
    response = client.get(f"/api/episodes/{episode['id']}/thumbnail")
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/jpeg"
    assert response.content.startswith(b"\xff\xd8")  # firma JPEG


def test_import_all_supported_extensions(client, video_factory, require_ffmpeg) -> None:
    for extension in ("mp4", "mkv", "avi", "mov"):
        video = video_factory(f"episodio.{extension}")
        response = client.post("/api/episodes/import", json={"path": str(video)})
        assert response.status_code == 202, f"{extension}: {response.text}"
        body = response.json()
        task = wait_task(client, body["task"]["id"])
        assert task["status"] == "completed", f"{extension}: {task}"
        detail = client.get(f"/api/episodes/{body['episode']['id']}").json()
        assert detail["status"] == "ready", f"{extension}: {detail}"
        assert detail["duration_seconds"] > 0


def test_duplicate_import_rejected(client, video_factory, require_ffmpeg) -> None:
    video = video_factory("duplicado.mp4")
    first = client.post("/api/episodes/import", json={"path": str(video)})
    assert first.status_code == 202
    second = client.post("/api/episodes/import", json={"path": str(video)})
    assert second.status_code == 409
    assert second.json()["error"]["code"] == "duplicate_episode"


def test_import_without_project_uses_file_name_as_title(client, video_factory, require_ffmpeg) -> None:
    video = video_factory("TituloDelEpisodio.mkv")
    body = client.post("/api/episodes/import", json={"path": str(video)}).json()
    wait_task(client, body["task"]["id"])
    episode = client.get(f"/api/episodes/{body['episode']['id']}").json()
    assert episode["title"] == "TituloDelEpisodio"
    assert episode["project_id"] is None


def test_rename_and_move_episode_between_projects(client, project, video_factory, require_ffmpeg) -> None:
    video = video_factory("movible.mp4")
    body = client.post("/api/episodes/import", json={"path": str(video)}).json()
    episode_id = body["episode"]["id"]
    wait_task(client, body["task"]["id"])

    other_project = client.post("/api/projects", json={"name": "Otro proyecto"}).json()
    updated = client.patch(
        f"/api/episodes/{episode_id}",
        json={"title": "Nombre editable", "project_id": other_project["id"]},
    )
    assert updated.status_code == 200
    assert updated.json()["title"] == "Nombre editable"
    assert updated.json()["project_id"] == other_project["id"]

    unlinked = client.patch(f"/api/episodes/{episode_id}", json={"remove_project": True})
    assert unlinked.status_code == 200
    assert unlinked.json()["project_id"] is None


def test_delete_episode_keeps_source_file(client, imported_episode, data_dir) -> None:
    episode, video_path = imported_episode
    response = client.delete(f"/api/episodes/{episode['id']}")
    assert response.status_code == 204

    # El vídeo original NO se toca (importación por referencia).
    assert video_path.is_file()

    # La miniatura local sí se elimina.
    thumbnails = list((data_dir / "thumbnails").glob("*.jpg"))
    assert thumbnails == []

    assert client.get(f"/api/episodes/{episode['id']}").status_code == 404


def test_library_pagination_and_search(client, project, video_factory, require_ffmpeg) -> None:
    for index in range(3):
        video = video_factory(f"busqueda_{index}.mp4")
        body = client.post("/api/episodes/import", json={"path": str(video)}).json()
        assert wait_task(client, body["task"]["id"])["status"] == "completed"

    page_one = client.get("/api/episodes", params={"limit": 2, "offset": 0})
    assert page_one.status_code == 200
    assert len(page_one.json()["items"]) == 2
    assert page_one.json()["total"] == 3

    search = client.get("/api/episodes", params={"q": "busqueda_2"})
    assert search.status_code == 200
    assert search.json()["total"] == 1

    invalid_status = client.get("/api/episodes", params={"status": "inexistente"})
    assert invalid_status.status_code == 400
    assert invalid_status.json()["error"]["code"] == "invalid_status"
