"""Gestión de proyectos (agrupan episodios de la biblioteca)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.config import Settings
from app.core.errors import AppError
from app.db.models import Episode, Project
from app.schemas import ProjectCreate, ProjectPage, ProjectRead, ProjectUpdate

router = APIRouter(prefix="/projects", tags=["projects"])


def _get_project_or_404(db: Session, project_id: str) -> Project:
    project = db.get(Project, project_id)
    if project is None:
        raise AppError(404, "project_not_found", "El proyecto solicitado no existe.")
    return project


@router.get("", response_model=ProjectPage)
def list_projects(
    request: Request,
    db: Session = Depends(get_db),
    limit: int = 50,
    offset: int = 0,
) -> ProjectPage:
    """Lista paginada de proyectos con el número de episodios de cada uno."""
    settings: Settings = request.app.state.settings
    limit = max(1, min(limit, settings.max_page_size))
    offset = max(0, offset)

    total = int(db.scalar(select(func.count()).select_from(Project)) or 0)
    rows = db.execute(
        select(Project, func.count(Episode.id))
        .outerjoin(Episode, Episode.project_id == Project.id)
        .group_by(Project.id)
        .order_by(Project.created_at.desc(), Project.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()

    items: list[ProjectRead] = []
    for project, episode_count in rows:
        item = ProjectRead.model_validate(project)
        item.episode_count = int(episode_count or 0)
        items.append(item)
    return ProjectPage(items=items, total=total)


@router.post("", response_model=ProjectRead, status_code=201)
def create_project(payload: ProjectCreate, db: Session = Depends(get_db)) -> ProjectRead:
    project = Project(name=payload.name.strip(), description=payload.description)
    db.add(project)
    db.commit()
    return ProjectRead.model_validate(project)


@router.get("/{project_id}", response_model=ProjectRead)
def get_project(project_id: str, db: Session = Depends(get_db)) -> ProjectRead:
    project = _get_project_or_404(db, project_id)
    item = ProjectRead.model_validate(project)
    item.episode_count = int(
        db.scalar(select(func.count()).select_from(Episode).where(Episode.project_id == project.id))
        or 0
    )
    return item


@router.patch("/{project_id}", response_model=ProjectRead)
def update_project(
    project_id: str,
    payload: ProjectUpdate,
    db: Session = Depends(get_db),
) -> ProjectRead:
    project = _get_project_or_404(db, project_id)
    if payload.name is not None:
        project.name = payload.name.strip()
    if payload.description is not None:
        project.description = payload.description
    db.commit()
    item = ProjectRead.model_validate(project)
    item.episode_count = int(
        db.scalar(select(func.count()).select_from(Episode).where(Episode.project_id == project.id))
        or 0
    )
    return item


@router.delete("/{project_id}", status_code=204)
def delete_project(project_id: str, db: Session = Depends(get_db)) -> Response:
    """Elimina el proyecto; los episodios se conservan en la biblioteca."""
    project = _get_project_or_404(db, project_id)
    db.execute(
        update(Episode).where(Episode.project_id == project.id).values(project_id=None)
    )
    db.delete(project)
    db.commit()
    return Response(status_code=204)
