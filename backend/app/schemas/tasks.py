"""Esquemas de tareas en segundo plano."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict


class TaskRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    type: str
    status: str
    progress: int
    message: str | None = None
    error: str | None = None
    episode_id: str | None = None
    payload: dict | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None


class TaskPage(BaseModel):
    items: list[TaskRead]
    total: int
