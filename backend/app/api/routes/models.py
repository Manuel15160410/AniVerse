"""Rutas del administrador de modelos locales (Fase 3)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_task_manager
from app.config import Settings
from app.schemas.analysis import ModelInfo, TaskAccepted
from app.services import model_manager
from app.services.task_manager import TaskManager

router = APIRouter(prefix="/models", tags=["models"])

#: Tipo de tarea registrado en el TaskManager para descargas verificadas.
DOWNLOAD_JOB_TYPE = "download_model"


@router.get("", response_model=list[ModelInfo])
def list_models(request: Request, db: Session = Depends(get_db)) -> list[ModelInfo]:
    """Catálogo con estado real en disco (instalado, tamaño, sha256, licencia)."""
    settings: Settings = request.app.state.settings
    return [ModelInfo(**entry) for entry in model_manager.catalog_status(settings, db)]


@router.post("/{name}/download", status_code=202, response_model=TaskAccepted)
async def download_model(
    name: str,
    db: Session = Depends(get_db),
    manager: TaskManager = Depends(get_task_manager),
) -> TaskAccepted:
    """Encola la descarga verificada de un modelo (tamaño previo + SHA-256)."""
    model_manager.get_spec(name)  # 404 si es desconocido
    task = await manager.submit(DOWNLOAD_JOB_TYPE, {"name": name})
    return TaskAccepted(task=task)
