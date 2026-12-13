"""Servicio del Constructor de Shorts (Fase 4): orquestación con TaskManager.

Trabajos registrados (worker asyncio, progreso real por SSE):
- ``build_shorts``         : escenas → momentos → candidatos puntuados (+LLM opcional).
- ``render_short_preview`` : render MP4 vertical con subtítulos (vista previa).
- ``export_short``         : exportación final 1080×1920 (H.264/AAC).

Todo local; el vídeo fuente nunca se modifica. Sin Ollama el flujo completo
funciona con la puntuación heurística (degradación documentada).
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import select

from app.config import Settings
from app.core.errors import AppError
from app.db.models import (
    AudioSegment,
    Episode,
    MotionSample,
    Scene,
    ShortCandidate,
    ShortClipConfig,
    ShortCutPoint,
    ShortExport,
    ShortReframe,
    ShortRender,
    ShortSceneLink,
    ShortSubtitle,
    ShortsConfig,
    TranscriptSegment,
    new_uuid,
    utcnow,
)
from app.services.task_manager import JobCanceled, JobContext
from app.shorts import ollama_client, selector
from app.shorts.candidates import (
    DEFAULT_MAX_SECONDS,
    DEFAULT_MIN_SECONDS,
    DEFAULT_TARGET_SECONDS,
    DURATION_PRESETS,
    CandidateDraft,
    deduplicate_candidates,
    draft_candidates_from_moments,
    score_candidates,
)
from app.shorts.grouping import SceneLite, group_scenes_into_moments, merge_tiny_moments
from app.shorts.reframe import (
    EXPORT_HEIGHT,
    EXPORT_WIDTH,
    PREVIEW_HEIGHT,
    PREVIEW_WIDTH,
    ReframePlan,
    compute_plan,
    motion_center_of_mass,
)
from app.shorts.render import RenderError, run_render_with_progress
from app.shorts.subtitles import (
    SubtitleStyle,
    collect_cues_for_window,
    describe_language,
    normalize_cues,
    render_ass,
    render_srt,
    render_vtt,
)

logger = logging.getLogger(__name__)

BUILD_JOB_TYPE = "build_shorts"
PREVIEW_JOB_TYPE = "render_short_preview"
EXPORT_JOB_TYPE = "export_short"
DOWNLOAD_LLM_JOB_TYPE = "download_llm_model"

DEFAULT_SHORTS_SETTINGS: dict[str, Any] = {
    "duration_preset": "estandar",
    "target_seconds": 60.0,
    "min_seconds": 15.0,
    "max_seconds": 90.0,
    "top_n": 6,
    "join_threshold": 0.45,
    "use_llm": True,
    "weights": None,  # usa DEFAULT_CANDIDATE_WEIGHTS
    "preview_width": PREVIEW_WIDTH,
    "preview_height": PREVIEW_HEIGHT,
    "export_width": EXPORT_WIDTH,
    "export_height": EXPORT_HEIGHT,
    "enable_nvenc": False,
}


def default_shorts_config(db) -> ShortsConfig:
    """Config por defecto idempotente (llamado al arrancar y en la API)."""
    config = db.scalar(select(ShortsConfig).where(ShortsConfig.is_default.is_(True)))
    if config is None:
        config = ShortsConfig(
            name="default", is_default=True, settings_json=dict(DEFAULT_SHORTS_SETTINGS)
        )
        db.add(config)
        db.commit()
        db.refresh(config)
    return config


def _candidate_dir(settings: Settings, candidate_id: str) -> Path:
    directory = settings.shorts_dir / candidate_id
    directory.mkdir(parents=True, exist_ok=True)
    return directory


# ============================================================== build_shorts


def _load_analysis_data(ctx: JobContext, episode_id: str, session_id: str | None) -> dict:
    """Carga escenas y señales de la sesión de análisis (Fase 3)."""
    with ctx.session_factory() as db:
        if not session_id:
            latest = db.scalars(
                select(Scene.session_id)
                .where(Scene.episode_id == episode_id)
                .order_by(Scene.created_at.desc())
                .limit(1)
            ).first()
            session_id = latest
        if not session_id:
            raise AppError(
                409,
                "analysis_missing",
                "El episodio no tiene análisis completado: ejecuta primero el análisis (Fase 3).",
            )
        scenes = db.scalars(
            select(Scene).where(Scene.session_id == session_id).order_by(Scene.position.asc())
        ).all()
        if not scenes:
            raise AppError(409, "scenes_empty", "La sesión de análisis no tiene escenas.")
        motion = db.scalars(
            select(MotionSample)
            .where(MotionSample.session_id == session_id)
            .order_by(MotionSample.ts_seconds.asc())
        ).all()
        voice = db.scalars(
            select(AudioSegment).where(
                AudioSegment.session_id == session_id, AudioSegment.kind == "voice"
            )
        ).all()
        transcript = db.scalars(
            select(TranscriptSegment)
            .where(TranscriptSegment.session_id == session_id)
            .order_by(TranscriptSegment.start_seconds.asc())
        ).all()
        episode = db.get(Episode, episode_id)
        if episode is None:
            raise AppError(404, "episode_not_found", "El episodio no existe.")
        transcript_data = [
            {
                "start_seconds": seg.start_seconds,
                "end_seconds": seg.end_seconds,
                "text": seg.text,
                "is_low_confidence": seg.is_low_confidence,
            }
            for seg in transcript
        ]
        language = transcript[0].language if transcript else None
        language_probability = transcript[0].language_probability if transcript else None
        return {
            "scenes": scenes,
            "motion_timestamps": [m.ts_seconds for m in motion],
            "motion_values": [m.intensity for m in motion],
            "voice_segments": [(v.start_seconds, v.end_seconds) for v in voice],
            "transcript": transcript_data,
            "language": language,
            "language_probability": language_probability,
            "episode": episode,
            "session_id": session_id,
        }


def _drafts_from_rows(
    scenes: list[Scene],
    *,
    transcript_pairs: list[tuple[float, float]],
    motion_timestamps: list[float],
    motion_values: list[float],
    voice_segments: list[tuple[float, float]],
    target_seconds: float,
    min_seconds: float,
    max_seconds: float,
    join_threshold: float,
    weights: dict[str, float] | None,
    ctx: JobContext,
) -> list[CandidateDraft]:
    scene_lites = [SceneLite.from_model(scene) for scene in scenes]
    ctx.report(30, f"Agrupando {len(scene_lites)} escenas en momentos…")
    moments = group_scenes_into_moments(
        scene_lites,
        transcript_pairs,
        join_threshold=join_threshold,
        max_duration=max_seconds,
    )
    moments = merge_tiny_moments(
        moments,
        transcript_pairs,
        min_duration=min_seconds,
        max_duration=max_seconds,
    )
    if not moments:
        raise AppError(
            422, "moments_empty", "No se pudieron construir momentos con este análisis."
        )
    ctx.report(
        45,
        f"{len(moments)} momentos narrativos; construyendo ventanas candidatas…",
    )
    drafts = draft_candidates_from_moments(
        moments,
        target_seconds=target_seconds,
        min_seconds=min_seconds,
        max_seconds=max_seconds,
        motion_timestamps=motion_timestamps,
        motion_values=motion_values,
        voice_segments=voice_segments,
    )
    if not drafts:
        raise AppError(
            422,
            "candidates_empty",
            "Ningún momento alcanza la duración mínima configurada; prueba una duración menor.",
        )
    ctx.report(62, f"{len(drafts)} ventanas candidatas; puntuando…")
    drafts = score_candidates(
        drafts, weights=weights, target_seconds=target_seconds, min_seconds=min_seconds
    )
    return drafts


def _dialog_excerpts(drafts: list[CandidateDraft], transcript: list[dict]) -> dict[int, str]:
    """Extractos de diálogo por candidato (para el prompt del LLM)."""
    excerpts: dict[int, str] = {}
    for index, draft in enumerate(drafts):
        pieces: list[str] = []
        for segment in transcript:
            if segment["end_seconds"] <= draft.start or segment["start_seconds"] >= draft.end:
                continue
            pieces.append(segment["text"].strip())
        excerpts[index] = " / ".join(pieces)[: selector.MAX_DIALOG_EXCERPT]
    return excerpts


async def run_build_shorts(ctx: JobContext) -> None:
    """Trabajo build_shorts: construye, puntúa, (opcional) revisa con LLM y persiste."""
    import asyncio

    await asyncio.to_thread(_run_build_shorts_sync, ctx)


def _run_build_shorts_sync(ctx: JobContext) -> None:
    settings: Settings = ctx.settings
    payload = ctx.payload
    episode_id = str(payload.get("episode_id") or "")
    options = dict(payload.get("options") or {})

    started = time.monotonic()
    ctx.report(5, "Cargando escenas del análisis…")
    with ctx.session_factory() as db:
        config = default_shorts_config(db)
        config_settings = dict(config.settings_json or {})
    config_settings.update({k: v for k, v in options.items() if v is not None})

    preset = str(config_settings.get("duration_preset") or "estandar")
    # El objetivo lo manda el PRESET salvo que la petición fije target_seconds
    # explícitamente (la config por defecto contiene 60.0 y no debe anularlo).
    if options.get("target_seconds") is not None:
        target_seconds = float(options["target_seconds"])
    else:
        target_seconds = float(DURATION_PRESETS.get(preset, DEFAULT_TARGET_SECONDS))
    min_seconds = float(config_settings.get("min_seconds") or DEFAULT_MIN_SECONDS)
    max_seconds = float(config_settings.get("max_seconds") or DEFAULT_MAX_SECONDS)
    top_n = int(config_settings.get("top_n") or 6)
    join_threshold = float(config_settings.get("join_threshold") or 0.45)
    use_llm = bool(config_settings.get("use_llm", True)) and settings.ollama_enabled
    weights = config_settings.get("weights") or None

    data = _load_analysis_data(ctx, episode_id, options.get("session_id"))
    episode = data["episode"]
    if not episode.original_path or not Path(episode.original_path).is_file():
        raise AppError(409, "source_missing", "El archivo del episodio no está disponible en disco.")

    drafts = _drafts_from_rows(
        data["scenes"],
        transcript_pairs=[(seg["start_seconds"], seg["end_seconds"]) for seg in data["transcript"]],
        motion_timestamps=data["motion_timestamps"],
        motion_values=data["motion_values"],
        voice_segments=data["voice_segments"],
        target_seconds=target_seconds,
        min_seconds=min_seconds,
        max_seconds=max_seconds,
        join_threshold=join_threshold,
        weights=weights,
        ctx=ctx,
    )
    drafts = deduplicate_candidates(drafts, max_count=top_n)
    ctx.report(72, f"{len(drafts)} candidatos finales tras deduplicación.")

    llm_review: dict | None = None
    if use_llm and drafts:
        ctx.report(78, "Consultando Ollama (opcional)…")
        review = selector.review_with_llm(
            settings,
            drafts,
            target_seconds=target_seconds,
            dialog_excerpts=_dialog_excerpts(drafts, data["transcript"]),
        )
        llm_review = review
        if review.get("status") == "ok":
            selector.apply_review_to_drafts(drafts, {"review": review["review"]})
            ctx.report(
                84,
                f"Selección revisada con {review.get('model')} (LLM local).",
            )
        else:
            ctx.report(
                84,
                f"LLM no usado ({review.get('status')}); se conserva la puntuación heurística.",
                level="warning",
            )

    # ------------------------------------------------------------- persistencia
    ctx.report(88, "Guardando candidatos, subtítulos y reencuadre…")
    language = data["language"]
    language_probability = data["language_probability"]
    language_info = describe_language(language, language_probability)
    with ctx.session_factory() as db:
        # Reconstruir con los mismos parámetros (preset+objetivo) REEMPLAZA los
        # candidatos anteriores del episodio, sea cual sea la sesión de análisis
        # (evita duplicados confusos); otros parámetros se conservan (historial).
        from sqlalchemy import delete

        previous_ids: list[str] = []
        for row in db.scalars(
            select(ShortCandidate).where(
                ShortCandidate.episode_id == episode_id,
                ShortCandidate.duration_preset
                == str(config_settings.get("duration_preset") or "estandar"),
            )
        ).all():
            previous_config = db.scalar(
                select(ShortClipConfig).where(ShortClipConfig.candidate_id == row.id)
            )
            if previous_config is not None and abs(previous_config.target_seconds - target_seconds) < 0.01:
                previous_ids.append(row.id)
        stale_dirs: list[Path] = []
        for previous_id in previous_ids:
            db.execute(delete(ShortSceneLink).where(ShortSceneLink.candidate_id == previous_id))
            db.execute(delete(ShortCutPoint).where(ShortCutPoint.candidate_id == previous_id))
            db.execute(delete(ShortClipConfig).where(ShortClipConfig.candidate_id == previous_id))
            db.execute(delete(ShortSubtitle).where(ShortSubtitle.candidate_id == previous_id))
            db.execute(delete(ShortReframe).where(ShortReframe.candidate_id == previous_id))
            db.execute(delete(ShortRender).where(ShortRender.candidate_id == previous_id))
            db.execute(delete(ShortExport).where(ShortExport.candidate_id == previous_id))
            db.execute(delete(ShortCandidate).where(ShortCandidate.id == previous_id))
            stale_dirs.append(settings.shorts_dir / previous_id)
        db.commit()
        for stale_dir in stale_dirs:
            import shutil

            shutil.rmtree(stale_dir, ignore_errors=True)
        for order, draft in enumerate(drafts, start=1):
            candidate_id = new_uuid()
            directory = _candidate_dir(settings, candidate_id)
            candidate = ShortCandidate(
                id=candidate_id,
                episode_id=episode_id,
                session_id=data["session_id"],
                title=f"Candidato {order}: {_category_label(draft)}",
                start_seconds=draft.start,
                end_seconds=draft.end,
                duration_seconds=draft.duration,
                score=draft.score,
                score_breakdown_json=draft.breakdown,
                heuristic_score=draft.score,
                llm_review_json=_llm_entry(draft, drafts, llm_review),
                status="candidate",
                duration_preset=str(config_settings.get("duration_preset") or "estandar"),
                category_summary_json=_category_summary(draft),
            )
            db.add(candidate)
            for position, scene in enumerate(draft.scenes):
                db.add(
                    ShortSceneLink(
                        candidate_id=candidate_id,
                        scene_id=scene.id,
                        position=position,
                        contribution=round(scene.combined_score, 3),
                    )
                )
            db.add(
                ShortCutPoint(
                    candidate_id=candidate_id,
                    kind="start",
                    seconds=draft.cut_start.seconds,
                    original_seconds=draft.cut_start.original,
                    confidence=draft.cut_start.confidence,
                    reason=draft.cut_start.reason,
                )
            )
            db.add(
                ShortCutPoint(
                    candidate_id=candidate_id,
                    kind="end",
                    seconds=draft.cut_end.seconds,
                    original_seconds=draft.cut_end.original,
                    confidence=draft.cut_end.confidence,
                    reason=draft.cut_end.reason,
                )
            )
            db.add(
                ShortClipConfig(
                    id=new_uuid(),
                    candidate_id=candidate_id,
                    duration_preset=str(config_settings.get("duration_preset") or "estandar"),
                    target_seconds=target_seconds,
                    min_seconds=min_seconds,
                    max_seconds=max_seconds,
                    fps=None,
                    options_json={"order": order, "use_llm": use_llm},
                )
            )
            _persist_subtitles(
                db=db,
                candidate_id=candidate_id,
                directory=directory,
                transcript=data["transcript"],
                clip_start=draft.start,
                clip_end=draft.end,
                language=language,
                language_probability=language_probability,
                style=SubtitleStyle(),
            )
            _persist_reframe(
                db=db,
                candidate_id=candidate_id,
                draft=draft,
                episode_width=episode.width or 0,
                episode_height=episode.height or 0,
                motion_timestamps=data["motion_timestamps"],
                motion_values=data["motion_values"],
            )
        db.commit()

    seconds = round(time.monotonic() - started, 1)
    ctx.report(100, f"{len(drafts)} candidatos construidos en {seconds} s (LLM: {llm_review['status'] if llm_review else 'desactivado'}).")


def _category_label(draft: CandidateDraft) -> str:
    counts: dict[str, int] = {}
    for scene in draft.scenes:
        for category in scene.top_categories[:2]:
            counts[category] = counts.get(category, 0) + 1
    if not counts:
        return "momento destacado"
    top_id = max(counts.items(), key=lambda item: item[1])[0]
    from app.analysis.prompts import get_category

    category = get_category(top_id)
    return category.label_es if category else top_id


def _category_summary(draft: CandidateDraft) -> dict:
    categories: dict[str, int] = {}
    characters: dict[str, int] = {}
    for scene in draft.scenes:
        for category in scene.top_categories[:3]:
            categories[category] = categories.get(category, 0) + 1
        for character in scene.top_characters[:3]:
            characters[character] = characters.get(character, 0) + 1
    return {
        "categories": sorted(categories.items(), key=lambda item: item[1], reverse=True)[:5],
        "characters": sorted(characters.items(), key=lambda item: item[1], reverse=True)[:5],
    }


def _llm_entry(draft: CandidateDraft, drafts: list[CandidateDraft], review: dict | None) -> dict | None:
    if not review or review.get("status") != "ok":
        return review
    try:
        index = drafts.index(draft)
    except ValueError:
        return None
    for entry in review.get("review") or []:
        if entry.get("index") == index:
            return {
                "status": "ok",
                "model": review.get("model"),
                "rank": entry.get("rank"),
                "reason": entry.get("reason"),
                "start_adjust": entry.get("start_adjust"),
                "end_adjust": entry.get("end_adjust"),
                "notes": review.get("notes"),
            }
    return {"status": "ok", "model": review.get("model"), "rank": None, "reason": None}


# ---------------------------------------------------------------- subtítulos


def _persist_subtitles(
    *,
    db,
    candidate_id: str,
    directory: Path,
    transcript: list[dict],
    clip_start: float,
    clip_end: float,
    language: str | None,
    language_probability: float | None,
    style: SubtitleStyle,
) -> ShortSubtitle:
    cues = collect_cues_for_window(transcript, clip_start, clip_end, language=language)
    cues = normalize_cues(cues, max_chars=style.max_chars_per_line)
    available = bool(cues)
    srt_path = ass_path = vtt_path = None
    if available:
        srt_file = directory / "subtitles.srt"
        ass_file = directory / "subtitles.ass"
        vtt_file = directory / "subtitles.vtt"
        srt_file.write_text(render_srt(cues), encoding="utf-8")
        ass_file.write_text(render_ass(cues, style), encoding="utf-8")
        vtt_file.write_text(render_vtt(cues), encoding="utf-8")
        srt_path, ass_path, vtt_path = str(srt_file), str(ass_file), str(vtt_file)
    record = ShortSubtitle(
        id=new_uuid(),
        candidate_id=candidate_id,
        language=language,
        language_probability=language_probability,
        is_original_language=True,
        translated=False,
        available=available,
        enabled=available,
        burned_in=available,
        low_confidence_count=sum(1 for cue in cues if cue.low_confidence),
        cues_json={"cues": [cue.__dict__ | {"fragments": cue.fragments} for cue in cues[:400]]}
        if available
        else None,
        style_json={
            "font_name": style.font_name,
            "font_size": style.font_size,
            "bold": style.bold,
            "primary_colour": style.primary_colour,
            "outline_colour": style.outline_colour,
            "back_colour": style.back_colour,
            "outline": style.outline,
            "shadow": style.shadow,
            "border_style": style.border_style,
            "alignment": style.alignment,
            "margin_v": style.margin_v,
            "margin_h": style.margin_h,
            "max_chars_per_line": style.max_chars_per_line,
            "max_lines": style.max_lines,
        },
        srt_path=srt_path,
        ass_path=ass_path,
        vtt_path=vtt_path,
    )
    db.add(record)
    return record


# ------------------------------------------------------------------ reframe


def _persist_reframe(
    *,
    db,
    candidate_id: str,
    draft: CandidateDraft,
    episode_width: int,
    episode_height: int,
    motion_timestamps: list[float],
    motion_values: list[float],
) -> ShortReframe:
    src_w = episode_width or 640
    src_h = episode_height or 360
    smart = motion_center_of_mass(
        list(zip(motion_timestamps, motion_values, strict=False)),
        draft.start,
        draft.end,
    )
    mode = "smart" if smart is not None else "center"
    plan = compute_plan(src_w, src_h, mode=mode, smart_center=smart)
    record = ShortReframe(
        id=new_uuid(),
        candidate_id=candidate_id,
        mode=mode,
        x_offset=0.0,
        y_offset=0.0,
        smart_center=round(smart, 4) if smart is not None else None,
        blur_background=False,
        src_width=src_w,
        src_height=src_h,
        plan_json=plan.to_dict(),
    )
    db.add(record)
    return record


# ============================================================ render preview


def _load_candidate_bundle(ctx: JobContext, candidate_id: str) -> dict:
    with ctx.session_factory() as db:
        candidate = db.get(ShortCandidate, candidate_id)
        if candidate is None:
            raise AppError(404, "short_not_found", "El Short solicitado no existe.")
        episode = db.get(Episode, candidate.episode_id)
        if episode is None:
            raise AppError(404, "episode_not_found", "El episodio del Short no existe.")
        config = db.get(ShortClipConfig, candidate_id)
        subtitle = db.scalar(select(ShortSubtitle).where(ShortSubtitle.candidate_id == candidate_id))
        reframe = db.scalar(select(ShortReframe).where(ShortReframe.candidate_id == candidate_id))
        return {
            "candidate": candidate,
            "episode": episode,
            "config": config,
            "subtitle": subtitle,
            "reframe": reframe,
        }


def _build_render_request(
    settings: Settings,
    bundle: dict,
    *,
    kind: str,
) -> tuple[Any, Any]:
    """Construye RenderRequest desde la configuración persistida."""
    from app.shorts.render import RenderRequest

    candidate = bundle["candidate"]
    episode = bundle["episode"]
    reframe = bundle["reframe"]
    subtitle = bundle["subtitle"]
    config = bundle["config"]
    width = settings_preview_width(kind, config)
    height = settings_preview_height(kind, config)
    plan = compute_plan(
        reframe.src_width or episode.width or 640,
        reframe.src_height or episode.height or 360,
        dst_width=width,
        dst_height=height,
        mode=reframe.mode,
        x_offset=reframe.x_offset,
        y_offset=reframe.y_offset,
        smart_center=reframe.smart_center,
    )
    subtitles_path: Path | None = None
    if subtitle and subtitle.available and subtitle.enabled and subtitle.burned_in and subtitle.ass_path:
        ass_file = Path(subtitle.ass_path)
        subtitles_path = ass_file if ass_file.is_file() else None
    fps = config.fps if config else None
    request = RenderRequest(
        source_path=Path(episode.original_path),
        output_path=_candidate_dir(settings, candidate.id) / ("export.mp4" if kind == "export" else "preview.mp4"),
        start_seconds=candidate.start_seconds,
        duration_seconds=candidate.duration_seconds,
        plan=plan,
        kind=kind,
        fps=fps,
        subtitles_path=subtitles_path,
        use_nvenc=bool(getattr(settings, "enable_nvenc", False)),
        source_has_audio=bool(episode.has_audio),
        source_audio_codec=episode.audio_codec,
    )
    return request, plan


def settings_preview_width(kind: str, config: ShortClipConfig | None) -> int:
    if kind == "export":
        return EXPORT_WIDTH
    options = (config.options_json or {}) if config else {}
    return int(options.get("preview_width") or PREVIEW_WIDTH)


def settings_preview_height(kind: str, config: ShortClipConfig | None) -> int:
    if kind == "export":
        return EXPORT_HEIGHT
    options = (config.options_json or {}) if config else {}
    return int(options.get("preview_height") or PREVIEW_HEIGHT)


async def run_preview_render(ctx: JobContext) -> None:
    """Trabajo render_short_preview."""
    import asyncio

    await asyncio.to_thread(_run_render_sync, ctx, "preview")


async def run_export_render(ctx: JobContext) -> None:
    """Trabajo export_short."""
    import asyncio

    await asyncio.to_thread(_run_render_sync, ctx, "export")


def _run_render_sync(ctx: JobContext, kind: str) -> None:
    settings: Settings = ctx.settings
    candidate_id = str(ctx.payload.get("candidate_id") or "")
    bundle = _load_candidate_bundle(ctx, candidate_id)
    candidate = bundle["candidate"]
    request, plan = _build_render_request(settings, bundle, kind=kind)

    with ctx.session_factory() as db:
        render = ShortRender(
            id=new_uuid(),
            candidate_id=candidate_id,
            task_id=ctx.task_id,
            kind=kind,
            status="running",
            started_at=utcnow(),
            width=request.plan.dst_width,
            height=request.plan.dst_height,
            duration_seconds=candidate.duration_seconds,
        )
        db.add(render)
        candidate.status = "preview_pending" if kind == "preview" else candidate.status
        db.commit()
        render_id = render.id

    ctx.report(3, f"Preparando render {kind} {request.plan.dst_width}×{request.plan.dst_height}…")

    def on_progress(percent: float, seconds_rendered: float) -> None:
        ctx.report(int(percent), f"Render {kind}: {int(percent)} % ({seconds_rendered:.0f} s procesados)")

    def cancel_check() -> None:
        ctx.check_cancel()

    try:
        metrics = run_render_with_progress(
            settings,
            request,
            total_duration_hint=candidate.duration_seconds,
            on_progress=on_progress,
            cancel_check=cancel_check,
        )
    except JobCanceled:
        with ctx.session_factory() as db:
            render = db.get(ShortRender, render_id)
            if render is not None:
                render.status = "canceled"
                render.error = "Cancelado por el usuario."
                render.finished_at = utcnow()
                candidate = db.get(ShortCandidate, candidate_id)
                if candidate is not None and kind == "preview":
                    candidate.status = "candidate"
            db.commit()
        raise
    except RenderError as exc:
        with ctx.session_factory() as db:
            render = db.get(ShortRender, render_id)
            if render is not None:
                render.status = "failed"
                render.error = str(exc)[:1000]
                render.finished_at = utcnow()
            candidate = db.get(ShortCandidate, candidate_id)
            if candidate is not None:
                candidate.status = "error"
                candidate.error_message = str(exc)[:1000]
            db.commit()
        raise AppError(500, "render_failed", str(exc)) from exc

    with ctx.session_factory() as db:
        render = db.get(ShortRender, render_id)
        if render is not None:
            render.status = "completed"
            render.progress = 100
            render.file_path = str(request.output_path)
            render.size_bytes = metrics["output_bytes"]
            render.finished_at = utcnow()
            render.metrics_json = metrics
        candidate = db.get(ShortCandidate, candidate_id)
        if candidate is not None:
            if kind == "preview":
                candidate.status = "preview_ready"
                from app.shorts.render import make_thumbnail_from_video

                try:
                    thumbnail = _candidate_dir(settings, candidate_id) / "thumbnail.jpg"
                    make_thumbnail_from_video(settings, request.output_path, thumbnail)
                    candidate.thumbnail_path = str(thumbnail)
                except RenderError as exc:
                    logger.warning("Miniatura del Short falló: %s", exc)
            else:
                candidate.status = "ready_to_export"
                db.add(
                    ShortExport(
                        id=new_uuid(),
                        candidate_id=candidate_id,
                        render_id=render_id,
                        output_path=str(request.output_path),
                        format="mp4",
                        width=request.plan.dst_width,
                        height=request.plan.dst_height,
                        size_bytes=metrics["output_bytes"],
                        status="completed",
                    )
                )
        db.commit()

    ctx.report(100, f"Render {kind} completado: {request.output_path.name} ({metrics['output_bytes'] / 1e6:.1f} MB en {metrics['wall_seconds']} s)")


# ============================================================== LLM download


async def run_download_llm_model(ctx: JobContext) -> None:
    """Descarga EXPLÍCITA del modelo de Ollama (usuario la pidió desde la UI)."""
    import asyncio

    await asyncio.to_thread(_run_download_llm_sync, ctx)


def _run_download_llm_sync(ctx: JobContext) -> None:
    settings: Settings = ctx.settings
    base_url, model = ollama_client.get_ollama_settings(settings)
    server_ok, server_error = ollama_client.check_server(base_url)
    if not server_ok:
        raise AppError(503, "ollama_unavailable", server_error or "Ollama no está disponible.")

    def progress(done: int, total: int) -> None:
        if total:
            ctx.report(
                min(99, 2 + int(96 * done / total)),
                f"Descargando {model}: {done / 1e6:.0f} / {total / 1e6:.0f} MB",
            )

    ctx.report(2, f"Descargando {model} (con verificación de espacio en disco)…")
    try:
        result = ollama_client.pull_model(base_url, model, on_progress=progress)
    except ollama_client.OllamaError as exc:
        raise AppError(502, "ollama_pull_failed", str(exc)) from exc
    ctx.report(100, f"Modelo {model} disponible en Ollama ({result.get('size_bytes', 0) / 1e6:.0f} MB).")


# ------------------------------------------------------------------ utilidades


def format_timestamp(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%H:%M:%S") if ts < 86400 else ""
