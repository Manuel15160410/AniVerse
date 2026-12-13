"""Pruebas del sistema de tareas en segundo plano.

- Progreso real persistido y consultable.
- Cancelación cooperativa de una tarea en ejecución.
- Recuperación de tareas huérfanas tras reinicio.
- Canal SSE operativo.
"""

from __future__ import annotations

import asyncio
import time

import pytest

from tests.conftest import wait_task


def test_task_lifecycle_records_progress(client, project, video_factory, require_ffmpeg) -> None:
    video = video_factory("progreso.mp4")
    body = client.post(
        "/api/episodes/import", json={"path": str(video), "project_id": project["id"]}
    ).json()
    task = wait_task(client, body["task"]["id"])

    assert task["status"] == "completed"
    assert task["progress"] == 100
    assert task["started_at"] is not None
    assert task["finished_at"] is not None

    listing = client.get("/api/tasks", params={"status": "completed"})
    assert listing.status_code == 200
    assert listing.json()["total"] >= 1


def test_failed_import_marks_episode_error(client, video_factory, require_ffmpeg) -> None:
    # Un archivo .mp4 con contenido basura: ffprobe debe fallar con 422.
    fake = video_factory("corrupto.mp4")
    fake.write_bytes(b"esto no es un video mp4" * 100)

    body = client.post("/api/episodes/import", json={"path": str(fake)}).json()
    task = wait_task(client, body["task"]["id"])

    assert task["status"] == "failed"
    assert task["error"]
    episode = client.get(f"/api/episodes/{body['episode']['id']}").json()
    assert episode["status"] == "error"
    assert episode["error_message"]


def _wait_for_task_type(client, task_type: str, timeout: float = 5.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        listing = client.get("/api/tasks", params={"limit": 100}).json()
        for task in listing["items"]:
            if task["type"] == task_type:
                return task
        time.sleep(0.05)
    raise AssertionError(f"No apareció la tarea de tipo {task_type}")


def test_cancel_running_task(client, require_ffmpeg) -> None:
    """Registra un trabajo lento de prueba y verifica la cancelación."""
    manager = client.app.state.task_manager

    async def slow_job(ctx):
        for step in range(10, 91, 10):
            ctx.report(step, f"Paso {step}")
            await asyncio.sleep(0.2)

    manager.register_job_type("test_slow", slow_job)

    # Encola a través del portal del TestClient (mismo loop de la app).
    client.portal.start_task_soon(manager.submit, "test_slow", {})
    task = _wait_for_task_type(client, "test_slow")

    response = client.post(f"/api/tasks/{task['id']}/cancel")
    assert response.status_code == 200

    final = wait_task(client, task["id"])
    assert final["status"] == "canceled", final
    assert final["error"]


def test_cancel_unknown_task_returns_404(client) -> None:
    response = client.post("/api/tasks/no-existe/cancel")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "task_not_found"


def test_orphaned_tasks_marked_failed_on_restart(data_dir) -> None:
    """Una tarea 'running' de un proceso anterior debe quedar como fallida."""
    from app.config import get_settings
    from app.db.database import create_engine_for, init_db, make_session_factory
    from app.db.models import Task
    from app.main import create_app
    from fastapi.testclient import TestClient

    settings = get_settings()
    engine = create_engine_for(settings.db_path)
    init_db(engine)
    with make_session_factory(engine)() as session:
        session.add(Task(type="import_episode", status="running", progress=30))
        session.commit()
    engine.dispose()

    # "Reinicio": nueva aplicación sobre el mismo directorio de datos.
    app = create_app()
    with TestClient(app) as client:
        listing = client.get("/api/tasks", params={"status": "failed"})
        assert listing.status_code == 200
        items = listing.json()["items"]
        assert items, "La tarea huérfana debería aparecer como fallida"
        assert any("reinicio" in (task["error"] or "").lower() for task in items)


def test_sse_stream_is_event_stream(client, require_ffmpeg) -> None:
    """El canal SSE responde con el content-type correcto."""
    with client.stream("GET", "/api/tasks/stream") as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
