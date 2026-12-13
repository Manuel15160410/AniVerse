"""Motor SQLite y fábrica de sesiones.

Decisiones clave:
- ``WAL`` + ``busy_timeout``: la app local tiene un escritor (worker de tareas)
  y varios lectores (rutas API); WAL evita bloqueos y mejora la concurrencia.
- ``check_same_thread=False``: las rutas sync de FastAPI corren en el
  threadpool; SQLAlchemy gestiona las conexiones por sesión.
- ``expire_on_commit=False``: los objetos siguen utilizables tras ``commit``
  (necesario para serializar sin reconsultas).
"""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


class Base(DeclarativeBase):
    """Base declarativa común para todos los modelos."""


def create_engine_for(db_path: Path) -> Engine:
    """Crea el motor de SQLite para la ruta dada (crea el directorio si falta)."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    url = f"sqlite:///{db_path.as_posix()}"
    engine = create_engine(
        url,
        connect_args={"check_same_thread": False, "timeout": 30},
        pool_pre_ping=True,
        future=True,
    )

    @event.listens_for(engine, "connect")
    def _configure_sqlite(dbapi_connection, _connection_record) -> None:  # noqa: ANN001
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA busy_timeout=30000")
            cursor.execute("PRAGMA synchronous=NORMAL")
        finally:
            cursor.close()

    return engine


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Fábrica de sesiones con la política descrita arriba."""
    return sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
        future=True,
        class_=Session,
    )


def init_db(engine: Engine) -> list[str]:
    """Asegura el esquema completo aplicando migraciones versionadas.

    Una base de la Fase 2 existente recibe las tablas de la Fase 3 sin perder
    datos; una base nueva nace completa. Ver ``app/db/migrations.py``.
    Devuelve las migraciones aplicadas en esta llamada.
    """
    from app.db.migrations import ensure_schema

    applied = ensure_schema(engine)
    for entry in applied:
        print(f"[migraciones] aplicada: {entry}")
    return applied

