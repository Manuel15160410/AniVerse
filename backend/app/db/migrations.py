"""Migraciones versionadas para SQLite de AniVerse.

Diseño:
- Tabla ``schema_migrations`` (version, name, applied_at) registra lo aplicado.
- Cada migración crea sus tablas con ``create_all(checkfirst=True)`` sobre los
  modelos ORM (fuente única de verdad del DDL) dentro de la lista exacta de
  sus tablas: jamás toca las demás.
- 0001 = estado de la Fase 2 (projects, episodes, tasks, task_events).
- 0002 = Fase 3 (análisis de anime: sesiones, escenas, tags, frames, audio,
  transcripción, movimiento, configuraciones y registro de modelos).
- 0003 = Fase 4 (constructor de Shorts: candidatos, escenas asociadas, puntos
  de corte, configuración, subtítulos, reencuadre, renders, exportaciones).

- 0004 = tiempos por palabra en la transcripción (columna nueva).

Seguridad de datos: ANTES de aplicar cualquier migración pendiente se copia la
base (backup con marca de tiempo) a ``data/backups/`` y se comprueba la
versión del esquema. Las migraciones son aditivas: conservan episodios,
proyectos y análisis previos.

Al arrancar, una base de la Fase 2 existente recibe las tablas nuevas sin
perder datos; una base nueva nace completa.
"""

from __future__ import annotations

import logging
import shutil
import sqlite3
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.db.database import Base
from app.db import models as m

logger = logging.getLogger(__name__)

_MIGRATIONS: list[tuple[str, str, Callable[[Engine], None]]] = []


def _migration(version: str, name: str):
    def _register(fn: Callable[[Engine], None]) -> Callable[[Engine], None]:
        _MIGRATIONS.append((version, name, fn))
        return fn

    return _register


@_migration("0001", "fase2_base")
def _m0001_fase2_base(engine: Engine) -> None:
    Base.metadata.create_all(
        bind=engine,
        tables=[m.Project.__table__, m.Episode.__table__, m.Task.__table__, m.TaskEvent.__table__],
    )


@_migration("0002", "fase3_motor_analisis")
def _m0002_fase3(engine: Engine) -> None:
    Base.metadata.create_all(
        bind=engine,
        tables=[
            m.AnalysisSession.__table__,
            m.Scene.__table__,
            m.SceneTag.__table__,
            m.FrameSample.__table__,
            m.AudioSegment.__table__,
            m.TranscriptSegment.__table__,
            m.MotionSample.__table__,
            m.AnalysisConfig.__table__,
            m.ModelRegistry.__table__,
        ],
    )


@_migration("0003", "fase4_constructor_shorts")
def _m0003_fase4(engine: Engine) -> None:
    Base.metadata.create_all(
        bind=engine,
        tables=[
            m.ShortCandidate.__table__,
            m.ShortSceneLink.__table__,
            m.ShortCutPoint.__table__,
            m.ShortClipConfig.__table__,
            m.ShortSubtitle.__table__,
            m.ShortReframe.__table__,
            m.ShortRender.__table__,
            m.ShortExport.__table__,
            m.ShortsConfig.__table__,
        ],
    )


@_migration("0004", "tiempos_por_palabra")
def _m0004_words(engine: Engine) -> None:
    # Una base nueva ya nace con la columna (0002 usa los modelos actuales).
    with engine.begin() as conn:
        columns = {row[1] for row in conn.execute(text("PRAGMA table_info(transcript_segments)"))}
        if "words_json" not in columns:
            conn.execute(text("ALTER TABLE transcript_segments ADD COLUMN words_json JSON"))


def _backup_before_migration(engine: Engine) -> Path | None:
    """Copia de seguridad de la base antes de migrar (nunca destructiva).

    Usa el API de backup de SQLite (segura con WAL). Devuelve la ruta creada.
    """
    from urllib.parse import unquote

    if not engine.url.drivername.startswith("sqlite"):
        return None
    # ``engine.url.database`` es la ruta YA decodificada (SQLAlchemy codifica
    # los dos puntos de la unidad como %3A en la representación de texto).
    database = unquote(engine.url.database or "")
    if not database:
        return None
    db_path = Path(database)
    if not db_path.is_file():
        return None
    backup_dir = db_path.parent / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    destination = backup_dir / f"pre-migracion-{stamp}.db"
    source_conn = sqlite3.connect(str(db_path))
    try:
        destination_conn = sqlite3.connect(str(destination))
        try:
            source_conn.backup(destination_conn)
        finally:
            destination_conn.close()
    finally:
        source_conn.close()
    logger.info("Backup pre-migración creado: %s", destination)
    return destination


def ensure_schema(engine: Engine) -> list[str]:
    """Aplica las migraciones pendientes y devuelve las versiones aplicadas."""
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE IF NOT EXISTS schema_migrations ("
                "version TEXT PRIMARY KEY, name TEXT NOT NULL, applied_at TEXT NOT NULL)"
            )
        )
        applied = {row[0] for row in conn.execute(text("SELECT version FROM schema_migrations"))}

    pending = [(version, name, runner) for version, name, runner in _MIGRATIONS if version not in applied]
    applied_now: list[str] = []
    if pending:
        # Backup + verificación de versión del esquema ANTES de tocar nada.
        _backup_before_migration(engine)
    for version, name, runner in pending:
        runner(engine)
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO schema_migrations (version, name, applied_at) "
                    "VALUES (:version, :name, :applied_at)"
                ),
                {
                    "version": version,
                    "name": name,
                    "applied_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                },
            )
        applied_now.append(f"{version}:{name}")
    return applied_now
