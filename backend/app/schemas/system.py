"""Esquemas de estado del sistema (panel de diagnóstico)."""

from __future__ import annotations

from pydantic import BaseModel


class FFmpegStatus(BaseModel):
    found: bool
    version: str | None = None
    ffprobe_version: str | None = None
    ffmpeg_path: str | None = None
    ffprobe_path: str | None = None


class AppStatus(BaseModel):
    name: str
    version: str
    data_dir: str
    db_path: str


class StorageStatus(BaseModel):
    data_dir: str
    db_path: str
    project_count: int
    episode_count: int
    episode_ready_count: int


class SystemStatus(BaseModel):
    app: AppStatus
    ffmpeg: FFmpegStatus
    storage: StorageStatus
