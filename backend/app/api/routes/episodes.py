"""Biblioteca de episodios: importación por referencia y consulta.

La importación es una tarea en segundo plano (202 + tarea), con progreso
real visible por SSE. El archivo original nunca se copia ni se modifica.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_task_manager
from app.config import Settings
from app.core.errors import AppError
from app.core.security import sanitize_file_stem, sanitize_title, validate_video_source
from app.db.models import Episode, Project
from app.schemas import (
    EpisodeImportRequest,
    EpisodePage,
    EpisodeRead,
    EpisodeUpdate,
    ImportAccepted,
)
from app.services import ffmpeg_service, library_service
from app.services.import_service import JOB_TYPE
from app.services.task_manager import TaskManager

router = APIRouter(prefix="/episodes", tags=["episodes"])

VALID_EPISODE_STATUSES = ("pending", "probing", "ready", "error")


def _get_episode_or_404(db: Session, episode_id: str) -> Episode:
    episode = db.get(Episode, episode_id)
    if episode is None:
        raise AppError(404, "episode_not_found", "El episodio solicitado no existe.")
    return episode


@router.get("", response_model=EpisodePage)
def list_episodes(
    request: Request,
    db: Session = Depends(get_db),
    project_id: str | None = None,
    status: str | None = None,
    q: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> EpisodePage:
    """Biblioteca paginada, filtrable por proyecto, estado y búsqueda."""
    settings: Settings = request.app.state.settings
    limit = max(1, min(limit, settings.max_page_size))
    offset = max(0, offset)

    conditions = []
    if project_id:
        conditions.append(Episode.project_id == project_id)
    if status:
        if status not in VALID_EPISODE_STATUSES:
            raise AppError(400, "invalid_status", f"Estado inválido: {status}")
        conditions.append(Episode.status == status)
    if q and q.strip():
        pattern = f"%{q.strip()}%"
        conditions.append((Episode.title.like(pattern)) | (Episode.file_name.like(pattern)))

    total = int(
        db.scalar(select(func.count()).select_from(Episode).where(*conditions)) or 0
    )
    rows = db.scalars(
        select(Episode)
        .where(*conditions)
        .order_by(Episode.created_at.desc(), Episode.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return EpisodePage(items=[EpisodeRead.from_model(e) for e in rows], total=total)


@router.post("/import", response_model=ImportAccepted, status_code=202)
async def import_episode(
    payload: EpisodeImportRequest,
    request: Request,
    db: Session = Depends(get_db),
    manager: TaskManager = Depends(get_task_manager),
) -> ImportAccepted:
    """Registra el vídeo por referencia y encola su análisis (202)."""
    path = validate_video_source(payload.path)
    resolved = str(path)

    duplicate = db.scalar(select(Episode).where(Episode.original_path == resolved))
    if duplicate is not None and duplicate.status != "error":
        raise AppError(
            409,
            "duplicate_episode",
            "Este archivo ya está en la biblioteca.",
            details={"episode_id": duplicate.id},
        )

    project_id = payload.project_id
    if project_id is not None and db.get(Project, project_id) is None:
        raise AppError(404, "project_not_found", "El proyecto indicado no existe.")

    if duplicate is not None:  # reintento de una importación fallida
        episode = duplicate
        episode.status, episode.error_message = "pending", None
        if payload.title:
            episode.title = sanitize_title(payload.title, episode.title)
        if project_id is not None:
            episode.project_id = project_id
    else:
        episode = Episode(
            project_id=project_id,
            title=sanitize_title(payload.title, sanitize_file_stem(path)),
            original_path=resolved,
            file_name=path.name,
            extension=path.suffix.lower(),
            status="pending",
        )
        db.add(episode)
    db.commit()

    task = await manager.submit(
        JOB_TYPE,
        {"episode_id": episode.id, "path": resolved},
        episode_id=episode.id,
    )
    return ImportAccepted(episode=EpisodeRead.from_model(episode), task=task)


@router.get("/{episode_id}", response_model=EpisodeRead)
def get_episode(episode_id: str, db: Session = Depends(get_db)) -> EpisodeRead:
    return EpisodeRead.from_model(_get_episode_or_404(db, episode_id))


@router.patch("/{episode_id}", response_model=EpisodeRead)
def update_episode(
    episode_id: str,
    payload: EpisodeUpdate,
    db: Session = Depends(get_db),
) -> EpisodeRead:
    """Renombra el título o cambia la vinculación con un proyecto."""
    episode = _get_episode_or_404(db, episode_id)
    if payload.title is not None:
        episode.title = sanitize_title(payload.title, episode.title)
    if payload.remove_project:
        episode.project_id = None
    elif payload.project_id is not None:
        if db.get(Project, payload.project_id) is None:
            raise AppError(404, "project_not_found", "El proyecto indicado no existe.")
        episode.project_id = payload.project_id
    db.commit()
    return EpisodeRead.from_model(episode)


@router.delete("/{episode_id}", status_code=204)
def delete_episode(episode_id: str, request: Request, db: Session = Depends(get_db)) -> Response:
    """Quita el episodio y su análisis. El vídeo original y los Shorts
    exportados, favoritos o editados se conservan."""
    episode = _get_episode_or_404(db, episode_id)
    library_service.delete_episode(db, request.app.state.settings, episode)
    return Response(status_code=204)


@router.get("/{episode_id}/frame")
async def get_source_frame(
    episode_id: str, request: Request, at: float = 0.0, db: Session = Depends(get_db)
) -> FileResponse:
    """Fotograma pequeño del vídeo original (línea de tiempo del editor)."""
    episode = _get_episode_or_404(db, episode_id)
    source = Path(episode.original_path)
    if not source.is_file():
        raise AppError(409, "source_missing", "El archivo del episodio no está disponible.")
    limit = max(0.0, (episode.duration_seconds or 0.0) - 0.1)
    moment = round(min(max(0.0, at), limit), 1)
    settings: Settings = request.app.state.settings
    output = settings.data_dir / "frame-cache" / episode_id / f"{int(round(moment * 10)):07d}.jpg"
    if not output.is_file():
        await ffmpeg_service.make_thumbnail(settings, source, output, seek_seconds=moment)
    return FileResponse(output, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


@router.get("/{episode_id}/thumbnail")
def get_thumbnail(episode_id: str, db: Session = Depends(get_db)) -> FileResponse:
    episode = _get_episode_or_404(db, episode_id)
    if not episode.thumbnail_path or not Path(episode.thumbnail_path).is_file():
        raise AppError(404, "thumbnail_not_found", "El episodio no tiene miniatura.")
    return FileResponse(
        episode.thumbnail_path,
        media_type="image/jpeg",
        headers={"Cache-Control": "private, max-age=86400"},
    )
