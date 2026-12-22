"""Gestor de tareas en segundo plano (cola local en proceso, sin Redis).

Diseño:
- Un único worker asyncio ejecuta los trabajos en orden (evita carreras y,
  en fases futuras, la contención de la GPU).
- Progreso REAL: cada trabajo reporta pasos concretos; cada reporte se
  persiste en SQLite (tabla ``tasks`` + ``task_events``) y se emite a los
  suscriptores SSE de la interfaz.
- Cancelación cooperativa: el trabajo consulta ``ctx.check_cancel()`` entre
  pasos; ``report()`` también aborta si la tarea ya fue cancelada.
- Los trabajos deben ser cortos entre reportes para que la cancelación y el
  progreso se sientan inmediatos.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from app.core.errors import AppError
from app.db.models import Episode, Task, TaskEvent, utcnow
from app.schemas.tasks import TaskRead

if TYPE_CHECKING:  # pragma: no cover
    from app.config import Settings

logger = logging.getLogger(__name__)

#: Estados activos (se marcan como fallidos al reiniciar el proceso).
ACTIVE_TASK_STATUSES = ("queued", "running")


class JobCanceled(Exception):
    """Señal interna: la tarea fue cancelada por el usuario."""


def task_to_dict(task: Task) -> dict:
    """Serializa una tarea a dict JSON-ready (para SSE y respuestas)."""
    return TaskRead.model_validate(task).model_dump(mode="json")


class JobContext:
    """Contexto que reciben los trabajos en segundo plano."""

    def __init__(
        self,
        manager: "TaskManager",
        task_id: str,
        payload: dict[str, Any],
        session_factory: Any,
        cancel_event: asyncio.Event,
        settings: "Settings",
        loop: asyncio.AbstractEventLoop | None = None,
    ) -> None:
        self.manager = manager
        self.task_id = task_id
        self.payload = payload
        self.session_factory = session_factory
        self.settings = settings
        self._cancel_event = cancel_event
        self._loop = loop

    def check_cancel(self) -> None:
        """Lanza :class:`JobCanceled` si el usuario pidió cancelar."""
        if self._cancel_event.is_set():
            raise JobCanceled()

    def report(self, progress: int, message: str | None = None, level: str = "info") -> None:
        """Persiste y difunde un avance real de la tarea.

        Nota: la escritura SQLite es síncrona pero local y breve (~ms);
        los procesos largos (ffprobe/ffmpeg) son asíncronos.
        """
        self.check_cancel()
        clamped = max(0, min(100, int(progress)))
        snapshot = self._persist_progress(clamped, message, level)
        if snapshot is not None:
            if self._loop is None:
                self.manager.broadcast(snapshot)
            else:
                # Hilo de trabajo distinto del bucle: difusión thread-safe.
                try:
                    self._loop.call_soon_threadsafe(self.manager.broadcast, snapshot)
                except RuntimeError:
                    pass  # bucle cerrándose

    def _persist_progress(self, progress: int, message: str | None, level: str) -> dict | None:
        with self.session_factory() as session:
            task = session.get(Task, self.task_id)
            if task is None:
                return None
            if task.status in ("canceled", "failed"):
                raise JobCanceled()
            task.progress = max(task.progress or 0, progress)
            if message is not None:
                task.message = message
            session.add(
                TaskEvent(task_id=self.task_id, progress=progress, message=message, level=level)
            )
            session.commit()
            return task_to_dict(task)


JobFunc = Callable[[JobContext], Awaitable[None]]


class TaskManager:
    """Cola de trabajos locales con progreso persistido y difusión SSE."""

    def __init__(self, session_factory: Any, settings: "Settings") -> None:
        self._session_factory = session_factory
        self._settings = settings
        self._job_types: dict[str, JobFunc] = {}
        self._queue: asyncio.Queue[str] = asyncio.Queue()
        self._cancel_flags: dict[str, asyncio.Event] = {}
        self._subscribers: list[asyncio.Queue] = []
        self._worker: asyncio.Task | None = None

    # ------------------------------------------------------------------ setup
    def register_job_type(self, job_type: str, func: JobFunc) -> None:
        """Registra el manejador de un tipo de tarea (p. ej. import_episode)."""
        self._job_types[job_type] = func

    async def start(self) -> None:
        if self._worker is None:
            self._worker = asyncio.create_task(
                self._worker_loop(), name="aniverse-task-worker"
            )

    async def stop(self) -> None:
        if self._worker is not None:
            self._worker.cancel()
            try:
                await self._worker
            except asyncio.CancelledError:
                pass
            self._worker = None

    # ------------------------------------------------------------------- API
    async def submit(
        self,
        job_type: str,
        payload: dict[str, Any],
        episode_id: str | None = None,
    ) -> dict:
        """Crea la tarea (estado queued), la encola y devuelve su snapshot."""
        if job_type not in self._job_types:
            raise AppError(500, "unknown_job_type", f"Tipo de tarea no registrado: {job_type}")
        with self._session_factory() as session:
            task = Task(type=job_type, payload=payload, episode_id=episode_id, status="queued")
            session.add(task)
            session.commit()
            snapshot = task_to_dict(task)
        self._cancel_flags[task.id] = asyncio.Event()
        await self._queue.put(task.id)
        self.broadcast(snapshot)
        return snapshot

    async def request_cancel(self, task_id: str) -> dict:
        """Cancelación cooperativa de una tarea queued o running."""
        with self._session_factory() as session:
            task = session.get(Task, task_id)
            if task is None:
                raise AppError(404, "task_not_found", "La tarea no existe.")
            if task.status == "queued":
                task.status = "canceled"
                task.error = "Cancelada por el usuario."
                task.finished_at = utcnow()
                if task.type == "import_episode" and task.episode_id:
                    # El trabajo no llegará a ejecutarse: cerrar aquí su episodio.
                    episode = session.get(Episode, task.episode_id)
                    if episode is not None:
                        episode.status = "error"
                        episode.error_message = "Importación cancelada por el usuario."
                session.commit()
                snapshot = task_to_dict(task)
                self._set_cancel_flag(task_id)
                self.broadcast(snapshot)
                return snapshot
            if task.status == "running":
                # El trabajo la marcará como canceled en su próximo reporte.
                self._set_cancel_flag(task_id)
                return task_to_dict(task)
            return task_to_dict(task)

    # ------------------------------------------------------------ pub/sub SSE
    def subscribe(self) -> asyncio.Queue:
        """Registra un suscriptor (cola) para eventos de tareas."""
        subscriber: asyncio.Queue = asyncio.Queue(maxsize=512)
        self._subscribers.append(subscriber)
        return subscriber

    def unsubscribe(self, subscriber: asyncio.Queue) -> None:
        if subscriber in self._subscribers:
            self._subscribers.remove(subscriber)

    def broadcast(self, snapshot: dict) -> None:
        """Difunde un snapshot de tarea; si un cliente va lento se pierde el
        evento (el cliente puede reconsultar GET /api/tasks/{id})."""
        for subscriber in list(self._subscribers):
            try:
                subscriber.put_nowait(("task", snapshot))
            except asyncio.QueueFull:
                continue

    def _set_cancel_flag(self, task_id: str) -> None:
        event = self._cancel_flags.get(task_id)
        if event is not None:
            event.set()

    # ----------------------------------------------------------------- worker
    async def _worker_loop(self) -> None:
        while True:
            task_id = await self._queue.get()
            try:
                await self._run_one(task_id)
            except Exception:  # noqa: BLE001 — el worker nunca debe morir
                logger.exception("Error inesperado en el worker de tareas")
            finally:
                self._cancel_flags.pop(task_id, None)

    async def _run_one(self, task_id: str) -> None:
        with self._session_factory() as session:
            task = session.get(Task, task_id)
            if task is None:
                return
            if task.status == "canceled":
                return  # cancelada mientras esperaba en la cola
            func = self._job_types.get(task.type)
            if func is None:
                task.status = "failed"
                task.error = f"Sin manejador para el tipo de tarea '{task.type}'."
                task.finished_at = utcnow()
                session.commit()
                self.broadcast(task_to_dict(task))
                return
            task.status = "running"
            task.started_at = utcnow()
            task.message = "Iniciando…"
            session.commit()
            payload = dict(task.payload or {})
            running_snapshot = task_to_dict(task)

        self.broadcast(running_snapshot)
        cancel_event = self._cancel_flags.get(task_id) or asyncio.Event()
        self._cancel_flags[task_id] = cancel_event
        context = JobContext(
            manager=self,
            task_id=task_id,
            payload=payload,
            session_factory=self._session_factory,
            cancel_event=cancel_event,
            settings=self._settings,
            loop=asyncio.get_running_loop(),
        )
        try:
            await func(context)
        except JobCanceled:
            self._finish(task_id, "canceled", error="Cancelada por el usuario.")
        except AppError as exc:
            logger.warning("Tarea %s falló: [%s] %s", task_id, exc.code, exc.message)
            self._finish(task_id, "failed", error=exc.message)
        except Exception as exc:  # noqa: BLE001
            logger.exception("Tarea %s falló con excepción inesperada", task_id)
            self._finish(task_id, "failed", error=f"Error inesperado: {exc}"[:2000])
        else:
            self._finish(task_id, "completed")

    def _finish(self, task_id: str, status: str, error: str | None = None) -> None:
        with self._session_factory() as session:
            task = session.get(Task, task_id)
            if task is None:
                return
            task.status = status
            task.finished_at = utcnow()
            if status == "completed":
                task.progress = 100
            if error is not None:
                task.error = error
            session.commit()
            snapshot = task_to_dict(task)
        self.broadcast(snapshot)


def fail_orphaned_tasks(session_factory: Any) -> int:
    """Marca como fallidas las tareas activas de un proceso anterior.

    Se llama al arrancar: una cola en proceso no sobrevive al reinicio, y
    dejar tareas 'running' eternas sería un progreso falso.
    """
    from sqlalchemy import update

    with session_factory() as session:
        result = session.execute(
            update(Task)
            .where(Task.status.in_(ACTIVE_TASK_STATUSES))
            .values(
                status="failed",
                error="Interrumpida por reinicio de la aplicación.",
                finished_at=utcnow(),
            )
        )
        session.commit()
        return int(result.rowcount or 0)
