"""Modelos ORM de AniVerse (SQLite).

Entidades de la Fase 2:
- Project: agrupa episodios ("gestión de proyectos").
- Episode: un vídeo importado POR REFERENCIA (no se copia el archivo).
- Task: trabajo en segundo plano con progreso real (importación, etc.).
- TaskEvent: historial de eventos de progreso de cada tarea.

Fase 3: análisis multimodal (AnalysisSession, Scene, SceneTag, FrameSample,
AudioSegment, TranscriptSegment, MotionSample, AnalysisConfig, ModelRegistry).

Fase 4: constructor de Shorts (ShortCandidate, ShortSceneLink, ShortCutPoint,
ShortClipConfig, ShortSubtitle, ShortReframe, ShortRender, ShortExport,
ShortsConfig).
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import BigInteger, Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy import JSON
from sqlalchemy.orm import Mapped, mapped_column

from app.db.database import Base


def utcnow() -> datetime:
    """Marca de tiempo UTC naive (SQLite no guarda zona horaria)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def new_uuid() -> str:
    return str(uuid.uuid4())


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )


class Project(TimestampMixin, Base):
    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    name: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)


class Episode(TimestampMixin, Base):
    """Episodio importado por referencia.

    ``original_path`` apunta al archivo real en disco; la app NUNCA lo copia
    ni lo modifica. Los metadatos se extraen con ffprobe (solo cabeceras).
    """

    __tablename__ = "episodes"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    project_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="SET NULL"), nullable=True, index=True
    )

    title: Mapped[str] = mapped_column(String(300), nullable=False)
    original_path: Mapped[str] = mapped_column(String(1000), nullable=False, index=True)
    file_name: Mapped[str] = mapped_column(String(300), nullable=False)
    extension: Mapped[str] = mapped_column(String(10), nullable=False, default="")

    # Metadatos reales extraídos con ffprobe (None hasta completar el análisis).
    size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fps: Mapped[float | None] = mapped_column(Float, nullable=True)
    video_codec: Mapped[str | None] = mapped_column(String(50), nullable=True)
    audio_codec: Mapped[str | None] = mapped_column(String(50), nullable=True)
    has_audio: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    bitrate: Mapped[int | None] = mapped_column(BigInteger, nullable=True)

    # Ciclo de vida: pending -> probing -> ready | error
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending", index=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Miniatura generada localmente con ffmpeg (JPEG dentro de data/thumbnails).
    thumbnail_path: Mapped[str | None] = mapped_column(String(1000), nullable=True)


class Task(TimestampMixin, Base):
    """Trabajo en segundo plano con progreso real."""

    __tablename__ = "tasks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    type: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    # queued -> running -> completed | failed | canceled
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="queued", index=True)
    progress: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Referencia opcional al episodio asociado (sin FK: el episodio puede
    # borrarse mientras la tarea aparece en el historial).
    episode_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)

    payload: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class TaskEvent(Base):
    """Entrada del historial de progreso de una tarea."""

    __tablename__ = "task_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    task_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    progress: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    level: Mapped[str] = mapped_column(String(10), nullable=False, default="info")


# ---------------------------------------------------------------------------
# Fase 3 — Motor de análisis de anime (tablas creadas por la migración 0002)
# ---------------------------------------------------------------------------


class AnalysisSession(TimestampMixin, Base):
    """Una ejecución del motor de análisis sobre un episodio."""

    __tablename__ = "analysis_sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    episode_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)

    # pending -> running -> completed | failed | canceled
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending", index=True)
    stage: Mapped[str | None] = mapped_column(String(50), nullable=True)
    progress: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Configuración usada (idioma, pesos, umbrales) y versión de cada modelo.
    config_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    model_versions_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    # Observabilidad medida (no estimada).
    timings_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    vram_peak_mb: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ram_peak_mb: Mapped[int | None] = mapped_column(Integer, nullable=True)
    scene_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    analysis_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)

    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Scene(TimestampMixin, Base):
    """Escena detectada con su ficha multimodal y puntuación explicable."""

    __tablename__ = "scenes"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    session_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    episode_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    start_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    end_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    duration_seconds: Mapped[float] = mapped_column(Float, nullable=False)

    representative_ts: Mapped[float | None] = mapped_column(Float, nullable=True)
    representative_frame_path: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    detector: Mapped[str | None] = mapped_column(String(30), nullable=True)  # transnetv2|pyscenedetect

    # Señales normalizadas (0-1) guardadas para revisión.
    motion_mean: Mapped[float | None] = mapped_column(Float, nullable=True)
    motion_peak: Mapped[float | None] = mapped_column(Float, nullable=True)
    audio_rms_mean: Mapped[float | None] = mapped_column(Float, nullable=True)
    audio_rms_peak: Mapped[float | None] = mapped_column(Float, nullable=True)
    voice_ratio: Mapped[float | None] = mapped_column(Float, nullable=True)
    speech_chars: Mapped[int | None] = mapped_column(Integer, nullable=True, default=0)

    # Resultados agregados (JSON para inspección en la interfaz).
    tags_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    categories_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    transcript_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    combined_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0, index=True)
    score_breakdown_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    # Marcado manual del usuario (revisión humana).
    user_marked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)
    user_note: Mapped[str | None] = mapped_column(Text, nullable=True)


class SceneTag(Base):
    """Etiqueta normalizada por escena (wd14 o siglip) para filtros rápidos."""

    __tablename__ = "scene_tags"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    scene_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    session_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)  # wd14_general|wd14_character|siglip
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    frames_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class FrameSample(Base):
    """Fotograma muestreado y sus inferencias individuales (revisables)."""

    __tablename__ = "frame_samples"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    scene_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    ts_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    motion: Mapped[float | None] = mapped_column(Float, nullable=True)
    wd14_tags_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    siglip_scores_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class AudioSegment(Base):
    """Segmento de audio: voz (VAD), silencio o evento de intensidad."""

    __tablename__ = "audio_segments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    episode_id: Mapped[str] = mapped_column(String(36), nullable=False)
    start_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    end_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False, index=True)  # voice|silence|loud
    rms_mean: Mapped[float | None] = mapped_column(Float, nullable=True)


class TranscriptSegment(Base):
    """Fragmento de transcripción local con confianza conservada."""

    __tablename__ = "transcript_segments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    episode_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    start_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    end_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    language: Mapped[str | None] = mapped_column(String(10), nullable=True)
    language_probability: Mapped[float | None] = mapped_column(Float, nullable=True)
    avg_logprob: Mapped[float | None] = mapped_column(Float, nullable=True)
    no_speech_prob: Mapped[float | None] = mapped_column(Float, nullable=True)
    # [[inicio, fin, palabra], …] en segundos del episodio (None en análisis antiguos).
    words_json: Mapped[list | None] = mapped_column(JSON, nullable=True)
    is_low_confidence: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class MotionSample(Base):
    """Serie temporal de intensidad de movimiento (por sesión)."""

    __tablename__ = "motion_samples"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    ts_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    intensity: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)


class AnalysisConfig(TimestampMixin, Base):
    """Configuración versionada del análisis (pesos y umbrales)."""

    __tablename__ = "analysis_configs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    weights_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    thresholds_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    options_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class ModelRegistry(TimestampMixin, Base):
    """Registro local de modelos: procedencia, licencia, integridad y estado."""

    __tablename__ = "model_registry"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False, unique=True)
    version: Mapped[str | None] = mapped_column(String(60), nullable=True)
    source_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    license: Mapped[str | None] = mapped_column(String(120), nullable=True)
    license_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    runtime: Mapped[str | None] = mapped_column(String(60), nullable=True)
    memory_requirement_mb: Mapped[int | None] = mapped_column(Integer, nullable=True)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    sha256: Mapped[str | None] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="missing", index=True)
    local_path: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)


# ---------------------------------------------------------------------------
# Fase 4 — Constructor inteligente de Shorts (tablas creadas por la 0003)
# ---------------------------------------------------------------------------


class ShortCandidate(TimestampMixin, Base):
    """Candidato a Short construido a partir de escenas relacionadas."""

    __tablename__ = "short_candidates"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    episode_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    session_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)

    title: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    start_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    end_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    duration_seconds: Mapped[float] = mapped_column(Float, nullable=False)

    score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0, index=True)
    score_breakdown_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    heuristic_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    llm_review_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    # candidate -> preview_pending -> preview_ready -> ready_to_export | error
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="candidate", index=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    favorite: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)

    duration_preset: Mapped[str | None] = mapped_column(String(20), nullable=True)
    category_summary_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    thumbnail_path: Mapped[str | None] = mapped_column(String(1000), nullable=True)

    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class ShortSceneLink(Base):
    """Escenas asociadas a un candidato (orden y contribución)."""

    __tablename__ = "short_scenes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    candidate_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    scene_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    contribution: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)


class ShortCutPoint(Base):
    """Puntos de corte del candidato con motivo y confianza."""

    __tablename__ = "short_cut_points"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    candidate_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(10), nullable=False)  # start|end
    seconds: Mapped[float] = mapped_column(Float, nullable=False)
    original_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.5)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)


class ShortClipConfig(TimestampMixin, Base):
    """Configuración del clip: duraciones, fps y opciones del constructor."""

    __tablename__ = "short_clip_configs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    candidate_id: Mapped[str] = mapped_column(String(36), nullable=False, unique=True, index=True)

    duration_preset: Mapped[str] = mapped_column(String(20), nullable=False, default="estandar")
    target_seconds: Mapped[float] = mapped_column(Float, nullable=False, default=60.0)
    min_seconds: Mapped[float] = mapped_column(Float, nullable=False, default=15.0)
    max_seconds: Mapped[float] = mapped_column(Float, nullable=False, default=90.0)
    fps: Mapped[float | None] = mapped_column(Float, nullable=True)
    options_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class ShortSubtitle(TimestampMixin, Base):
    """Subtítulos generados desde la transcripción local (sin traducción)."""

    __tablename__ = "short_subtitles"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    candidate_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)

    language: Mapped[str | None] = mapped_column(String(10), nullable=True)
    language_probability: Mapped[float | None] = mapped_column(Float, nullable=True)
    is_original_language: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    translated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    available: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    burned_in: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    low_confidence_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cues_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    style_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    srt_path: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    ass_path: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    vtt_path: Mapped[str | None] = mapped_column(String(1000), nullable=True)


class ShortReframe(TimestampMixin, Base):
    """Configuración y parámetros calculados del reencuadre 9:16."""

    __tablename__ = "short_reframes"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    candidate_id: Mapped[str] = mapped_column(String(36), nullable=False, unique=True, index=True)

    mode: Mapped[str] = mapped_column(String(20), nullable=False, default="center")
    x_offset: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    y_offset: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    smart_center: Mapped[float | None] = mapped_column(Float, nullable=True)
    blur_background: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    src_width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    src_height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    plan_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class ShortRender(TimestampMixin, Base):
    """Render (previsualización o exportación) con estado y progreso real."""

    __tablename__ = "short_renders"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    candidate_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    task_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)

    # preview | export
    kind: Mapped[str] = mapped_column(String(10), nullable=False, index=True)
    # queued -> running -> completed | failed | canceled
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="queued", index=True)
    progress: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    file_path: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ffmpeg_args_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    metrics_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class ShortExport(TimestampMixin, Base):
    """Historial de exportaciones de un candidato."""

    __tablename__ = "short_exports"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    candidate_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    render_id: Mapped[str | None] = mapped_column(String(36), nullable=True)

    output_path: Mapped[str] = mapped_column(String(1000), nullable=False)
    format: Mapped[str] = mapped_column(String(20), nullable=False, default="mp4")
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="completed", index=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class ShortsConfig(TimestampMixin, Base):
    """Configuración global del constructor (presets, pesos, LLM)."""

    __tablename__ = "shorts_config"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    name: Mapped[str] = mapped_column(String(120), nullable=False, default="default")
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    settings_json: Mapped[dict] = mapped_column(JSON, nullable=False)


