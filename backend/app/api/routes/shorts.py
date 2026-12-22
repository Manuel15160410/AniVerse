"""Rutas REST del Constructor de Shorts (Fase 4).

Contrato:
- POST /episodes/{id}/shorts/build      → 202 tarea build_shorts
- POST /episodes/{id}/auto-shorts       → 202 tarea auto_shorts (todo en uno)
- GET  /episodes/{id}/shorts            → candidatos del episodio
- GET  /shorts                          → biblioteca global (Mis Shorts)
- GET  /shorts/{id}                     → detalle completo
- PATCH /shorts/{id}                    → edición de parámetros
- DELETE /shorts/{id}                   → borrado (nunca toca el vídeo fuente)
- POST /shorts/{id}/preview | /export   → 202 tareas de render
- GET  /shorts/{id}/video               → MP4 con soporte Range (reproductor)
- GET  /shorts/{id}/thumbnail | /frame-preview | /subtitles/{fmt}
- GET  /shorts/llm/status  ·  POST /shorts/llm/download-model
- GET/PUT /shorts/config                → configuración del constructor
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import shutil
from pathlib import Path

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_task_manager
from app.config import Settings
from app.core.errors import AppError
from app.core.security import validate_audio_source
from app.db.models import (
    Episode,
    Scene,
    ShortCandidate,
    ShortClipConfig,
    ShortCutPoint,
    ShortExport,
    ShortRender,
    ShortSceneLink,
    ShortSubtitle,
    ShortReframe,
    new_uuid,
)
from app.schemas.shorts import (
    AutoShortsRequest,
    LlmStatusRead,
    ShortActionAccepted,
    ShortBuildAccepted,
    ShortBuildRequest,
    ShortCandidatePage,
    ShortCandidateRead,
    ShortCutPointRead,
    ShortDetailRead,
    ShortExportRead,
    ShortRenderRead,
    ShortSceneLinkRead,
    ShortsConfigRead,
    ShortsConfigUpdate,
    ShortUpdateRequest,
)
from app.services.library_service import delete_shorts, ensure_not_busy
from app.services.task_manager import TaskManager
from app.shorts import ollama_client
from app.shorts.auto import AUTO_JOB_TYPE
from app.shorts.editing import (
    DEFAULT_EDIT,
    cues_from_record,
    edit_settings,
    edited_at,
    mark_edited,
    publish_kit,
    rewrap_record,
    set_user_cues,
    style_from_record,
    trim_clip,
    write_subtitle_files,
)
from app.shorts.reframe import REFRAME_MODES, TRACKED_MODES, compute_plan
from app.shorts.render import RenderError, RenderRequest, run_frame_preview
from app.shorts.service import (
    BUILD_JOB_TYPE,
    DOWNLOAD_LLM_JOB_TYPE,
    EXPORT_JOB_TYPE,
    PREVIEW_JOB_TYPE,
    _candidate_dir,
    default_shorts_config,
    ensure_track,
)
from app.shorts.subtitles import describe_language
from app.shorts.tracking import center_at

router = APIRouter(tags=["shorts"])

_RANGE_PATTERN = re.compile(r"bytes=(\d*)-(\d*)$")
_MAX_RANGE_BYTES = 4 * 1024 * 1024
_MAX_FRAME_PREVIEWS = 40


# ------------------------------------------------------------------ helpers


def _get_candidate_or_404(db: Session, candidate_id: str) -> ShortCandidate:
    candidate = db.get(ShortCandidate, candidate_id)
    if candidate is None:
        raise AppError(404, "short_not_found", "El Short solicitado no existe.")
    return candidate


def _candidate_read(db: Session, candidate: ShortCandidate, settings: Settings) -> ShortCandidateRead:
    scene_count = int(
        db.scalar(select(func.count()).select_from(ShortSceneLink).where(ShortSceneLink.candidate_id == candidate.id))
        or 0
    )
    directory = settings.shorts_dir / candidate.id
    config = db.scalar(select(ShortClipConfig).where(ShortClipConfig.candidate_id == candidate.id))
    changed_at = edited_at(config)
    preview_time = _modified_at(directory / "preview.mp4")
    export_time = _modified_at(directory / "export.mp4")
    subtitle = db.scalar(select(ShortSubtitle).where(ShortSubtitle.candidate_id == candidate.id))
    reframe = db.scalar(select(ShortReframe).where(ShortReframe.candidate_id == candidate.id))
    language_info = (
        describe_language(subtitle.language, subtitle.language_probability) if subtitle else None
    )
    result = ShortCandidateRead.from_model(
        candidate,
        scene_count=scene_count,
        has_preview=preview_time is not None,
        has_export=export_time is not None,
        subtitle=subtitle,
        reframe=reframe,
        subtitle_note=language_info.get("note") if language_info else None,
    )
    result.preview_version = int((preview_time or 0) * 1000)
    result.export_version = int((export_time or 0) * 1000)
    result.preview_outdated = preview_time is not None and preview_time < changed_at
    result.export_outdated = export_time is not None and export_time < changed_at
    return result


def _modified_at(path: Path) -> float | None:
    try:
        return path.stat().st_mtime
    except OSError:
        return None


def _video_response(settings: Settings, path: Path, request_headers: dict, media_type: str = "video/mp4") -> Response:
    """MP4 con soporte de peticiones Range (imprescindible para <video>)."""
    if not path.is_file():
        raise AppError(404, "video_not_found", "El vídeo de este Short aún no se ha generado.")
    file_size = path.stat().st_size
    range_header = request_headers.get("range")
    if range_header:
        match = _RANGE_PATTERN.match(range_header.strip())
        if match:
            start_raw, end_raw = match.groups()
            if start_raw:
                start = int(start_raw)
                end = min(int(end_raw) if end_raw else file_size - 1, file_size - 1)
            else:  # "bytes=-N": los últimos N bytes
                start = max(0, file_size - int(end_raw or 0))
                end = file_size - 1
            # Trozos acotados: ni se carga el vídeo entero en RAM ni queda el
            # archivo abierto (en Windows impediría reemplazarlo al renderizar).
            end = min(end, start + _MAX_RANGE_BYTES - 1)
            if start >= file_size or start > end:
                return Response(
                    status_code=416,
                    headers={"Content-Range": f"bytes */{file_size}"},
                )
            length = end - start + 1
            with path.open("rb") as handle:
                handle.seek(start)
                data = handle.read(length)
            return Response(
                content=data,
                status_code=206,
                media_type=media_type,
                headers={
                    "Content-Range": f"bytes {start}-{end}/{file_size}",
                    "Accept-Ranges": "bytes",
                    "Content-Length": str(length),
                },
            )
    return FileResponse(
        path,
        media_type=media_type,
        headers={"Accept-Ranges": "bytes", "Cache-Control": "private, max-age=3600"},
    )


# ------------------------------------------------------------------- build


@router.post("/episodes/{episode_id}/shorts/build", status_code=202, response_model=ShortBuildAccepted)
async def build_shorts(
    episode_id: str,
    payload: ShortBuildRequest,
    db: Session = Depends(get_db),
    manager: TaskManager = Depends(get_task_manager),
) -> ShortBuildAccepted:
    """Encola la construcción de candidatos (202 + tarea con progreso SSE)."""
    episode = db.get(Episode, episode_id)
    if episode is None:
        raise AppError(404, "episode_not_found", "El episodio no existe.")
    has_analysis = db.scalar(
        select(func.count()).select_from(Scene).where(Scene.episode_id == episode_id)
    )
    if not has_analysis:
        raise AppError(
            409,
            "analysis_missing",
            "Analiza primero el episodio (Fase 3) para poder construir Shorts.",
        )
    options = payload.model_dump(exclude_none=True)
    task = await manager.submit(
        BUILD_JOB_TYPE,
        {"episode_id": episode_id, "options": options},
        episode_id=episode_id,
    )
    return ShortBuildAccepted(task=task)


@router.post("/episodes/{episode_id}/auto-shorts", status_code=202, response_model=ShortActionAccepted)
async def auto_shorts(
    episode_id: str,
    payload: AutoShortsRequest,
    db: Session = Depends(get_db),
    manager: TaskManager = Depends(get_task_manager),
) -> ShortActionAccepted:
    """Todo en uno: analiza (si falta), elige los mejores momentos y los exporta.

    Se acepta también con la importación en curso: la cola es secuencial y la
    tarea comprueba al empezar que el episodio esté listo.
    """
    episode = db.get(Episode, episode_id)
    if episode is None:
        raise AppError(404, "episode_not_found", "El episodio no existe.")
    if episode.status == "error":
        raise AppError(409, "episode_not_ready", episode.error_message or "La importación del episodio falló.")
    task = await manager.submit(
        AUTO_JOB_TYPE,
        {"episode_id": episode_id, "options": payload.model_dump(exclude_none=True)},
        episode_id=episode_id,
    )
    return ShortActionAccepted(task=task)


@router.get("/episodes/{episode_id}/shorts", response_model=ShortCandidatePage)
def list_episode_shorts(
    episode_id: str,
    request: Request,
    db: Session = Depends(get_db),
    order: str = "score_desc",
    limit: int = 50,
    offset: int = 0,
) -> ShortCandidatePage:
    """Candidatos construidos para un episodio."""
    settings: Settings = request.app.state.settings
    if db.get(Episode, episode_id) is None:
        raise AppError(404, "episode_not_found", "El episodio no existe.")
    return _query_shorts(db, settings, episode_id=episode_id, status=None, favorite=None, order=order, limit=limit, offset=offset)


# --------------------------------------------------------- biblioteca global


@router.get("/shorts", response_model=ShortCandidatePage)
def list_shorts(
    request: Request,
    db: Session = Depends(get_db),
    episode_id: str | None = None,
    status: str | None = None,
    favorite: bool | None = None,
    order: str = "score_desc",
    limit: int = 60,
    offset: int = 0,
) -> ShortCandidatePage:
    """Biblioteca «Mis Shorts» (persistente entre reinicios)."""
    settings: Settings = request.app.state.settings
    limit = max(1, min(limit, settings.max_page_size))
    return _query_shorts(db, settings, episode_id=episode_id, status=status, favorite=favorite, order=order, limit=limit, offset=offset)


def _query_shorts(
    db: Session,
    settings: Settings,
    *,
    episode_id: str | None,
    status: str | None,
    favorite: bool | None,
    order: str,
    limit: int,
    offset: int,
) -> ShortCandidatePage:
    conditions = []
    if episode_id:
        conditions.append(ShortCandidate.episode_id == episode_id)
    if status:
        conditions.append(ShortCandidate.status == status)
    if favorite is not None:
        conditions.append(ShortCandidate.favorite.is_(bool(favorite)))
    total = int(db.scalar(select(func.count()).select_from(ShortCandidate).where(*conditions)) or 0)
    order_clause = {
        "score_desc": ShortCandidate.score.desc(),
        "recent": ShortCandidate.created_at.desc(),
        "time": ShortCandidate.start_seconds.asc(),
    }.get(order, ShortCandidate.score.desc())
    rows = db.scalars(
        select(ShortCandidate)
        .where(*conditions)
        .order_by(order_clause)
        .limit(max(1, min(limit, 200)))
        .offset(max(0, offset))
    ).all()
    return ShortCandidatePage(
        items=[_candidate_read(db, candidate, settings) for candidate in rows],
        total=total,
    )


# ------------------------------------------------------------------- LLM
# (rutas ESTÁTICAS antes que las parametrizadas /shorts/{candidate_id})


@router.get("/shorts/llm/status", response_model=LlmStatusRead)
def llm_status(request: Request) -> LlmStatusRead:
    """Estado de Ollama/modelo/VRAM (sin arrancar procesos del usuario)."""
    settings: Settings = request.app.state.settings
    return LlmStatusRead(**ollama_client.get_status(settings).to_dict())


@router.post("/shorts/llm/download-model", status_code=202, response_model=ShortActionAccepted)
async def download_llm_model(
    request: Request,
    manager: TaskManager = Depends(get_task_manager),
) -> ShortActionAccepted:
    """Descarga EXPLÍCITA del modelo (el usuario la pide; verifica espacio)."""
    settings: Settings = request.app.state.settings
    _, model = ollama_client.get_ollama_settings(settings)
    task = await manager.submit(DOWNLOAD_LLM_JOB_TYPE, {"model": model})
    return ShortActionAccepted(task=task)


# ------------------------------------------------------------------- config


@router.get("/shorts/config", response_model=ShortsConfigRead)
def get_shorts_config(db: Session = Depends(get_db)) -> ShortsConfigRead:
    return ShortsConfigRead.model_validate(default_shorts_config(db))


@router.put("/shorts/config", response_model=ShortsConfigRead)
def update_shorts_config(
    payload: ShortsConfigUpdate,
    db: Session = Depends(get_db),
) -> ShortsConfigRead:
    config = default_shorts_config(db)
    allowed = {
        "duration_preset", "target_seconds", "min_seconds", "max_seconds",
        "top_n", "join_threshold", "use_llm", "weights",
        "preview_width", "preview_height", "export_width", "export_height", "enable_nvenc",
    }
    merged = dict(config.settings_json or {})
    for key, value in (payload.settings or {}).items():
        if key not in allowed:
            raise AppError(422, "invalid_setting", f"Ajuste desconocido: {key}")
        merged[key] = value
    if merged.get("min_seconds", 15) > merged.get("max_seconds", 90):
        raise AppError(422, "invalid_range", "min_seconds no puede superar max_seconds.")
    config.settings_json = merged
    db.commit()
    return ShortsConfigRead.model_validate(config)


@router.get("/shorts/{candidate_id}", response_model=ShortDetailRead)
def get_short(candidate_id: str, request: Request, db: Session = Depends(get_db)) -> ShortDetailRead:
    """Detalle completo: candidato, escenas, cortes, subtítulos, reencuadre, renders."""
    candidate = _get_candidate_or_404(db, candidate_id)
    settings: Settings = request.app.state.settings

    scene_links = db.scalars(
        select(ShortSceneLink)
        .where(ShortSceneLink.candidate_id == candidate_id)
        .order_by(ShortSceneLink.position.asc())
    ).all()
    scene_rows = {scene.id: scene for scene in db.scalars(
        select(Scene).where(Scene.id.in_([link.scene_id for link in scene_links] or ["-"]))
    ).all()} if scene_links else {}
    scenes_read = [
        ShortSceneLinkRead(
            scene_id=link.scene_id,
            position=link.position,
            contribution=link.contribution,
            start_seconds=scene_rows[link.scene_id].start_seconds if link.scene_id in scene_rows else None,
            end_seconds=scene_rows[link.scene_id].end_seconds if link.scene_id in scene_rows else None,
            thumbnail_url=f"/api/scenes/{link.scene_id}/frame" if link.scene_id in scene_rows else None,
        )
        for link in scene_links
    ]
    cut_points = [
        ShortCutPointRead.model_validate(row, from_attributes=True)
        for row in db.scalars(
            select(ShortCutPoint).where(ShortCutPoint.candidate_id == candidate_id)
        ).all()
    ]
    renders = [
        ShortRenderRead.model_validate(row, from_attributes=True)
        for row in db.scalars(
            select(ShortRender)
            .where(ShortRender.candidate_id == candidate_id)
            .order_by(ShortRender.created_at.desc())
            .limit(20)
        ).all()
    ]
    exports = [
        ShortExportRead.model_validate(row, from_attributes=True)
        for row in db.scalars(
            select(ShortExport)
            .where(ShortExport.candidate_id == candidate_id)
            .order_by(ShortExport.created_at.desc())
            .limit(20)
        ).all()
    ]
    config = db.scalar(select(ShortClipConfig).where(ShortClipConfig.candidate_id == candidate_id))
    subtitle = db.scalar(select(ShortSubtitle).where(ShortSubtitle.candidate_id == candidate_id))
    reframe = db.scalar(select(ShortReframe).where(ShortReframe.candidate_id == candidate_id))

    from app.schemas.shorts import ShortReframeRead, ShortSubtitleRead

    subtitle_read = None
    if subtitle is not None:
        info = describe_language(subtitle.language, subtitle.language_probability)
        subtitle_read = ShortSubtitleRead(
            available=bool(subtitle.available),
            enabled=bool(subtitle.enabled),
            burned_in=bool(subtitle.burned_in),
            language=subtitle.language,
            language_probability=subtitle.language_probability,
            is_original_language=bool(subtitle.is_original_language),
            translated=bool(subtitle.translated),
            low_confidence_count=int(subtitle.low_confidence_count),
            note=info.get("note"),
            style=subtitle.style_json,
            cues=[
                {"start": cue.start, "end": cue.end, "text": cue.text, "low_confidence": cue.low_confidence}
                for cue in cues_from_record(subtitle)
            ],
        )
    reframe_read = (
        ShortReframeRead(
            mode=reframe.mode,
            x_offset=reframe.x_offset,
            y_offset=reframe.y_offset,
            smart_center=reframe.smart_center,
            blur_background=bool(reframe.blur_background),
            src_width=reframe.src_width,
            src_height=reframe.src_height,
            plan=reframe.plan_json,
        )
        if reframe is not None
        else None
    )
    edit = edit_settings(config)
    episode = db.get(Episode, candidate.episode_id)
    return ShortDetailRead(
        candidate=_candidate_read(db, candidate, settings),
        config={
            "duration_preset": config.duration_preset,
            "target_seconds": config.target_seconds,
            "min_seconds": config.min_seconds,
            "max_seconds": config.max_seconds,
            "fps": config.fps,
            "options": config.options_json,
        }
        if config is not None
        else None,
        subtitles=subtitle_read,
        reframe=reframe_read,
        scenes=scenes_read,
        cut_points=cut_points,
        renders=renders,
        exports=exports,
        edit=edit,
        episode_duration=episode.duration_seconds if episode else None,
        source_available=episode is not None and Path(episode.original_path).is_file(),
        publish=publish_kit(candidate, episode, edit["hook_text"]),
    )


@router.patch("/shorts/{candidate_id}", response_model=ShortCandidateRead)
def update_short(
    candidate_id: str,
    payload: ShortUpdateRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> ShortCandidateRead:
    candidate = _get_candidate_or_404(db, candidate_id)
    data = payload.model_dump(exclude_none=True)

    if "title" in data:
        candidate.title = data["title"]
    if "favorite" in data:
        candidate.favorite = bool(data["favorite"])
    if "notes" in data:
        candidate.notes = data["notes"]

    config = db.scalar(select(ShortClipConfig).where(ShortClipConfig.candidate_id == candidate_id))
    if config is None:
        config = ShortClipConfig(
            id=new_uuid(),
            candidate_id=candidate_id,
            duration_preset="personalizado",
            target_seconds=60.0,
            min_seconds=15.0,
            max_seconds=90.0,
        )
        db.add(config)
    for field in ("fps", "target_seconds", "min_seconds", "max_seconds"):
        if field in data:
            setattr(config, field, float(data[field]))
    if "target_seconds" in data or "fps" in data or "min_seconds" in data or "max_seconds" in data:
        config.duration_preset = "personalizado"

    subtitle = db.scalar(select(ShortSubtitle).where(ShortSubtitle.candidate_id == candidate_id))
    reframe = db.scalar(select(ShortReframe).where(ShortReframe.candidate_id == candidate_id))

    edit = edit_settings(config)
    edit.update({key: data[key] for key in DEFAULT_EDIT if key in data})
    if data.get("music_path"):
        edit["music_path"] = str(validate_audio_source(data["music_path"]))

    if "start_seconds" in data or "end_seconds" in data:
        trim_clip(
            db,
            candidate,
            db.get(Episode, candidate.episode_id),
            subtitle,
            reframe,
            start=data.get("start_seconds", candidate.start_seconds),
            end=data.get("end_seconds", candidate.end_seconds),
        )

    if subtitle is not None:
        if "subtitle_enabled" in data:
            subtitle.enabled = data["subtitle_enabled"]
        if "subtitle_burned_in" in data:
            subtitle.burned_in = data["subtitle_burned_in"]
        if "subtitle_style" in data:
            previous_style = subtitle.style_json or {}
            allowed = {
                "font_name", "font_size", "bold", "primary_colour", "outline_colour",
                "back_colour", "outline", "shadow", "border_style", "alignment",
                "margin_v", "margin_h", "max_chars_per_line", "max_lines",
                "animation", "words_per_group", "uppercase", "highlight_colour",
            }
            subtitle.style_json = {
                **previous_style,
                **{key: value for key, value in data["subtitle_style"].items() if key in allowed},
            }
            style_from_record(subtitle)  # 422 si algún valor no es válido
            if subtitle.style_json.get("max_chars_per_line") != previous_style.get("max_chars_per_line"):
                rewrap_record(subtitle)
        if "cues" in data:
            set_user_cues(subtitle, data["cues"], candidate.duration_seconds)

    if reframe is not None:
        if "reframe_mode" in data:
            reframe.mode = data["reframe_mode"]
            reframe.blur_background = data["reframe_mode"] == "blur"
        if "x_offset" in data:
            reframe.x_offset = data["x_offset"]
        if "y_offset" in data:
            reframe.y_offset = data["y_offset"]

    content_fields = set(data) - {"favorite"}
    render_fields = content_fields - {"title", "notes", "target_seconds", "min_seconds", "max_seconds"}
    if content_fields:
        mark_edited(config, affects_render=bool(render_fields), edit=edit)
    if subtitle is not None and render_fields:
        write_subtitle_files(
            subtitle, _candidate_dir(request.app.state.settings, candidate_id), speed=float(edit["speed"])
        )

    db.commit()
    return _candidate_read(db, candidate, request.app.state.settings)


@router.delete("/shorts/{candidate_id}", status_code=204)
def delete_short(
    candidate_id: str,
    request: Request,
    db: Session = Depends(get_db),
) -> Response:
    """Elimina el candidato y SUS archivos generados (nunca el vídeo fuente)."""
    _get_candidate_or_404(db, candidate_id)
    ensure_not_busy(db, candidate_id=candidate_id)
    directories = delete_shorts(db, request.app.state.settings, [candidate_id])
    db.commit()
    # Borrado de archivos generados tras confirmar la transacción.
    for directory in directories:
        shutil.rmtree(directory, ignore_errors=True)
    return Response(status_code=204)


# ------------------------------------------------------------------- render


@router.post("/shorts/{candidate_id}/preview", status_code=202, response_model=ShortActionAccepted)
async def render_preview(
    candidate_id: str,
    db: Session = Depends(get_db),
    manager: TaskManager = Depends(get_task_manager),
) -> ShortActionAccepted:
    candidate = _get_candidate_or_404(db, candidate_id)
    task = await manager.submit(
        PREVIEW_JOB_TYPE,
        {"candidate_id": candidate_id},
        episode_id=candidate.episode_id,
    )
    return ShortActionAccepted(task=task)


@router.post("/shorts/{candidate_id}/export", status_code=202, response_model=ShortActionAccepted)
async def export_short(
    candidate_id: str,
    db: Session = Depends(get_db),
    manager: TaskManager = Depends(get_task_manager),
) -> ShortActionAccepted:
    candidate = _get_candidate_or_404(db, candidate_id)
    task = await manager.submit(
        EXPORT_JOB_TYPE,
        {"candidate_id": candidate_id},
        episode_id=candidate.episode_id,
    )
    return ShortActionAccepted(task=task)


# ------------------------------------------------------------------- medios


@router.get("/shorts/{candidate_id}/video")
def get_short_video(
    candidate_id: str,
    request: Request,
    db: Session = Depends(get_db),
    kind: str = "preview",
    download: bool = False,
) -> Response:
    candidate = _get_candidate_or_404(db, candidate_id)
    settings: Settings = request.app.state.settings
    name = "export.mp4" if kind == "export" else "preview.mp4"
    path = settings.shorts_dir / candidate_id / name
    if download and path.is_file():
        stem = re.sub(r"[^\w \-]+", "", candidate.title).strip()[:80] or "short"
        return FileResponse(path, media_type="video/mp4", filename=f"{stem}.mp4")
    return _video_response(settings, path, dict(request.headers))


@router.get("/shorts/{candidate_id}/thumbnail")
def get_short_thumbnail(candidate_id: str, request: Request, db: Session = Depends(get_db)) -> FileResponse:
    candidate = _get_candidate_or_404(db, candidate_id)
    if not candidate.thumbnail_path or not Path(candidate.thumbnail_path).is_file():
        raise AppError(404, "thumbnail_not_found", "El Short aún no tiene miniatura: genera la vista previa.")
    return FileResponse(
        candidate.thumbnail_path,
        media_type="image/jpeg",
        headers={"Cache-Control": "private, max-age=3600"},
    )


@router.get("/shorts/{candidate_id}/frame-preview")
async def get_frame_preview(
    candidate_id: str,
    request: Request,
    db: Session = Depends(get_db),
    mode: str | None = None,
    x_offset: float | None = None,
    y_offset: float | None = None,
    at: float | None = None,
) -> Response:
    """JPEG real del encuadre en el segundo ``at`` del clip (por defecto, la mitad)."""
    candidate = _get_candidate_or_404(db, candidate_id)
    settings: Settings = request.app.state.settings
    if mode is not None and mode not in REFRAME_MODES:
        raise AppError(422, "invalid_reframe_mode", f"Modo de encuadre desconocido: {mode}")
    episode = db.get(Episode, candidate.episode_id)
    if episode is None or not Path(episode.original_path).is_file():
        raise AppError(409, "source_missing", "El archivo del episodio no está disponible.")
    reframe = db.scalar(select(ShortReframe).where(ShortReframe.candidate_id == candidate_id))
    if reframe is None:
        raise AppError(404, "reframe_missing", "El candidato no tiene configuración de reencuadre.")
    config = db.scalar(select(ShortClipConfig).where(ShortClipConfig.candidate_id == candidate_id))
    effective_mode = mode or reframe.mode
    duration = candidate.duration_seconds
    moment = min(max(0.0, duration / 2 if at is None else at), max(0.0, duration - 0.1))

    center: float | None = None
    try:
        if effective_mode in TRACKED_MODES:
            track = await asyncio.to_thread(
                ensure_track,
                request.app.state.session_factory,
                settings,
                candidate_id,
                {"reframe": reframe, "candidate": candidate, "episode": episode},
            )
            center = center_at(track, moment)
        plan = compute_plan(
            reframe.src_width or episode.width or 640,
            reframe.src_height or episode.height or 360,
            dst_width=720,
            dst_height=1280,
            mode=effective_mode,
            x_offset=reframe.x_offset if x_offset is None else x_offset,
            y_offset=reframe.y_offset if y_offset is None else y_offset,
            smart_center=center,
        )
        edit = edit_settings(config)
        color, remaster = str(edit["color"]), bool(edit["remaster"])
        fingerprint = hashlib.sha256(
            json.dumps([plan.to_dict(), color, remaster, round(candidate.start_seconds + moment, 3)]).encode()
        ).hexdigest()[:20]
        directory = settings.shorts_dir / candidate_id / "frames"
        output = directory / f"{fingerprint}.jpg"
        if not output.is_file():
            render_request = RenderRequest(
                source_path=Path(episode.original_path),
                output_path=output,
                start_seconds=candidate.start_seconds + moment,
                duration_seconds=0.2,
                plan=plan,
                kind="preview",
                color=color,
                remaster=remaster,
            )
            await run_frame_preview(settings, render_request, output)
            _prune_oldest(directory, _MAX_FRAME_PREVIEWS)
    except RenderError as exc:
        raise AppError(500, "frame_preview_failed", str(exc)) from exc
    return FileResponse(output, media_type="image/jpeg", headers={"Cache-Control": "no-cache"})


def _prune_oldest(directory: Path, keep: int) -> None:
    files = sorted(directory.glob("*.jpg"), key=lambda item: _modified_at(item) or 0.0, reverse=True)
    for stale in files[keep:]:
        stale.unlink(missing_ok=True)


@router.get("/shorts/{candidate_id}/subtitles/{fmt}")
def get_short_subtitles(
    candidate_id: str,
    fmt: str,
    db: Session = Depends(get_db),
) -> FileResponse:
    if fmt not in ("srt", "ass", "vtt"):
        raise AppError(404, "subtitle_format", "Formato no soportado (srt|ass|vtt).")
    subtitle = db.scalar(select(ShortSubtitle).where(ShortSubtitle.candidate_id == candidate_id))
    if subtitle is None or not subtitle.available:
        raise AppError(404, "subtitles_missing", "Este Short no tiene subtítulos (sin transcripción).")
    path = getattr(subtitle, f"{fmt}_path")
    if not path or not Path(path).is_file():
        raise AppError(404, "subtitles_file_missing", "El archivo de subtítulos no está disponible.")
    media = {"srt": "application/x-subrip", "ass": "text/plain", "vtt": "text/vtt"}[fmt]
    return FileResponse(path, media_type=media, filename=f"subtitles.{fmt}")


# ----------------------------------------------------------------- utilidades


@router.get("/shorts/{candidate_id}/renders", response_model=list[ShortRenderRead])
def list_renders(candidate_id: str, db: Session = Depends(get_db)) -> list:
    _get_candidate_or_404(db, candidate_id)
    rows = db.scalars(
        select(ShortRender)
        .where(ShortRender.candidate_id == candidate_id)
        .order_by(ShortRender.created_at.desc())
        .limit(20)
    ).all()
    return [ShortRenderRead.model_validate(row, from_attributes=True) for row in rows]
