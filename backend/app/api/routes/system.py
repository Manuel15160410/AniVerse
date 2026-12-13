"""Estado del sistema: versión, almacenamiento y disponibilidad de FFmpeg."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import APP_NAME, APP_VERSION
from app.api.deps import get_db
from app.config import Settings
from app.db.models import Episode, Project
from app.schemas import AppStatus, FFmpegStatus, StorageStatus, SystemStatus
from app.services import ffmpeg_service

router = APIRouter(prefix="/system", tags=["system"])


@router.get("/status", response_model=SystemStatus)
def system_status(request: Request, db: Session = Depends(get_db)) -> SystemStatus:
    """Diagnóstico para el panel principal del frontend."""
    settings: Settings = request.app.state.settings

    ffmpeg_info = ffmpeg_service.locate_binaries(settings)

    project_count = int(db.scalar(select(func.count()).select_from(Project)) or 0)
    episode_count = int(db.scalar(select(func.count()).select_from(Episode)) or 0)
    episode_ready = int(
        db.scalar(
            select(func.count()).select_from(Episode).where(Episode.status == "ready")
        )
        or 0
    )

    return SystemStatus(
        app=AppStatus(
            name=APP_NAME,
            version=APP_VERSION,
            data_dir=str(settings.data_dir),
            db_path=str(settings.db_path),
        ),
        ffmpeg=FFmpegStatus(
            found=ffmpeg_info.found,
            version=ffmpeg_info.version,
            ffprobe_version=ffmpeg_info.ffprobe_version,
            ffmpeg_path=ffmpeg_info.ffmpeg_path,
            ffprobe_path=ffmpeg_info.ffprobe_path,
        ),
        storage=StorageStatus(
            data_dir=str(settings.data_dir),
            db_path=str(settings.db_path),
            project_count=project_count,
            episode_count=episode_count,
            episode_ready_count=episode_ready,
        ),
    )
