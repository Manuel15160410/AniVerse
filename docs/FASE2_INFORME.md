# AniVerse — FASE 2: Informe de implementación del núcleo funcional

Fecha: 2026-12-06 · Versión: backend 0.2.0 · Estado: **completada y verificada**

---

## 1. Funcionalidades obligatorias — mapa de implementación

| # | Requisito | Implementación | Verificación |
|---|---|---|---|
| 1 | Estructura independiente del proyecto | Monorepo `backend/` + `frontend/` + `desktop/` + `docs/`, sin dependencia de otros proyectos | Estructura en disco; README |
| 2 | Backend FastAPI | `backend/app/main.py` (fábrica + lifespan), rutas en `app/api/routes/` | Arranque real: `/api/health` 200; 32 pruebas |
| 3 | Base de datos SQLite | `app/db/database.py` (WAL, busy_timeout, FK activas) + `app/db/models.py` (Project, Episode, Task, TaskEvent) | Pruebas de CRUD y de reinicio |
| 4 | Integración FFmpeg | `app/services/ffmpeg_service.py`: `ffprobe -show_format -show_streams` + miniatura JPEG; sin shell, con timeouts y `CREATE_NO_WINDOW` | `system/status` detecta FFmpeg 9.0.1; metadatos reales en pruebas |
| 5 | Importador de vídeos | `POST /api/episodes/import` → tarea en segundo plano con 6 pasos de progreso (5→100%) | `test_import_extracts_real_metadata` |
| 6 | MP4, MKV, AVI, MOV | Lista blanca en `app/config.py::ALLOWED_VIDEO_EXTENSIONS` | `test_import_all_supported_extensions` (4 contenedores con ffprobe real) |
| 7 | Metadatos: duración, resolución, FPS, códec, tamaño | `ffmpeg_service.parse_metadata`: duration, width/height, fps (fracción `30000/1001`), video/audio codec, has_audio, bitrate, size | Aserciones exactas sobre vídeos sintéticos (640×360@30, ≈3 s) |
| 8 | Biblioteca de episodios | `GET /api/episodes` con paginación, filtro por proyecto/estado y búsqueda; miniaturas servidas por el backend | `test_library_pagination_and_search` |
| 9 | Gestión de proyectos | CRUD completo `GET/POST/PATCH/DELETE /api/projects`; borrar proyecto desvincula episodios (no los elimina) | `test_get_update_delete_project` |
| 10 | Tareas en segundo plano | `app/services/task_manager.py`: cola asyncio en proceso, un worker, sin Redis; tipos de trabajo registrables | Pruebas de ciclo de vida y cancelación |
| 11 | Progreso real | Cada paso persiste `progress/message` en SQLite + `task_events`, y se difunde por SSE (`/api/tasks/stream`); polling de respaldo | `test_task_lifecycle_records_progress`; stream 200 `text/event-stream` |
| 12 | Comunicación React ↔ FastAPI | REST tipado + SSE con fallback de polling; cliente TS con envoltura de errores `{error:{code,message}}` | frontend/ (ver frontend/README.md) |
| 13 | Interfaz inicial azul/morado | Vite + React + TS, tema oscro con gradiente `#3B82F6→#8B5CF6`, Dashboard/Biblioteca/Proyectos/Tareas | frontend/ |
| 14 | Manejo de errores y registros | Sobre de errores estable + manejadores globales (`app/core/errors.py`); logging consola + archivo rotativo `data/logs/aniverse.log` | `test_unknown_route_uses_error_envelope`, `test_failed_import_marks_episode_error` |
| 15 | Pruebas automatizadas | 32 pruebas pytest con ffmpeg/ffprobe REALES (vídeos sintéticos lavfi), sin dependencias comerciales | `python -m pytest` → **32 passed** |

## 2. Criterios de aceptación — estado

- [x] La aplicación arranca correctamente (Electron gestiona backend+UI; verificado backend real; ventana con prueba de humo `ANIVERSE_SMOKE=1`).
- [x] FastAPI funciona localmente (127.0.0.1:8791; `/docs` disponible).
- [x] SQLite guarda proyectos (CRUD probado).
- [x] Se pueden importar episodios (por referencia, 4 contenedores).
- [x] FFmpeg extrae correctamente los metadatos (duración, resolución, FPS, códecs, tamaño, bitrate).
- [x] La biblioteca muestra los vídeos (lista con miniatura, estado, metadatos; reproducción interna queda para Fase 5).
- [x] El sistema de tareas informa progreso real (SQLite + SSE; nada simulado).
- [x] Los errores son gestionados (sobre estable, registros, estados de error visibles).
- [x] Las pruebas automatizadas pasan (32/32).
- [x] No existe dependencia de servicios comerciales (ninguna llamada saliente en el código).

## 3. Seguridad — checklist

- [x] Los archivos multimedia nunca se ejecutan (solo ffprobe/lectura de metadatos y decodificación de 1 fotograma).
- [x] Rutas y extensiones validadas (absolutas, locales, lista blanca, nombres reservados, longitud).
- [x] Sin acceso arbitrario al sistema de archivos: el único recurso de disco que sirve la API fuera de metadatos es la miniatura generada por ella.
- [x] Validación de solicitudes (Pydantic `extra="forbid"`, límites de longitud, enums validados).
- [x] Backend restringido a `127.0.0.1` + CORS por lista blanca + token opcional (`ANIVERSE_API_TOKEN`).
- [x] API no expuesta a Internet (y Electron la arranca siempre en localhost).
- [x] Electron: `contextIsolation`, `sandbox`, sin `nodeIntegration`; preload mínimo.
- [x] Sin telemetría, sin CDN, sin llamadas externas.

## 4. Rendimiento y recursos

- ffprobe lee solo cabeceras → coste de importación independiente del tamaño del vídeo (≈1–2 s por episodio + ~0.3–1 s de miniatura).
- Un worker secuencial: cero contención de escritura SQLite (WAL) y preparado para contención de GPU en Fase 3.
- RAM: nunca se carga el vídeo en memoria (subprocesos con pipes y timeout).

## 5. Limitaciones pendientes

1. **Reproducción de vídeo dentro de la app** (preview con `Range`) — planificada para la fase de editor.
2. **Arrastre de archivos al navegador** sin Electron: en modo `pnpm dev` sin Electron, la importación pide la ruta absoluta manual (el selector nativo requiere el puente de Electron).
3. **Sin migraciones de esquema**: `create_all` al arrancar; se añadirá Alembic cuando el esquema evolucione sobre instalaciones existentes.
4. **Un solo worker de tareas**: suficiente para local; paralelismo configurable llegará con el análisis por GPU (evitará competir por VRAM).
5. **Tareas huérfanas**: al reiniciar se marcan como fallidas (con mensaje claro) en lugar de re-encolarse; re-encolar importaciones es trivial y llega con la UI de reintento.
6. **Miniatura**: si ffmpeg falla al generarla, la importación no falla (el episodio queda listo sin miniatura); sin regeneración manual todavía.
7. **Electron no empaquetado** (instalador NSIS/portable con electron-builder) — pendiente para distribución.
8. **Android**: la arquitectura ya es cliente-servidor local, pero el cliente móvil (Capacitor) es Fase 6.

## 6. Cómo reproducir la verificación

```powershell
# Pruebas (32):
cd C:\Users\SASUKE\Downloads\AniVerse\backend
.venv\Scripts\python.exe -m pytest

# Backend en vivo:
.venv\Scripts\python.exe run.py
# (otra terminal) → http://127.0.0.1:8791/api/health

# Escritorio con prueba de humo (CI):
cd C:\Users\SASUKE\Downloads\AniVerse\desktop
$env:ANIVERSE_SMOKE='1'; pnpm start   # imprime ANIVERSE_SMOKE_OK y cierra
```
