"""Trabajo de importación de episodios (ejecutado por el TaskManager).

Flujo con progreso real:
  5%   validar ruta y extensión
  20%  ffprobe: duración, resolución, fps, códecs (solo cabeceras)
  55%  guardar metadatos en SQLite
  70%  miniatura JPEG local (ffmpeg, 1 fotograma)
  95%  finalizar
  100% importación completada

El archivo original NUNCA se copia ni se modifica: la biblioteca guarda la
referencia absoluta. Si algo falla, el episodio queda en estado ``error``
con el mensaje exacto para el usuario.
"""

from __future__ import annotations

import logging
from typing import Any

from app.core.errors import AppError
from app.core.security import validate_video_source
from app.db.models import Episode
from app.services import ffmpeg_service
from app.services.task_manager import JobCanceled, JobContext

logger = logging.getLogger(__name__)

#: Identificador del tipo de tarea registrado en el TaskManager.
JOB_TYPE = "import_episode"


def _update_episode(session_factory: Any, episode_id: str | None, **fields: Any) -> None:
    if not episode_id:
        return
    with session_factory() as session:
        episode = session.get(Episode, episode_id)
        if episode is None:
            return
        for key, value in fields.items():
            setattr(episode, key, value)
        session.commit()


async def run_import_job(ctx: JobContext) -> None:
    """Importa un episodio por referencia con progreso real paso a paso."""
    settings = ctx.settings
    episode_id = str(ctx.payload.get("episode_id") or "")
    raw_path = str(ctx.payload.get("path") or "")

    def mark_error(message: str) -> None:
        _update_episode(
            ctx.session_factory, episode_id, status="error", error_message=message
        )

    try:
        ctx.report(5, "Validando archivo…")
        path = validate_video_source(raw_path)

        ctx.report(20, "Extrayendo metadatos con ffprobe…")
        _update_episode(ctx.session_factory, episode_id, status="probing")
        probe = await ffmpeg_service.probe_file(settings, path)
        metadata = ffmpeg_service.parse_metadata(probe)
        try:
            metadata["size_bytes"] = path.stat().st_size
        except OSError:
            pass

        ctx.report(55, "Guardando metadatos…")
        _update_episode(
            ctx.session_factory,
            episode_id,
            status="probing",
            error_message=None,
            **metadata,
        )

        ctx.report(70, "Generando miniatura…")
        thumbnail_path = settings.thumbnails_dir / f"{episode_id}.jpg"
        try:
            seek = ffmpeg_service.compute_thumbnail_seek(metadata.get("duration_seconds"))
            await ffmpeg_service.make_thumbnail(settings, path, thumbnail_path, seek_seconds=seek)
            _update_episode(ctx.session_factory, episode_id, thumbnail_path=str(thumbnail_path))
        except AppError as exc:
            # La miniatura es un extra: la importación no falla por ella.
            logger.warning("Miniatura no generada para %s: %s", episode_id, exc.message)

        ctx.report(95, "Finalizando…")
        _update_episode(ctx.session_factory, episode_id, status="ready", error_message=None)
        ctx.report(100, "Importación completada")
    except JobCanceled:
        mark_error("Importación cancelada por el usuario.")
        raise
    except AppError as exc:
        mark_error(exc.message)
        raise
    except Exception as exc:  # noqa: BLE001
        logger.exception("Importación falló para el episodio %s", episode_id)
        mark_error(f"Error inesperado: {exc}"[:2000])
        raise
