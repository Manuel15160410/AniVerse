"""Borrado coherente y recuperación tras reinicio de la biblioteca.

SQLite no tiene claves foráneas entre estas tablas (salvo proyecto→episodio),
así que las dependencias se eliminan aquí de forma explícita.
"""

from __future__ import annotations

import logging
import shutil
from pathlib import Path
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.config import Settings
from app.core.errors import AppError
from app.db.models import (
    AnalysisSession,
    AudioSegment,
    Episode,
    FrameSample,
    MotionSample,
    Scene,
    SceneTag,
    ShortCandidate,
    ShortClipConfig,
    ShortCutPoint,
    ShortExport,
    ShortReframe,
    ShortRender,
    ShortSceneLink,
    ShortSubtitle,
    Task,
    TranscriptSegment,
    utcnow,
)

logger = logging.getLogger(__name__)

_SHORT_CHILDREN = (
    ShortSceneLink, ShortCutPoint, ShortClipConfig, ShortSubtitle, ShortReframe, ShortRender, ShortExport,
)
_SESSION_CHILDREN = (SceneTag, FrameSample, MotionSample, AudioSegment, TranscriptSegment, Scene)


def ensure_not_busy(db: Session, *, episode_id: str | None = None, candidate_id: str | None = None) -> None:
    """Impide borrar algo que una tarea en curso está usando."""
    for task in db.scalars(select(Task).where(Task.status.in_(("queued", "running")))):
        if (episode_id and task.episode_id == episode_id) or (
            candidate_id and (task.payload or {}).get("candidate_id") == candidate_id
        ):
            raise AppError(
                409, "resource_busy", "Hay una tarea en curso con este elemento: espera o cancélala en Tareas."
            )


def protected_short_ids(db: Session, episode_id: str) -> set[str]:
    """Shorts con trabajo del usuario: favoritos, exportados o editados."""
    ids = db.scalars(select(ShortCandidate.id).where(ShortCandidate.episode_id == episode_id)).all()
    protected = set(
        db.scalars(
            select(ShortCandidate.id).where(
                ShortCandidate.episode_id == episode_id, ShortCandidate.favorite.is_(True)
            )
        )
    )
    protected |= set(db.scalars(select(ShortExport.candidate_id).where(ShortExport.candidate_id.in_(ids))))
    for config in db.scalars(select(ShortClipConfig).where(ShortClipConfig.candidate_id.in_(ids))):
        if (config.options_json or {}).get("user_edited"):
            protected.add(config.candidate_id)
    return protected


def delete_shorts(db: Session, settings: Settings, candidate_ids: list[str]) -> list[Path]:
    """Borra las filas y devuelve las carpetas a eliminar TRAS confirmar."""
    if candidate_ids:
        for model in _SHORT_CHILDREN:
            db.execute(delete(model).where(model.candidate_id.in_(candidate_ids)))
        db.execute(delete(ShortCandidate).where(ShortCandidate.id.in_(candidate_ids)))
    return [settings.shorts_dir / candidate_id for candidate_id in candidate_ids]


def delete_episode(db: Session, settings: Settings, episode: Episode) -> None:
    """Elimina el episodio y su análisis; conserva los Shorts con trabajo del usuario."""
    ensure_not_busy(db, episode_id=episode.id)
    all_ids = db.scalars(select(ShortCandidate.id).where(ShortCandidate.episode_id == episode.id)).all()
    protected = protected_short_ids(db, episode.id)
    directories = delete_shorts(db, settings, [item for item in all_ids if item not in protected])
    directories.append(settings.data_dir / "frame-cache" / episode.id)

    files = [
        Path(path)
        for path in db.scalars(
            select(Scene.representative_frame_path).where(Scene.episode_id == episode.id)
        )
        if path
    ]
    files.append(settings.data_dir / "fingerprints" / f"{episode.id}.npy")
    if episode.thumbnail_path:
        files.append(Path(episode.thumbnail_path))
    sessions = select(AnalysisSession.id).where(AnalysisSession.episode_id == episode.id)
    for model in _SESSION_CHILDREN:
        db.execute(
            delete(model).where(model.session_id.in_(sessions)).execution_options(synchronize_session=False)
        )
    db.execute(delete(AnalysisSession).where(AnalysisSession.episode_id == episode.id))
    db.delete(episode)
    db.commit()

    for directory in directories:
        shutil.rmtree(directory, ignore_errors=True)
    for path in files:
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            logger.warning("No se pudo borrar %s: %s", path, exc)


def recover_interrupted_work(session_factory: Any) -> None:
    """Al arrancar no queda nada en curso: cierra los estados intermedios."""
    message = "Interrumpido por reinicio de la aplicación."
    now = utcnow()
    with session_factory() as db:
        db.execute(
            update(Episode)
            .where(Episode.status.in_(("pending", "probing")))
            .values(status="error", error_message=f"{message} Vuelve a importar el archivo.")
        )
        db.execute(
            update(AnalysisSession)
            .where(AnalysisSession.status.in_(("queued", "running")))
            .values(status="failed", error=message, finished_at=now)
        )
        db.execute(
            update(ShortRender)
            .where(ShortRender.status.in_(("queued", "running")))
            .values(status="failed", error=message, finished_at=now)
        )
        db.execute(
            update(ShortCandidate).where(ShortCandidate.status == "preview_pending").values(status="candidate")
        )
        db.commit()
