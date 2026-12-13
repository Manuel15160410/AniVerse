"""Esquemas Pydantic del motor de análisis (Fase 3)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class AnalyzeRequest(BaseModel):
    """Opciones del análisis (todo opcional; usa la configuración por defecto)."""

    model_config = ConfigDict(extra="forbid")

    language: str | None = Field(default=None, description="'auto', 'es', 'ja'… (transcripción, sin traducción)")
    weights: dict[str, float] | None = None
    thresholds: dict[str, float] | None = None
    whisper_model: str | None = None
    whisper_compute: str | None = None


class AnalysisSessionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    episode_id: str
    status: str
    stage: str | None = None
    progress: int
    message: str | None = None
    error: str | None = None
    config_json: dict | None = None
    model_versions_json: dict | None = None
    timings_json: dict | None = None
    vram_peak_mb: int | None = None
    ram_peak_mb: int | None = None
    scene_count: int | None = None
    analysis_seconds: float | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None


class AnalysisSessionPage(BaseModel):
    items: list[AnalysisSessionRead]
    total: int


class SceneRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    session_id: str
    position: int
    start_seconds: float
    end_seconds: float
    duration_seconds: float
    representative_ts: float | None = None
    representative_frame_url: str | None = None
    detector: str | None = None
    motion_mean: float | None = None
    motion_peak: float | None = None
    audio_rms_mean: float | None = None
    audio_rms_peak: float | None = None
    voice_ratio: float | None = None
    speech_chars: int | None = None
    tags: dict | None = None
    categories: dict | None = None
    transcript: dict | None = None
    combined_score: float
    score_breakdown: dict | None = None
    user_marked: bool
    user_note: str | None = None
    created_at: datetime

    @classmethod
    def from_model(cls, scene: Any) -> "SceneRead":
        """Mapea manualmente los campos JSON del ORM a nombres de la API."""
        data = cls.model_validate(scene)
        data.tags = scene.tags_json
        data.categories = scene.categories_json
        data.transcript = scene.transcript_json
        data.score_breakdown = scene.score_breakdown_json
        if scene.representative_frame_path:
            data.representative_frame_url = f"/api/scenes/{scene.id}/frame"
        return data


class ScenePage(BaseModel):
    items: list[SceneRead]
    total: int


class SceneMarkRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    marked: bool
    note: str | None = Field(default=None, max_length=2000)


class AnalysisConfigRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    is_default: bool
    weights_json: dict
    thresholds_json: dict
    options_json: dict | None = None
    updated_at: datetime


class AnalysisConfigUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    weights: dict[str, float] | None = None
    thresholds: dict[str, float] | None = None
    options: dict[str, Any] | None = None


class TranscriptSegmentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    start_seconds: float
    end_seconds: float
    text: str
    language: str | None = None
    language_probability: float | None = None
    avg_logprob: float | None = None
    no_speech_prob: float | None = None
    is_low_confidence: bool


class TranscriptPage(BaseModel):
    language: str | None
    language_probability: float | None
    items: list[TranscriptSegmentRead]
    total: int


class ModelInfo(BaseModel):
    name: str
    purpose: str
    license: str
    license_notes: str
    source_url: str
    runtime: str
    memory_requirement_mb: int
    expected_size_bytes: int
    size_on_disk_bytes: int
    installed: bool
    status: str
    version: str | None = None
    sha256: str | None = None
    local_path: str | None = None
    error: str | None = None


class TaskAccepted(BaseModel):
    """Respuesta 202 genérica: tarea encolada."""

    task: dict
