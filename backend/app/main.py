"""Fábrica de la aplicación FastAPI de AniVerse.

Seguridad local:
- Se escucha en 127.0.0.1 (ver run.py). Solo con ANIVERSE_LAN_TOKEN se admite
  a otros equipos, con código y permisos mínimos (ver core/mobile.py).
- CORS restringido a los orígenes configurados (frontend Vite en desarrollo).
- Token opcional (ANIVERSE_API_TOKEN) para todas las rutas /api.
- Sin telemetría, sin servicios externos.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import api_router
from app.api.routes.mobile import page_router
from app.api.routes.models import DOWNLOAD_JOB_TYPE
from app.analysis.pipeline import JOB_TYPE as ANALYZE_JOB_TYPE, run_analysis_job
from app.config import APP_NAME, APP_VERSION, Settings, get_settings
from app.core.errors import install_exception_handlers
from app.core.mobile import LanAccessMiddleware
from app.db.database import create_engine_for, init_db, make_session_factory
from app.logging_config import configure_logging
from app.services.import_service import JOB_TYPE, run_import_job
from app.services.library_service import recover_interrupted_work
from app.services.task_manager import TaskManager, fail_orphaned_tasks
from app.shorts.auto import AUTO_JOB_TYPE, run_auto_shorts
from app.shorts.service import (
    BUILD_JOB_TYPE,
    DOWNLOAD_LLM_JOB_TYPE,
    EXPORT_JOB_TYPE,
    PREVIEW_JOB_TYPE,
    default_shorts_config,
    run_build_shorts,
    run_download_llm_model,
    run_export_render,
    run_preview_render,
)

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Arranque/apagado: DB, registro de trabajos, worker y limpieza."""
    settings: Settings = app.state.settings
    settings.ensure_dirs()
    init_db(app.state.engine)

    # Configuración por defecto del análisis (Fase 3) — idempotente.
    from app.services import model_manager

    with app.state.session_factory() as db:
        model_manager.ensure_defaults(db)
        default_shorts_config(db)

    orphans = fail_orphaned_tasks(app.state.session_factory)
    recover_interrupted_work(app.state.session_factory)
    if orphans:
        logger.warning("Tareas huérfanas de un proceso anterior marcadas como fallidas: %d", orphans)

    app.state.task_manager.register_job_type(JOB_TYPE, run_import_job)
    app.state.task_manager.register_job_type(ANALYZE_JOB_TYPE, run_analysis_job)
    app.state.task_manager.register_job_type(BUILD_JOB_TYPE, run_build_shorts)
    app.state.task_manager.register_job_type(PREVIEW_JOB_TYPE, run_preview_render)
    app.state.task_manager.register_job_type(EXPORT_JOB_TYPE, run_export_render)
    app.state.task_manager.register_job_type(AUTO_JOB_TYPE, run_auto_shorts)
    app.state.task_manager.register_job_type(DOWNLOAD_LLM_JOB_TYPE, run_download_llm_model)

    async def run_download_model_job(context):
        """Descarga verificada de modelos (hilo, con progreso thread-safe)."""
        import asyncio

        from app.core.errors import AppError
        from app.services import model_manager as mm

        name = str(context.payload.get("name") or "")
        mm.get_spec(name)

        def progress(done: int, total: int | None) -> None:
            if total:
                context.report(
                    min(99, 5 + int(90 * done / total)),
                    f"Descargando {name}: {done / 1e6:.0f} / {total / 1e6:.0f} MB",
                )

        try:
            result = await asyncio.to_thread(
                mm.download_model, context.settings, name, progress=progress
            )
        except AppError as exc:
            with context.session_factory() as db:
                mm.upsert_registry(db, name, None, status="error", error=exc.message)
            raise
        with context.session_factory() as db:
            mm.upsert_registry(db, name, result, status="ready")
        context.report(
            100, f"Modelo {name} listo ({(result.get('size_bytes') or 0) / 1e6:.0f} MB)"
        )

    app.state.task_manager.register_job_type(DOWNLOAD_JOB_TYPE, run_download_model_job)
    await app.state.task_manager.start()
    logger.info(
        "%s v%s listo | datos: %s | puerto: %d",
        APP_NAME,
        APP_VERSION,
        settings.data_dir,
        settings.port,
    )
    try:
        yield
    finally:
        await app.state.task_manager.stop()
        app.state.engine.dispose()
        logger.info("Backend AniVerse detenido")


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings)

    app = FastAPI(title=APP_NAME, version=APP_VERSION, lifespan=lifespan)
    app.state.settings = settings
    app.state.engine = create_engine_for(settings.db_path)
    app.state.session_factory = make_session_factory(app.state.engine)
    app.state.task_manager = TaskManager(
        session_factory=app.state.session_factory, settings=settings
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origin_list,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    if settings.lan_token:
        app.add_middleware(LanAccessMiddleware, token=settings.lan_token)

    install_exception_handlers(app)
    app.include_router(api_router)
    app.include_router(page_router)

    @app.get("/api/health")
    def health() -> dict:
        """Latido simple (sin token) para que Electron espere al backend."""
        return {"status": "ok", "app": APP_NAME, "version": APP_VERSION}

    return app
