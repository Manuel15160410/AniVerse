"""Pipeline de análisis de anime (Fase 3): orquestación secuencial.

Etapas (cada modelo se carga, se usa y SE LIBERA; nunca dos en VRAM):

  3%   preparación (episodio, configuración, sesión)
  8%   audio: RMS/onsets en streaming (RAM constante)
  14%  VAD Silero: segmentos con voz
  22%  escenas: TransNetV2 ONNX (DML) → respaldo PySceneDetect (CPU)
  38%  fotogramas visión + movimiento OpenCV
  46%  WD14 (etiquetas visuales)
  64%  SigLIP (señales semánticas relativas)
  82%  faster-whisper (transcripción local, CPU int8)
  94%  fusión multimodal + puntuación explicable + persistencia
  100% completado

Degradación controlada y HONESTA: si un modelo no está descargado o falla,
la etapa se omite con una advertencia registrada (signal=0) y el análisis
termina con las señales restantes — nunca se simulan resultados.
"""

from __future__ import annotations

import logging
import shutil
import time
from pathlib import Path
from typing import Any

from sqlalchemy import select

from app.analysis import frames as frames_mod
from app.analysis.audio_features import compute_audio_series
from app.analysis.asr import WhisperASR
from app.analysis.glossary import build_glossary, read_media_hints
from app.analysis.fusion import fuse_scenes
from app.analysis.motion import compute_motion_series
from app.analysis.scenes import build_scenes
from app.analysis.scenes.pyscene import detect_cut_timestamps_pyscenedetect
from app.analysis.scenes.transnet import TransNetV2Detector
from app.analysis.vad import SileroVAD
from app.analysis.vision.siglip import SiglipScorer
from app.analysis.vision.wd14 import WD14Tagger
from app.analysis.vram import ResourceMonitor, release_model
from app.config import Settings
from app.core.errors import AppError
from app.db.models import (
    AnalysisConfig,
    AnalysisSession,
    AudioSegment,
    Episode,
    FrameSample,
    MotionSample,
    Scene,
    SceneTag,
    TranscriptSegment,
    utcnow,
)
from app.services.model_manager import LEGACY_WHISPER_MODEL, WHISPER_MODEL, model_dir
from app.services.task_manager import JobCanceled, JobContext

logger = logging.getLogger(__name__)

JOB_TYPE = "analyze_episode"

#: Sube cuando cambia el significado de las señales. La 3 corrige la entrada de
#: WD14, SigLIP y Silero: los análisis anteriores no reconocían nada.
ANALYSIS_VERSION = 4


def is_current_analysis(session: AnalysisSession) -> bool:
    return (session.model_versions_json or {}).get("pipeline") == ANALYSIS_VERSION


def _pick_frames_for_scene(
    scene_index: int,
    scenes: list[tuple[float, float]],
    frame_timestamps: list[float],
    frames_per_scene: int,
) -> list[int]:
    """Índices de fotogramas de una escena, distribuidos uniformemente."""
    start, end = scenes[scene_index]
    inside = [
        index for index, ts in enumerate(frame_timestamps) if start <= ts < end
    ]
    if not inside:
        return []
    if len(inside) <= frames_per_scene:
        return inside
    step = len(inside) / frames_per_scene
    return [inside[int(step * offset)] for offset in range(frames_per_scene)]


def _copy_representative_frame(
    frame_paths: list[Path],
    frame_ts: list[float],
    representative_ts: float,
    destination: Path,
) -> str | None:
    if not frame_paths:
        return None
    best_index = min(
        range(len(frame_ts)), key=lambda index: abs(frame_ts[index] - representative_ts)
    )
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(frame_paths[best_index], destination)
        return str(destination)
    except OSError:  # pragma: no cover
        return None


def _load_config(ctx: JobContext, options: dict[str, Any]) -> dict[str, Any]:
    """Config por defecto (AnalysisConfig) + overrides de la solicitud."""
    with ctx.session_factory() as db:
        config = db.scalar(
            select(AnalysisConfig).where(AnalysisConfig.is_default.is_(True))
        )
        thresholds = dict(config.thresholds_json) if config else {}
        weights = dict(config.weights_json) if config else {}
        defaults = dict(config.options_json) if config else {}
    thresholds.update(options.get("thresholds") or {})
    weights.update(options.get("weights") or {})
    defaults.update(options)
    from app.analysis.scoring import validate_weights

    return {
        "thresholds": thresholds,
        "weights": validate_weights(weights),
        "options": defaults,
    }


def _mark_session(
    ctx: JobContext,
    session_id: str,
    *,
    progress: int | None = None,
    stage: str | None = None,
    message: str | None = None,
    error: str | None = None,
    status: str | None = None,
    **extra: Any,
) -> None:
    with ctx.session_factory() as db:
        session = db.get(AnalysisSession, session_id)
        if session is None:
            return
        if progress is not None:
            session.progress = max(session.progress, progress)
        if stage is not None:
            session.stage = stage
        if message is not None:
            session.message = message
        if error is not None:
            session.error = error
        if status is not None:
            session.status = status
        for key, value in extra.items():
            setattr(session, key, value)
        if status in ("completed", "failed", "canceled"):
            session.finished_at = utcnow()
        db.commit()


def _persist_segments_bulk(ctx: JobContext, rows: list[Any]) -> None:
    if not rows:
        return
    with ctx.session_factory() as db:
        db.add_all(rows)
        db.commit()


def run_analysis_pipeline(ctx: JobContext) -> None:
    """Ejecuta el análisis completo (corre en hilo de trabajo; ver run_analysis_job)."""
    settings: Settings = ctx.settings
    episode_id = str(ctx.payload.get("episode_id") or "")
    options = dict(ctx.payload.get("options") or {})

    started = time.monotonic()
    monitor = ResourceMonitor()
    timings: dict[str, Any] = {}
    stage_resources: list[Any] = []
    model_versions: dict[str, Any] = {"pipeline": ANALYSIS_VERSION}
    warnings: list[str] = []
    session_id: str | None = None

    def timed(name: str, function, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003
        started_stage = time.monotonic()
        try:
            return function(*args, **kwargs)
        finally:
            timings[name] = round(time.monotonic() - started_stage, 2)

    with ctx.session_factory() as db:
        episode = db.get(Episode, episode_id)
        if episode is None:
            raise AppError(404, "episode_not_found", "El episodio a analizar no existe.")
        if episode.status != "ready":
            raise AppError(
                409, "episode_not_ready", "El episodio aún no está importado (estado: " + episode.status + ")."
            )
        video_path = Path(episode.original_path)
        # La serie puede constar solo en la carpeta («Dragon Ball Z/020.mkv»).
        episode_title = f"{episode.title} {video_path.parent.name} {video_path.stem}"
        duration_hint = float(episode.duration_seconds or 0.0)
        session = AnalysisSession(
            episode_id=episode_id,
            status="running",
            started_at=utcnow(),
            stage="preparación",
            progress=1,
            config_json=options,
        )
        db.add(session)
        db.commit()
        session_id = session.id

    tmp_dir = settings.tmp_dir / str(session_id)
    tmp_dir.mkdir(parents=True, exist_ok=True)

    try:
        # ---------------------------------------------------------- preparación
        ctx.report(3, "Preparando análisis…", )
        _mark_session(ctx, session_id, stage="preparación", progress=3)
        config = timed("config", _load_config, ctx, options)
        thresholds = config["thresholds"]
        weights = config["weights"]
        merged_options = config["options"]
        language = str(merged_options.get("language", "auto"))
        whisper_model_name = str(merged_options.get("whisper_model") or WHISPER_MODEL)
        if whisper_model_name == LEGACY_WHISPER_MODEL:
            whisper_model_name = WHISPER_MODEL  # configuraciones guardadas antes del cambio
        if not (model_dir(settings, whisper_model_name) / "model.bin").is_file():
            whisper_model_name = LEGACY_WHISPER_MODEL
        wd14_threshold = float(thresholds.get("wd14_threshold", 0.35))
        scene_sample_fps = float(thresholds.get("scene_sample_fps", 2.0))
        frames_per_scene = int(thresholds.get("frames_per_scene", 8))
        min_scene = float(thresholds.get("min_scene_seconds", 1.0))
        max_scene = float(thresholds.get("max_scene_seconds", 12.0))

        # ------------------------------------------------------- audio + VAD
        _mark_session(ctx, session_id, stage="audio", progress=8)
        ctx.report(8, "Analizando energía de audio (RMS/onsets)…")
        with monitor.stage("audio_features", "cpu") as resources:
            stage_resources.append(resources)
            audio_series = timed("audio_features", compute_audio_series, settings, video_path)
        if not audio_series.get("has_audio"):
            warnings.append("El episodio no tiene pista de audio legible.")

        ctx.report(14, "Detectando actividad de voz (Silero VAD)…")
        _mark_session(ctx, session_id, stage="vad", progress=14)
        voice_segments: list[tuple[float, float]] = []
        silero_path = model_dir(settings, "silero-vad") / "silero_vad.onnx"
        if not silero_path.is_file():
            # Fallback offline: faster-whisper incluye su propio Silero (v6, MIT).
            import faster_whisper

            vendored = Path(faster_whisper.__file__).parent / "assets" / "silero_vad_v6.onnx"
            if vendored.is_file():
                silero_path = vendored
                model_versions["silero-vad"] = "faster-whisper-vendored-v6"
        if silero_path.is_file():
            with monitor.stage("silero_vad", "cpu") as resources:
                stage_resources.append(resources)
                vad = SileroVAD(silero_path)
                model_versions["silero-vad"] = "onnx"
                from app.analysis.audio_features import iter_pcm

                voice_segments = timed(
                    "silero_vad",
                    lambda: vad.speech_segments(iter_pcm(settings, video_path)),
                )
                release_model(vad.session)
        else:
            warnings.append("Silero VAD no descargado: sin señal de voz (señal a 0).")

        with ctx.session_factory() as db:
            rows = [
                AudioSegment(
                    session_id=session_id, episode_id=episode_id,
                    start_seconds=start, end_seconds=end, kind="voice",
                )
                for start, end in voice_segments
            ]
            # Eventos de intensidad: ventanas RMS por encima del p95.
            series = audio_series.get("rms_series") or []
            if series:
                import numpy as np

                p95 = float(np.percentile(series, 95))
                in_event = False
                event_start = 0.0
                for ts, value in zip(audio_series["rms_timestamps"], series, strict=False):
                    if value >= p95 and not in_event:
                        in_event, event_start = True, ts
                    elif value < p95 and in_event:
                        in_event = False
                        rows.append(
                            AudioSegment(
                                session_id=session_id, episode_id=episode_id,
                                start_seconds=event_start, end_seconds=ts, kind="loud",
                                rms_mean=p95,
                            )
                        )
            db.add_all(rows)
            db.commit()

        # ---------------------------------------------------------- escenas
        _mark_session(ctx, session_id, stage="escenas", progress=22)
        ctx.report(22, "Detectando cortes de escena (TransNetV2)…")
        cuts: list[float] = []
        detector_used = "pyscenedetect"
        transnet_path = model_dir(settings, "transnetv2") / "transnetv2.onnx"
        if transnet_path.is_file():
            try:
                tnet_dir = tmp_dir / "tnet"
                with monitor.stage("transnetv2", "dml-gpu") as resources:
                    stage_resources.append(resources)
                    detector = TransNetV2Detector(transnet_path)
                    model_versions["transnetv2"] = "onnx"
                    timed(
                        "frames_transnet",
                        frames_mod.extract_frames,
                        settings, video_path, tnet_dir,
                        fps=25.0, width=48, height=27, jpeg_quality=2,
                    )

                    def tn_progress(done: int, total: int) -> None:
                        if done % 40 == 0:
                            ctx.report(
                                min(36, 24 + int(10 * done / max(1, total))),
                                f"TransNetV2: ventana {done}/{total}",
                            )

                    cuts = timed(
                        "transnet_inferencia",
                        detector.detect_cut_timestamps,
                        tnet_dir, progress_callback=tn_progress,
                    )
                    release_model(detector.session)
                detector_used = "transnetv2"
            except JobCanceled:
                raise
            except Exception as exc:  # noqa: BLE001 — fallback documentado
                logger.warning("TransNetV2 falló (%s); usando PySceneDetect", exc)
                warnings.append(f"TransNetV2 no disponible ({exc}); se usó PySceneDetect (CPU).")
                cuts = []
        if detector_used != "transnetv2":
            with monitor.stage("pyscenedetect", "cpu") as resources:
                stage_resources.append(resources)
                ctx.report(26, "Detectando cortes con PySceneDetect (CPU)…")
                cuts = timed("pyscenedetect", detect_cut_timestamps_pyscenedetect, video_path)

        # ------------------------------------- fotogramas visión + movimiento
        _mark_session(ctx, session_id, stage="movimiento", progress=38)
        ctx.report(38, "Extrayendo fotogramas y midiendo movimiento (OpenCV)…")
        vision_dir = tmp_dir / "vision"
        with monitor.stage("frames_motion", "cpu") as resources:
            stage_resources.append(resources)
            vision_frames = timed(
                "frames_vision",
                frames_mod.extract_frames,
                settings, video_path, vision_dir,
                fps=scene_sample_fps, width=512,
            )
            vision_ts = frames_mod.frame_timestamps(len(vision_frames), scene_sample_fps)
            motion_values = timed("motion", compute_motion_series, vision_frames)
        duration = duration_hint if duration_hint > 0 else (
            vision_ts[-1] + 1.0 / scene_sample_fps if vision_ts else 0.0
        )
        _persist_segments_bulk(
            ctx,
            [
                MotionSample(session_id=session_id, ts_seconds=round(ts, 3), intensity=round(value, 5))
                for ts, value in zip(vision_ts, motion_values, strict=False)
            ],
        )

        scenes_bounds = timed(
            "segmentación",
            build_scenes,
            cuts, duration,
            min_scene_seconds=min_scene, max_scene_seconds=max_scene,
            motion_timestamps=vision_ts, motion_values=motion_values,
        )
        if not scenes_bounds:
            raise AppError(422, "scenes_empty", "No se pudieron construir escenas para este episodio.")

        # ------------------------------------------------------------- WD14
        _mark_session(ctx, session_id, stage="wd14", progress=46)
        ctx.report(46, "Etiquetando fotogramas (WD14)…")
        wd14_by_scene: dict[int, dict] = {}
        siglip_by_scene: dict[int, dict] = {}
        chosen_indices: list[int] = []
        scene_of_frame: dict[int, int] = {}
        for scene_index in range(len(scenes_bounds)):
            for frame_index in _pick_frames_for_scene(
                scene_index, scenes_bounds, vision_ts, frames_per_scene
            ):
                scene_of_frame[frame_index] = scene_index
                chosen_indices.append(frame_index)
        wd14_results: list[dict] = []
        wd14_dir = model_dir(settings, "wd14-vit-v3")
        if (wd14_dir / "model.onnx").is_file():
            with monitor.stage("wd14", "dml-gpu") as resources:
                stage_resources.append(resources)
                tagger = WD14Tagger(wd14_dir)
                model_versions["wd14-vit-v3"] = "onnx"

                def wd14_progress(done: int, total: int) -> None:
                    ctx.check_cancel()
                    if done % 32 == 0:
                        ctx.report(min(63, 46 + int(16 * done / max(1, total))), f"WD14: {done}/{total} fotogramas")

                wd14_results = timed(
                    "wd14_inferencia",
                    lambda: tagger.tag_frames(
                        [vision_frames[index] for index in chosen_indices],
                        threshold=wd14_threshold,
                        progress_callback=wd14_progress,
                    ),
                )
                release_model(tagger.session)
        else:
            warnings.append("WD14 no descargado: sin etiquetas visuales (señal a 0).")

        # ------------------------------------------------------------ SigLIP
        _mark_session(ctx, session_id, stage="siglip", progress=64)
        ctx.report(64, "Clasificación semántica (SigLIP)…")
        siglip_results: list[dict] = []
        siglip_dir = model_dir(settings, "siglip-base-16-224")
        if (siglip_dir / "vision_model.onnx").is_file():
            with monitor.stage("siglip", "dml-gpu") as resources:
                stage_resources.append(resources)
                scorer = SiglipScorer(siglip_dir)
                model_versions["siglip-base-16-224"] = "onnx"

                def siglip_progress(done: int, total: int) -> None:
                    ctx.check_cancel()
                    if done % 32 == 0:
                        ctx.report(min(80, 64 + int(15 * done / max(1, total))), f"SigLIP: {done}/{total} fotogramas")

                siglip_results = timed(
                    "siglip_inferencia",
                    lambda: scorer.score_frames(
                        [vision_frames[index] for index in chosen_indices],
                        progress_callback=siglip_progress,
                    ),
                )
                release_model(scorer.vision_session, scorer.text_session)
        else:
            warnings.append("SigLIP no descargado: sin señal semántica (señal a 0).")

        # Guardar muestras de fotograma (inferencias individuales revisables).
        with ctx.session_factory() as db:
            for order, frame_index in enumerate(chosen_indices):
                wd14 = wd14_results[order] if order < len(wd14_results) else None
                siglip = siglip_results[order] if order < len(siglip_results) else None
                db.add(
                    FrameSample(
                        session_id=session_id,
                        scene_id=None,  # se liga por sesión+ts (las escenas aún no existen)
                        ts_seconds=round(vision_ts[frame_index], 3),
                        motion=round(motion_values[frame_index], 5),
                        wd14_tags_json=(
                            {"general": wd14["general"], "character": wd14["character"]} if wd14 else None
                        ),
                        siglip_scores_json=(siglip or {}).get("categories"),
                    )
                )
            db.commit()

        # Agregados por escena (etiquetas y categorías).
        from app.analysis.vision.siglip import SiglipScorer as _S  # noqa: PLC0415 (reutiliza estáticos)
        from app.analysis.vision.wd14 import WD14Tagger as _W  # noqa: PLC0415

        frames_per_scene_lists: dict[int, list[dict]] = {}
        for order, frame_index in enumerate(chosen_indices):
            scene_index = scene_of_frame.get(frame_index)
            if scene_index is None:
                continue
            bucket = frames_per_scene_lists.setdefault(scene_index, {"wd14": [], "siglip": []})
            if order < len(wd14_results):
                bucket["wd14"].append(wd14_results[order])
            if order < len(siglip_results):
                bucket["siglip"].append(siglip_results[order])
        for scene_index, bucket in frames_per_scene_lists.items():
            wd14_by_scene[scene_index] = _W.aggregate_scene(bucket["wd14"]) if bucket["wd14"] else {}
            siglip_by_scene[scene_index] = (
                _S.aggregate_scene(bucket["siglip"]) if bucket["siglip"] else {}
            )

        # -------------------------------------------------------------- ASR
        _mark_session(ctx, session_id, stage="transcripción", progress=82)
        ctx.report(82, "Transcribiendo audio (faster-whisper, CPU int8)…")
        transcript: dict[str, Any] = {"language": None, "language_probability": None, "segments": []}
        whisper_dir = model_dir(settings, whisper_model_name)
        if (whisper_dir / "model.bin").is_file():
            with monitor.stage("faster-whisper", "cpu") as resources:
                stage_resources.append(resources)
                asr = WhisperASR(
                    whisper_dir,
                    compute_type=str(merged_options.get("whisper_compute", "int8")),
                )
                model_versions[whisper_model_name] = "ct2"

                def asr_progress(seconds: float, _total: Any) -> None:
                    ctx.check_cancel()
                    ctx.report(
                        min(93, 82 + int(10 * float(seconds) / max(1.0, duration))),
                        f"Transcripción: {int(float(seconds))} s / {int(duration)} s",
                    )

                declared_language, subtitles = read_media_hints(settings, video_path)
                names = build_glossary(episode_title, subtitles)
                spoken_language = language if language != "auto" else declared_language or "auto"
                transcript = timed(
                    "whisper_inferencia",
                    lambda: asr.transcribe(
                        video_path, language=spoken_language, names=names, progress_callback=asr_progress
                    ),
                )
                release_model(asr.pipeline, asr.model)
        else:
            warnings.append(f"{WHISPER_MODEL} no descargado: sin transcripción.")

        _persist_segments_bulk(
            ctx,
            [
                TranscriptSegment(
                    session_id=session_id,
                    episode_id=episode_id,
                    start_seconds=segment["start"],
                    end_seconds=segment["end"],
                    text=segment["text"],
                    words_json=segment.get("words") or None,
                    language=transcript.get("language"),
                    language_probability=transcript.get("language_probability"),
                    avg_logprob=segment.get("avg_logprob"),
                    no_speech_prob=segment.get("no_speech_prob"),
                    is_low_confidence=segment.get("is_low_confidence", False),
                )
                for segment in transcript.get("segments", [])
            ],
        )

        # ---------------------------------------------- fusión + persistencia
        _mark_session(ctx, session_id, stage="fusión", progress=94)
        ctx.report(94, "Fusionando señales y puntuando escenas…")
        drafts = timed(
            "fusion_scoring",
            fuse_scenes,
            scenes=scenes_bounds,
            detector=detector_used,
            motion_timestamps=vision_ts,
            motion_values=motion_values,
            audio_series=audio_series,
            voice_segments=voice_segments,
            transcript=transcript,
            wd14_by_scene=wd14_by_scene,
            siglip_by_scene=siglip_by_scene,
            weights=weights,
        )
        frames_root = settings.data_dir / "frames"
        with ctx.session_factory() as db:
            from app.db.models import new_uuid

            for draft in drafts:
                scene_id = new_uuid()
                frame_path = _copy_representative_frame(
                    vision_frames,
                    vision_ts,
                    draft.representative_ts or draft.start,
                    frames_root / f"{scene_id}.jpg",
                )
                db.add(
                    Scene(
                        id=scene_id,
                        session_id=session_id,
                        episode_id=episode_id,
                        position=draft.position,
                        start_seconds=draft.start,
                        end_seconds=draft.end,
                        duration_seconds=draft.duration,
                        representative_ts=draft.representative_ts,
                        representative_frame_path=frame_path,
                        detector=draft.detector,
                        motion_mean=(draft.raw.get("motion") or {}).get("mean"),
                        motion_peak=(draft.raw.get("motion") or {}).get("peak"),
                        audio_rms_mean=(draft.raw.get("audio") or {}).get("rms_mean"),
                        audio_rms_peak=(draft.raw.get("audio") or {}).get("rms_peak"),
                        voice_ratio=draft.raw.get("voice_ratio"),
                        speech_chars=draft.raw.get("speech_chars") or 0,
                        tags_json=draft.tags,
                        categories_json=draft.categories,
                        transcript_json={"fragments": draft.transcript_fragments},
                        combined_score=draft.combined_score,
                        score_breakdown_json=draft.breakdown,
                    )
                )
                for entry in (draft.tags.get("general") or [])[:12]:
                    db.add(
                        SceneTag(
                            scene_id=scene_id, session_id=session_id, kind="wd14_general",
                            name=entry["tag"], score=entry["mean"], frames_count=entry["frames"],
                        )
                    )
                for entry in (draft.tags.get("character") or [])[:6]:
                    db.add(
                        SceneTag(
                            scene_id=scene_id, session_id=session_id, kind="wd14_character",
                            name=entry["tag"], score=entry["mean"], frames_count=entry["frames"],
                        )
                    )
                for category_id, data in (draft.categories.get("categories") or {}).items():
                    db.add(
                        SceneTag(
                            scene_id=scene_id, session_id=session_id, kind="siglip",
                            name=category_id, score=data.get("mean", 0.0), frames_count=data.get("frames", 0),
                        )
                    )
            db.commit()

        # ---------------------------------------------------------- completar
        analysis_seconds = round(time.monotonic() - started, 1)
        vram_peaks = [r.vram_peak_mb for r in stage_resources if r.vram_peak_mb is not None]
        ram_peaks = [r.ram_peak_mb for r in stage_resources if r.ram_peak_mb is not None]
        vram_peak = max(vram_peaks) if vram_peaks else None
        ram_peak = max(ram_peaks) if ram_peaks else None
        if vram_peak and vram_peak > int(thresholds.get("vram_limit_mb", 6100)):
            warnings.append(
                f"El pico de VRAM medido ({vram_peak:.0f} MB) superó el presupuesto configurado."
            )
        with ctx.session_factory() as db:
            session = db.get(AnalysisSession, session_id)
            if session is not None:
                session.status = "completed"
                session.stage = "completado"
                session.progress = 100
                session.message = f"Análisis completado: {len(drafts)} escenas"
                session.error = None
                session.scene_count = len(drafts)
                session.analysis_seconds = analysis_seconds
                session.vram_peak_mb = int(vram_peak) if vram_peak else None
                session.ram_peak_mb = int(ram_peak) if ram_peak else None
                session.timings_json = {"stages_seconds": timings, "warnings": warnings}
                session.model_versions_json = model_versions
                session.config_json = {**options, "weights": weights}
                session.finished_at = utcnow()
                db.commit()
        ctx.report(100, f"Análisis completado: {len(drafts)} escenas")
    except JobCanceled:
        _mark_session(ctx, session_id, status="canceled", error="Cancelado por el usuario.", message=None)
        raise
    except AppError as exc:
        _mark_session(ctx, session_id, status="failed", error=exc.message, message=None)
        raise
    except Exception as exc:  # noqa: BLE001
        logger.exception("Análisis falló para episodio %s", episode_id)
        _mark_session(ctx, session_id, status="failed", error=f"Error inesperado: {exc}"[:2000], message=None)
        raise
    finally:
        frames_mod.cleanup_dir(tmp_dir)


async def run_analysis_job(ctx: JobContext) -> None:
    """Trabajo registrado en el TaskManager.

    El pipeline es síncrono y pesado (inferencia): corre en un hilo para que
    el bucle de eventos siga sirviendo SSE y la API.
    """
    import asyncio

    await asyncio.to_thread(run_analysis_pipeline, ctx)
