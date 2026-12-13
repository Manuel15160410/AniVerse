"""Dependencias compartidas de las rutas FastAPI."""

from __future__ import annotations

from collections.abc import Generator
from typing import TYPE_CHECKING

from fastapi import Request
from sqlalchemy.orm import Session

from app.core.errors import AppError

if TYPE_CHECKING:  # pragma: no cover
    from app.services.task_manager import TaskManager


def get_db(request: Request) -> Generator[Session, None, None]:
    """Sesión de base de datos ligada al ciclo de vida de la petición."""
    session_factory = request.app.state.session_factory
    session = session_factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_task_manager(request: Request) -> "TaskManager":
    """Gestor de tareas en segundo plano asociado a la app activa."""
    return request.app.state.task_manager


def require_token(request: Request) -> None:
    """Token opcional: solo se exige si ANIVERSE_API_TOKEN está definido.

    Por defecto (sin token) la API se protege exclusivamente por enlace al
    host local (127.0.0.1), que es el modelo de la app de escritorio.
    """
    settings = request.app.state.settings
    expected = settings.api_token
    if not expected:
        return
    header = request.headers.get("Authorization", "")
    if not header.startswith("Bearer ") or header[len("Bearer ") :] != expected:
        raise AppError(401, "unauthorized", "Token de API requerido o inválido.")
