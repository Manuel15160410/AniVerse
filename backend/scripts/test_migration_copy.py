"""Prueba la migración 0003 sobre una COPIA de la base real (Fase 4).

Verifica: backup creado, tablas nuevas presentes, registros previos intactos
(episodios, escenas, sesiones) y esquema versionado. Uso desechable/manual.
"""
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT / "backend"))

from app.db.database import create_engine_for, init_db  # noqa: E402
from app.db import models as m  # noqa: E402

SOURCE = PROJECT / "data" / "aniverse.db"
TMP = Path(tempfile.mkdtemp(prefix="aniverse-mig-test-"))
COPY = TMP / "aniverse.db"
shutil.copyfile(SOURCE, COPY)

before_counts = {}
with sqlite3.connect(str(COPY)) as conn:
    for table in ("episodes", "scenes", "analysis_sessions", "transcript_segments", "projects"):
        before_counts[table] = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
print("ANTES:", before_counts)

engine = create_engine_for(COPY)
applied = init_db(engine)
print("MIGRACIONES APLICADAS:", applied)

with sqlite3.connect(str(COPY)) as conn:
    after_counts = {}
    for table in ("episodes", "scenes", "analysis_sessions", "transcript_segments", "projects"):
        after_counts[table] = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    new_tables = [
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'short%' ORDER BY name"
        )
    ]
    versions = [row[0] for row in conn.execute("SELECT version FROM schema_migrations ORDER BY version")]

print("DESPUÉS:", after_counts)
print("TABLAS NUEVAS:", new_tables)
print("VERSIONES:", versions)

assert before_counts == after_counts, "¡Se perdieron registros!"
expected = {
    "short_candidates", "short_clip_configs", "short_cut_points", "short_exports",
    "short_reframes", "short_renders", "short_scenes", "short_subtitles", "shorts_config",
}
assert expected.issubset(set(new_tables)), f"Faltan tablas: {expected - set(new_tables)}"
assert "0003" in versions

# CRUD básico sobre las tablas nuevas (con ORM real).
from sqlalchemy.orm import Session  # noqa: E402
from app.db.models import ShortCandidate, new_uuid  # noqa: E402

with Session(engine) as session:
    candidate = ShortCandidate(
        id=new_uuid(),
        episode_id="test-episode",
        session_id="test-session",
        title="Prueba",
        start_seconds=10.0,
        end_seconds=70.0,
        duration_seconds=60.0,
        score=77.5,
        status="candidate",
    )
    session.add(candidate)
    session.commit()
    loaded = session.get(ShortCandidate, candidate.id)
    assert loaded is not None and abs(loaded.score - 77.5) < 0.01

# Limpieza: la copia se elimina; la base real NO fue tocada.
engine.dispose()
shutil.rmtree(TMP, ignore_errors=True)
print("OK: migración 0003 verificada en copia; base real intacta.")
