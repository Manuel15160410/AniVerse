"""Agregador de rutas de la API bajo el prefijo ``/api``."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.deps import require_token
from app.api.routes import analysis, episodes, mobile, models, projects, shorts, system, tasks

api_router = APIRouter(prefix="/api", dependencies=[Depends(require_token)])

api_router.include_router(system.router)
api_router.include_router(projects.router)
api_router.include_router(episodes.router)
api_router.include_router(tasks.router)
api_router.include_router(analysis.router)
api_router.include_router(models.router)
api_router.include_router(shorts.router)
api_router.include_router(mobile.router)
