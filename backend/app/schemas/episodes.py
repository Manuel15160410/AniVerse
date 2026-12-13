"""Esquemas de episodios."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.db.models import Episode
from app.schemas.tasks import TaskRead


class EpisodeImportRequest(BaseModel):
    """Solicitud de importación POR REFERENCIA (no se sube el archivo)."""

    model_config = ConfigDict(extra="forbid")

    path: str = Field(min_length=1, max_length=500, description="Ruta absoluta local del vídeo")
    project_id: str | None = None
    title: str | None = Field(default=None, max_length=300)


class EpisodeUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=300)
    project_id: str | None = None
    remove_project: bool = False  # true = desvincular del proyecto actual


class EpisodeRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str | None = None
    title: str
    original_path: str
    file_name: str
    extension: str
    size_bytes: int | None = None
    duration_seconds: float | None = None
    width: int | None = None
    height: int | None = None
    fps: float | None = None
    video_codec: str | None = None
    audio_codec: str | None = None
    has_audio: bool = False
    bitrate: int | None = None
    status: str
    error_message: str | None = None
    has_thumbnail: bool = False
    thumbnail_url: str | None = None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_model(cls, episode: Episode) -> "EpisodeRead":
        """Convierte el ORM a esquema calculando los campos de miniatura."""
        data = EpisodeRead.model_validate(episode)
        if episode.thumbnail_path:
            data.has_thumbnail = True
            data.thumbnail_url = f"/api/episodes/{episode.id}/thumbnail"
        return data


class EpisodePage(BaseModel):
    items: list[EpisodeRead]
    total: int


class ImportAccepted(BaseModel):
    """Respuesta 202 de la importación: episodio creado + tarea encolada."""

    episode: EpisodeRead
    task: TaskRead
