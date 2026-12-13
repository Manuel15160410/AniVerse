"""Tareas en segundo plano: consulta, cancelación y progreso en vivo (SSE)."""

from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_task_manager
from app.config import Settings
from app.core.errors import AppError
from app.db.models import Task
from app.schemas import TaskPage, TaskRead
from app.services.task_manager import TaskManager

router = APIRouter(prefix="/tasks", tags=["tasks"])

VALID_TASK_STATUSES = ("queued", "running", "completed", "failed", "canceled")

_SSE_HEARTBEAT_SECONDS = 15.0


@router.get("", response_model=TaskPage)
def list_tasks(
    request: Request,
    db: Session = Depends(get_db),
    status: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> TaskPage:
    """Historial de tareas, más recientes primero."""
    settings: Settings = request.app.state.settings
    limit = max(1, min(limit, settings.max_page_size))
    offset = max(0, offset)

    conditions = []
    if status:
        if status not in VALID_TASK_STATUSES:
            raise AppError(400, "invalid_status", f"Estado inválido: {status}")
        conditions.append(Task.status == status)

    total = int(db.scalar(select(func.count()).select_from(Task).where(*conditions)) or 0)
    rows = db.scalars(
        select(Task)
        .where(*conditions)
        .order_by(Task.created_at.desc(), Task.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return TaskPage(
        items=[TaskRead.model_validate(task) for task in rows],
        total=total,
    )


@router.get("/stream")
async def stream_tasks(
    request: Request,
    task_id: str | None = None,
    manager: TaskManager = Depends(get_task_manager),
) -> StreamingResponse:
    """SSE con el progreso real de las tareas.

    Eventos: ``hello`` (conexión), ``task`` (snapshot de tarea) y comentarios
    ``: ping`` cada 15 s para mantener viva la conexión.

    Nota: esta ruta DEBE declararse antes que ``/{task_id}`` para que FastAPI
    no interprete 'stream' como un identificador de tarea.
    """
    subscriber = manager.subscribe()

    async def event_generator():
        try:
            yield 'event: hello\ndata: {"connected": true}\n\n'
            while True:
                if await request.is_disconnected():
                    break
                try:
                    kind, payload = await asyncio.wait_for(
                        subscriber.get(), timeout=_SSE_HEARTBEAT_SECONDS
                    )
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
                    continue
                if kind == "task" and (task_id is None or payload.get("id") == task_id):
                    data = json.dumps(payload, ensure_ascii=False)
                    yield f"event: task\ndata: {data}\n\n"
        finally:
            manager.unsubscribe(subscriber)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@router.get("/{task_id}", response_model=TaskRead)
def get_task(task_id: str, db: Session = Depends(get_db)) -> TaskRead:
    task = db.get(Task, task_id)
    if task is None:
        raise AppError(404, "task_not_found", "La tarea no existe.")
    return TaskRead.model_validate(task)


@router.post("/{task_id}/cancel", response_model=TaskRead)
async def cancel_task(
    task_id: str, manager: TaskManager = Depends(get_task_manager)
) -> TaskRead:
    """Solicita la cancelación (cooperativa) de una tarea."""
    snapshot = await manager.request_cancel(task_id)
    return TaskRead.model_validate(snapshot)
