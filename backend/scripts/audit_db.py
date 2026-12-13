"""Auditoría rápida de la base de datos (ETAPA 1, Fase 4). Uso desechable."""
import sqlite3

conn = sqlite3.connect(r"data\aniverse.db")
conn.row_factory = sqlite3.Row
cur = conn.cursor()

print("TABLES:")
for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"):
    print("  ", r["name"])

print("\nEPISODES:")
for r in cur.execute("SELECT id, title, status, duration_seconds, width, height FROM episodes ORDER BY created_at"):
    print("  ", dict(r))

print("\nANALYSIS SESSIONS (últimas 5):")
for r in cur.execute(
    "SELECT id, episode_id, status, scene_count, analysis_seconds, vram_peak_mb, ram_peak_mb "
    "FROM analysis_sessions ORDER BY created_at DESC LIMIT 5"
):
    print("  ", dict(r))

print("\nESTADÍSTICAS DE DURACIÓN POR SESIÓN:")
rows = list(
    cur.execute(
        "SELECT s.session_id, COUNT(*) n, MIN(s.duration_seconds) mn, "
        "ROUND(AVG(s.duration_seconds),2) av, MAX(s.duration_seconds) mx "
        "FROM scenes s GROUP BY s.session_id ORDER BY MAX(s.created_at) DESC LIMIT 3"
    )
)
for r in rows:
    print("  ", dict(r))

latest = rows[0]["session_id"] if rows else None
if latest:
    print("\nMUESTRA DE ESCENAS (sesión más reciente, primeras 15):")
    for r in cur.execute(
        "SELECT position, ROUND(start_seconds,2) st, ROUND(end_seconds,2) en, "
        "ROUND(duration_seconds,2) dur, ROUND(combined_score,1) score "
        "FROM scenes WHERE session_id=? ORDER BY position LIMIT 15",
        (latest,),
    ):
        print("  ", dict(r))
    print("\nESCENAS CON score DESC (top 10):")
    for r in cur.execute(
        "SELECT position, ROUND(duration_seconds,2) dur, ROUND(combined_score,1) score, "
        "SUBSTR(COALESCE(tags_json,''),1,80) tags "
        "FROM scenes WHERE session_id=? ORDER BY combined_score DESC LIMIT 10",
        (latest,),
    ):
        print("  ", dict(r))

print("\nTRANSCRIPT SAMPLE:")
latest_session = cur.execute(
    "SELECT id FROM analysis_sessions ORDER BY created_at DESC LIMIT 1"
).fetchone()
if latest_session:
    for r in cur.execute(
        "SELECT ROUND(start_seconds,1) st, ROUND(end_seconds,1) en, language, SUBSTR(text,1,60) txt, "
        "is_low_confidence FROM transcript_segments WHERE session_id=? ORDER BY start_seconds LIMIT 8",
        (latest_session["id"],),
    ):
        print("  ", dict(r))

print("\nSCHEMA MIGRATIONS:")
for r in cur.execute("SELECT version, name, applied_at FROM schema_migrations"):
    print("  ", dict(r))

print("\nTASKS recientes:")
for r in cur.execute("SELECT type, status, progress, message FROM tasks ORDER BY created_at DESC LIMIT 8"):
    print("  ", dict(r))

conn.close()
