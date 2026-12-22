"""Modo automático: de un episodio importado a Shorts exportados en una tarea.

Encadena lo que ya existe (análisis → selección → exportación) dentro de un
único trabajo cancelable. Reutiliza el último análisis completado y continúa
si falla la exportación de alguno de los clips.
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select

from app.core.errors import AppError
from app.db.models import AnalysisSession, Episode
from app.services.task_manager import JobContext

logger = logging.getLogger(__name__)

AUTO_JOB_TYPE = "auto_shorts"


class StageContext:
    """Vista del contexto que reparte 0-100 % de una etapa en [low, high]."""

    def __init__(self, parent: JobContext, payload: dict[str, Any], low: int, high: int, label: str) -> None:
        self._parent = parent
        self.payload = payload
        self._low, self._high, self._label = low, high, label

    def __getattr__(self, name: str) -> Any:
        return getattr(self._parent, name)

    def report(self, progress: int, message: str | None = None, level: str = "info") -> None:
        ratio = max(0, min(100, int(progress))) / 100
        self._parent.report(
            int(self._low + (self._high - self._low) * ratio),
            f"{self._label} · {message}" if message else None,
            level,
        )


async def run_auto_shorts(ctx: JobContext) -> None:
    import asyncio

    await asyncio.to_thread(_run_auto_shorts_sync, ctx)


def _run_auto_shorts_sync(ctx: JobContext) -> None:
    from app.analysis.pipeline import is_current_analysis, run_analysis_pipeline
    from app.shorts.service import _run_build_shorts_sync, _run_render_sync

    episode_id = str(ctx.payload.get("episode_id") or "")
    options = dict(ctx.payload.get("options") or {})
    language = options.pop("language", None)
    with ctx.session_factory() as db:
        episode = db.get(Episode, episode_id)
        if episode is None:
            raise AppError(404, "episode_not_found", "El episodio no existe.")
        if episode.status != "ready":
            raise AppError(
                409,
                "episode_not_ready",
                episode.error_message or "El episodio no terminó de importarse.",
            )
        latest = db.scalar(
            select(AnalysisSession)
            .where(AnalysisSession.episode_id == episode_id, AnalysisSession.status == "completed")
            .order_by(AnalysisSession.created_at.desc())
            .limit(1)
        )
        analyzed = latest is not None and is_current_analysis(latest)

    if not analyzed:
        analysis_options = {"language": language} if language else {}
        run_analysis_pipeline(
            StageContext(ctx, {"episode_id": episode_id, "options": analysis_options}, 1, 55, "1/3 Análisis")
        )
    candidate_ids = _run_build_shorts_sync(
        StageContext(ctx, {"episode_id": episode_id, "options": options}, 55, 65, "2/3 Selección")
    )

    exported = 0
    last_error: AppError | None = None
    for order, candidate_id in enumerate(candidate_ids):
        low = 65 + int(34 * order / len(candidate_ids))
        high = 65 + int(34 * (order + 1) / len(candidate_ids))
        stage = StageContext(
            ctx, {"candidate_id": candidate_id}, low, high, f"3/3 Short {order + 1} de {len(candidate_ids)}"
        )
        try:
            _run_render_sync(stage, "export")
            exported += 1
        except AppError as exc:
            last_error = exc
            logger.warning("Modo automático: falló el Short %s: %s", candidate_id, exc.message)
            stage.report(100, f"falló: {exc.message}", level="error")
    if candidate_ids and exported == 0 and last_error is not None:
        raise last_error
    if not candidate_ids:
        ctx.report(100, "No hay momentos nuevos: los mejores ya están guardados en Mis Shorts.")
    else:
        ctx.report(100, f"{exported} de {len(candidate_ids)} Shorts exportados en Mis Shorts.")
