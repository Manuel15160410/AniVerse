"""Rutas del motor de análisis de anime (Fase 3).

Contrato principal:
- POST /api/episodes/{id}/analyze         → 202 (tarea analyze_episode)
- GET  /api/episodes/{id}/analysis        → historial de sesiones
- GET  /api/episodes/{id}/scenes          → escenas filtrables/ordenables
- GET  /api/episodes/{id}/candidates      → top N por puntuación
- GET  /api/episodes/{id}/transcript      → transcripción completa
- PATCH /api/scenes/{id}/mark             → marcado manual
- GET  /api/scenes/{id}/frame             → fotograma representativo (JPEG)
- GET/PUT /api/analysis/config            → pesos/umbrales (config por defecto)
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_task_manager
from app.core.errors import AppError
from app.db.models import (
    AnalysisConfig,
    AnalysisSession,
    Episode,
    Scene,
    SceneTag,
    TranscriptSegment,
)
from app.analysis.scoring import validate_weights
from app.schemas.analysis import (
    AnalysisConfigRead,
    AnalysisConfigUpdate,
    AnalysisSessionPage,
    AnalysisSessionRead,
    AnalyzeRequest,
    SceneMarkRequest,
    ScenePage,
    SceneRead,
    TaskAccepted,
    TranscriptPage,
    TranscriptSegmentRead,
)
from app.services.task_manager import TaskManager

router = APIRouter(tags=["analysis"])


def _get_episode_or_404(db: Session, episode_id: str) -> Episode:
    episode = db.get(Episode, episode_id)
    if episode is None:
        raise AppError(404, "episode_not_found", "El episodio no existe.")
    return episode


@router.post("/episodes/{episode_id}/analyze", status_code=202, response_model=TaskAccepted)
async def analyze_episode(
    episode_id: str,
    payload: AnalyzeRequest,
    db: Session = Depends(get_db),
    manager: TaskManager = Depends(get_task_manager),
) -> TaskAccepted:
    """Encola el análisis multimodal del episodio (202 + tarea SSE)."""
    episode = _get_episode_or_404(db, episode_id)
    if episode.status != "ready":
        raise AppError(
            409,
            "episode_not_ready",
            "El episodio debe estar importado (estado 'ready') para analizarse.",
        )
    options = payload.model_dump(exclude_none=True)
    task = await manager.submit(
        "analyze_episode",
        {"episode_id": episode_id, "options": options},
        episode_id=episode_id,
    )
    return TaskAccepted(task=task)


@router.get("/episodes/{episode_id}/analysis", response_model=AnalysisSessionPage)
def list_analysis_sessions(
    episode_id: str,
    db: Session = Depends(get_db),
    limit: int = 20,
    offset: int = 0,
) -> AnalysisSessionPage:
    """Historial de análisis del episodio (más recientes primero)."""
    _get_episode_or_404(db, episode_id)
    total = int(
        db.scalar(
            select(func.count()).select_from(AnalysisSession).where(AnalysisSession.episode_id == episode_id)
        )
        or 0
    )
    rows = db.scalars(
        select(AnalysisSession)
        .where(AnalysisSession.episode_id == episode_id)
        .order_by(AnalysisSession.created_at.desc(), AnalysisSession.id.desc())
        .limit(max(1, min(limit, 200)))
        .offset(max(0, offset))
    ).all()
    return AnalysisSessionPage(
        items=[AnalysisSessionRead.model_validate(row) for row in rows],
        total=total,
    )


#: Un episodio de 24 min ronda las 250 escenas: el límite general se queda corto.
_MAX_SCENES_PER_PAGE = 1000


def _latest_completed_session(db: Session, episode_id: str) -> str | None:
    return db.scalar(
        select(AnalysisSession.id)
        .where(AnalysisSession.episode_id == episode_id, AnalysisSession.status == "completed")
        .order_by(AnalysisSession.created_at.desc(), AnalysisSession.id.desc())
        .limit(1)
    )


def _scene_query_filters(
    db: Session,
    episode_id: str,
    session_id: str | None,
    category: str | None,
    tag: str | None,
):
    conditions = [Scene.episode_id == episode_id]
    # Sin sesión explícita, solo la última completada: no mezclar análisis.
    session_id = session_id or _latest_completed_session(db, episode_id)
    if session_id:
        conditions.append(Scene.session_id == session_id)
    if category or tag:
        tag_conditions = [SceneTag.scene_id == Scene.id]
        if category:
            tag_conditions.append(SceneTag.kind == "siglip")
            tag_conditions.append(SceneTag.name == category)
        if tag:
            tag_conditions.append(SceneTag.name == tag)
        from sqlalchemy import exists

        conditions.append(exists().where(*tag_conditions))
    return conditions


def _query_scenes_page(
    db: Session,
    *,
    episode_id: str,
    session_id: str | None,
    category: str | None,
    tag: str | None,
    min_score: float | None,
    order: str,
    limit: int,
    offset: int,
) -> ScenePage:
    conditions = _scene_query_filters(db, episode_id, session_id, category, tag)
    if min_score is not None:
        conditions.append(Scene.combined_score >= min_score)

    total = int(
        db.scalar(select(func.count()).select_from(Scene).where(*conditions)) or 0
    )
    order_clause = (
        Scene.combined_score.desc() if order == "score_desc" else Scene.start_seconds.asc()
    )
    rows = db.scalars(
        select(Scene).where(*conditions).order_by(order_clause, Scene.position.asc())
        .limit(limit).offset(max(0, offset))
    ).all()
    return ScenePage(items=[SceneRead.from_model(scene) for scene in rows], total=total)


@router.get("/episodes/{episode_id}/scenes", response_model=ScenePage)
def list_scenes(
    episode_id: str,
    db: Session = Depends(get_db),
    session_id: str | None = None,
    category: str | None = None,
    tag: str | None = None,
    min_score: float | None = None,
    order: str = "score_desc",
    limit: int = 100,
    offset: int = 0,
) -> ScenePage:
    """Escenas del episodio con filtros por categoría/etiqueta y orden."""
    _get_episode_or_404(db, episode_id)
    limit = max(1, min(limit, _MAX_SCENES_PER_PAGE))
    return _query_scenes_page(
        db,
        episode_id=episode_id,
        session_id=session_id,
        category=category,
        tag=tag,
        min_score=min_score,
        order=order,
        limit=limit,
        offset=offset,
    )


@router.get("/episodes/{episode_id}/candidates", response_model=ScenePage)
def list_candidates(
    episode_id: str,
    db: Session = Depends(get_db),
    session_id: str | None = None,
    top: int = 10,
) -> ScenePage:
    """Top N escenas por puntuación (los 'candidatos' a clip de la Fase 4)."""
    _get_episode_or_404(db, episode_id)
    return _query_scenes_page(
        db,
        episode_id=episode_id,
        session_id=session_id,
        category=None,
        tag=None,
        min_score=None,
        order="score_desc",
        limit=max(1, min(top, 200)),
        offset=0,
    )


@router.get("/episodes/{episode_id}/transcript", response_model=TranscriptPage)
def get_transcript(
    episode_id: str,
    db: Session = Depends(get_db),
    session_id: str | None = None,
    limit: int = 500,
    offset: int = 0,
) -> TranscriptPage:
    """Transcripción completa de la sesión indicada (o de la más reciente)."""
    _get_episode_or_404(db, episode_id)
    if session_id is None:
        session_id = _latest_completed_session(db, episode_id)
    conditions = [TranscriptSegment.episode_id == episode_id]
    if session_id:
        conditions.append(TranscriptSegment.session_id == session_id)
    total = int(db.scalar(select(func.count()).select_from(TranscriptSegment).where(*conditions)) or 0)
    rows = db.scalars(
        select(TranscriptSegment).where(*conditions)
        .order_by(TranscriptSegment.start_seconds.asc())
        .limit(max(1, min(limit, 2000)))
        .offset(max(0, offset))
    ).all()
    language = rows[0].language if rows else None
    language_probability = rows[0].language_probability if rows else None
    return TranscriptPage(
        language=language,
        language_probability=language_probability,
        items=[TranscriptSegmentRead.model_validate(row) for row in rows],
        total=total,
    )


@router.patch("/scenes/{scene_id}/mark", response_model=SceneRead)
def mark_scene(
    scene_id: str,
    payload: SceneMarkRequest,
    db: Session = Depends(get_db),
) -> SceneRead:
    """Marcado manual de escenas interesantes (revisión humana)."""
    scene = db.get(Scene, scene_id)
    if scene is None:
        raise AppError(404, "scene_not_found", "La escena no existe.")
    scene.user_marked = payload.marked
    if payload.note is not None:
        scene.user_note = payload.note
    db.commit()
    return SceneRead.from_model(scene)


@router.get("/scenes/{scene_id}/frame")
def get_scene_frame(scene_id: str, db: Session = Depends(get_db)) -> FileResponse:
    """Fotograma representativo de la escena (JPEG local)."""
    scene = db.get(Scene, scene_id)
    if scene is None:
        raise AppError(404, "scene_not_found", "La escena no existe.")
    if not scene.representative_frame_path or not Path(scene.representative_frame_path).is_file():
        raise AppError(404, "frame_not_found", "La escena no tiene fotograma representativo.")
    return FileResponse(
        scene.representative_frame_path,
        media_type="image/jpeg",
        headers={"Cache-Control": "private, max-age=86400"},
    )


@router.get("/analysis/config", response_model=AnalysisConfigRead)
def get_analysis_config(db: Session = Depends(get_db)) -> AnalysisConfigRead:
    config = db.scalar(select(AnalysisConfig).where(AnalysisConfig.is_default.is_(True)))
    if config is None:
        raise AppError(404, "config_not_found", "No existe configuración de análisis.")
    return AnalysisConfigRead.model_validate(config)


@router.put("/analysis/config", response_model=AnalysisConfigRead)
def update_analysis_config(
    payload: AnalysisConfigUpdate,
    db: Session = Depends(get_db),
) -> AnalysisConfigRead:
    """Actualiza pesos/umbrales/opciones de la configuración por defecto."""
    config = db.scalar(select(AnalysisConfig).where(AnalysisConfig.is_default.is_(True)))
    if config is None:
        raise AppError(404, "config_not_found", "No existe configuración de análisis.")
    if payload.weights is not None:
        config.weights_json = validate_weights(payload.weights)
    if payload.thresholds is not None:
        current = dict(config.thresholds_json or {})
        for key, value in payload.thresholds.items():
            if not isinstance(value, (int, float)) or value < 0:
                raise AppError(422, "validation_error", f"Umbral inválido: {key}={value}")
            current[key] = value
        config.thresholds_json = current
    if payload.options is not None:
        merged = dict(config.options_json or {})
        merged.update(payload.options)
        config.options_json = merged
    db.commit()
    return AnalysisConfigRead.model_validate(config)
