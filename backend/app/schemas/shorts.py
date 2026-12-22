"""Esquemas Pydantic del Constructor de Shorts (Fase 4)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

# "ready_to_export" significa «ya exportado» (nombre histórico en la base).
SHORT_STATUSES = ("candidate", "preview_pending", "preview_ready", "ready_to_export", "error")


class ShortsConfigRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    is_default: bool
    settings_json: dict
    updated_at: datetime


class ShortsConfigUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    settings: dict[str, Any]


class ShortBuildRequest(BaseModel):
    """Opciones de construcción (todo opcional sobre la config por defecto)."""

    model_config = ConfigDict(extra="forbid")

    session_id: str | None = None
    duration_preset: Literal["corto", "medio", "estandar", "largo", "extendido", "personalizado"] | None = None
    target_seconds: float | None = Field(default=None, ge=10, le=180)
    min_seconds: float | None = Field(default=None, ge=5, le=120)
    max_seconds: float | None = Field(default=None, ge=10, le=240)
    top_n: int | None = Field(default=None, ge=1, le=20)
    use_llm: bool | None = None
    skip_themes: bool | None = None  # opening y ending (por defecto, sí)
    weights: dict[str, float] | None = None


class AutoShortsRequest(BaseModel):
    """Modo automático: analizar, elegir los mejores momentos y exportarlos."""

    model_config = ConfigDict(extra="forbid")

    duration_preset: Literal["corto", "medio", "estandar", "largo", "extendido"] | None = None
    top_n: int = Field(default=3, ge=1, le=12)
    min_seconds: float | None = Field(default=None, ge=5, le=120)
    max_seconds: float | None = Field(default=None, ge=10, le=180)
    use_llm: bool | None = None
    skip_themes: bool | None = None  # opening y ending (por defecto, sí)
    language: str | None = Field(default=None, max_length=10)


class ShortBuildAccepted(BaseModel):
    task: dict


class ShortCandidateRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    episode_id: str
    session_id: str
    title: str
    start_seconds: float
    end_seconds: float
    duration_seconds: float
    score: float
    score_breakdown: dict | None = None
    heuristic_score: float | None = None
    llm_review: dict | None = None
    status: str
    error_message: str | None = None
    favorite: bool
    duration_preset: str | None = None
    category_summary: dict | None = None
    thumbnail_url: str | None = None
    scene_count: int = 0
    has_preview_video: bool = False
    has_export_video: bool = False
    #: Cambian con cada render (evitan que el reproductor use un vídeo viejo).
    preview_version: int = 0
    export_version: int = 0
    #: Hay ediciones posteriores al último render.
    preview_outdated: bool = False
    export_outdated: bool = False
    subtitles_available: bool = False
    subtitle_language: str | None = None
    subtitle_note: str | None = None
    reframe_mode: str | None = None
    created_at: datetime

    @classmethod
    def from_model(cls, candidate: Any, *, scene_count: int = 0, has_preview: bool = False, has_export: bool = False, subtitle: Any = None, reframe: Any = None, subtitle_note: str | None = None) -> "ShortCandidateRead":
        data = cls.model_validate(candidate)
        data.score_breakdown = candidate.score_breakdown_json
        data.llm_review = candidate.llm_review_json
        data.category_summary = candidate.category_summary_json
        data.thumbnail_url = f"/api/shorts/{candidate.id}/thumbnail" if candidate.thumbnail_path else None
        data.scene_count = scene_count
        data.has_preview_video = has_preview
        data.has_export_video = has_export
        if subtitle is not None:
            data.subtitles_available = bool(subtitle.available)
            data.subtitle_language = subtitle.language
            data.subtitle_note = subtitle_note
        if reframe is not None:
            data.reframe_mode = reframe.mode
        return data


class ShortCandidatePage(BaseModel):
    items: list[ShortCandidateRead]
    total: int


class ShortSceneLinkRead(BaseModel):
    scene_id: str
    position: int
    contribution: float
    start_seconds: float | None = None
    end_seconds: float | None = None
    thumbnail_url: str | None = None


class ShortCutPointRead(BaseModel):
    kind: str
    seconds: float
    original_seconds: float
    confidence: float
    reason: str | None = None


class ShortRenderRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    kind: str
    status: str
    progress: int
    error: str | None = None
    file_path: str | None = None
    size_bytes: int | None = None
    duration_seconds: float | None = None
    width: int | None = None
    height: int | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None


class ShortExportRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    output_path: str
    format: str
    width: int | None = None
    height: int | None = None
    size_bytes: int | None = None
    status: str
    created_at: datetime


class ShortSubtitleRead(BaseModel):
    available: bool
    enabled: bool
    burned_in: bool
    language: str | None
    language_probability: float | None
    is_original_language: bool
    translated: bool
    low_confidence_count: int
    note: str | None = None
    style: dict | None = None
    cues: list[dict] = []


class ShortReframeRead(BaseModel):
    mode: str
    x_offset: float
    y_offset: float
    smart_center: float | None
    blur_background: bool
    src_width: int | None
    src_height: int | None
    plan: dict | None = None


class PublishKitRead(BaseModel):
    title: str
    description: str
    hashtags: list[str]


class ShortDetailRead(BaseModel):
    candidate: ShortCandidateRead
    config: dict | None = None
    subtitles: ShortSubtitleRead | None = None
    reframe: ShortReframeRead | None = None
    scenes: list[ShortSceneLinkRead] = []
    cut_points: list[ShortCutPointRead] = []
    renders: list[ShortRenderRead] = []
    exports: list[ShortExportRead] = []
    edit: dict = {}
    episode_duration: float | None = None
    source_available: bool = False
    publish: PublishKitRead | None = None


class CueInput(BaseModel):
    """Subtítulo editado (segundos relativos al inicio del clip)."""

    model_config = ConfigDict(extra="forbid")

    start: float = Field(ge=0, allow_inf_nan=False)
    end: float = Field(ge=0, allow_inf_nan=False)
    text: str = Field(max_length=300)


class ShortUpdateRequest(BaseModel):
    """Edición de parámetros del candidato (título, favorito, config, estilos)."""

    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=200)
    favorite: bool | None = None
    notes: str | None = Field(default=None, max_length=2000)
    fps: float | None = Field(default=None, ge=12, le=60)
    start_seconds: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    end_seconds: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    cues: list[CueInput] | None = Field(default=None, max_length=400)
    hook_text: str | None = Field(default=None, max_length=120)
    hook_seconds: float | None = Field(default=None, ge=1, le=10)
    hook_always: bool | None = None  # visible durante todo el clip
    speed: float | None = Field(default=None, ge=0.5, le=2)
    volume: float | None = Field(default=None, ge=0, le=2)
    normalize_audio: bool | None = None
    fade_seconds: float | None = Field(default=None, ge=0, le=2)
    color: Literal["none", "vivid", "cinematic"] | None = None
    remaster: bool | None = None
    music_path: str | None = Field(default=None, max_length=500)  # "" la quita
    music_volume: float | None = Field(default=None, ge=0, le=1)
    subtitle_enabled: bool | None = None
    subtitle_burned_in: bool | None = None
    subtitle_style: dict[str, Any] | None = None
    reframe_mode: Literal["center", "smart", "blur", "manual", "framed"] | None = None
    x_offset: float | None = Field(default=None, ge=-100, le=100)
    y_offset: float | None = Field(default=None, ge=-100, le=100)
    target_seconds: float | None = Field(default=None, ge=10, le=180)
    min_seconds: float | None = Field(default=None, ge=5, le=120)
    max_seconds: float | None = Field(default=None, ge=10, le=240)


class ShortActionAccepted(BaseModel):
    task: dict


class LlmStatusRead(BaseModel):
    server_ok: bool
    base_url: str
    model: str
    model_installed: bool
    models: list[str]
    loaded_models: list[str]
    vram_free_mb: int | None
    vram_total_mb: int | None
    vram_required_mb: int
    vram_sufficient: bool
    error: str | None = None
