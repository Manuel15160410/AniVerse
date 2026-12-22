# AniVerse Shorts Generator

Aplicación **100% local** para analizar episodios de anime y generar clips verticales (9:16) con potencial para YouTube Shorts, TikTok e Instagram Reels. Sin telemetría, sin servicios comerciales, sin subir vídeos a ningún servidor.

| | |
|---|---|
| **Estado** | Fase 4 (constructor de Shorts, subtítulos, 9:16, reproductor) completada y probada — [informe](docs/FASE4_INFORME.md) · [diseño](docs/FASE4_DISENO.md) |
| **Plataforma** | Windows (Electron). Arquitectura preparada para Android (Capacitor) |
| **Backend** | Python 3.11 + FastAPI + SQLite + FFmpeg |
| **Frontend** | React + TypeScript + Vite (identidad azul/morado) |
| **Escritorio** | Electron con arranque/parada del backend y selector nativo de archivos |

> Documentación adicional: [`docs/FASE2_INFORME.md`](docs/FASE2_INFORME.md) (entrega de la Fase 2) · [`docs/FASE1_AUDITORIA.md`](docs/FASE1_AUDITORIA.md) (auditoría técnica y legal de SupoClip + plan de modelos).

---

## Arquitectura

```
┌────────────────────────────── Windows ──────────────────────────────┐
│                                                                     │
│  Electron (desktop/)                                                │
│   ├─ main.cjs     arranca/para el backend, ventana, selector nativo │
│   └─ preload.cjs  puente seguro (contextIsolation, sandbox)         │
│          │                                                          │
│          ▼  http://127.0.0.1:8791  (REST + SSE, nunca expuesto)     │
│  FastAPI (backend/app)                                              │
│   ├─ api/routes      system · projects · episodes · tasks (SSE)     │
│   ├─ services        ffmpeg (ffprobe/miniaturas) · task_manager     │
│   │                  import_service (trabajo con progreso real)     │
│   ├─ db              SQLAlchemy + SQLite (WAL) en data/aniverse.db  │
│   └─ core            seguridad de rutas · errores · config          │
│          │                                                          │
│          ▼                                                          │
│  FFmpeg / ffprobe (binarios locales; solo cabeceras y 1 fotograma)  │
│                                                                     │
│  React + Vite (frontend/) — Dashboard · Biblioteca · Proyectos      │
└─────────────────────────────────────────────────────────────────────┘
```

Puntos clave:

- **Importación por referencia**: la biblioteca guarda la ruta absoluta del vídeo; nunca se copia ni se modifica el archivo original.
- **Cola de tareas local en proceso** (sin Redis): un worker asyncio, progreso real persistido en SQLite y emitido por **SSE** (`/api/tasks/stream`).
- **Seguridad**: backend enlazado a `127.0.0.1`, CORS por lista blanca, token opcional, validación estricta de rutas (extensiones permitidas, sin URLs ni rutas UNC, sin ejecutar el archivo), invocación de FFmpeg sin shell y con timeout.

## Estructura del proyecto

```
AniVerse/
├── backend/
│   ├── app/
│   │   ├── api/routes/        # system, projects, episodes, tasks (+SSE)
│   │   ├── core/              # errors, security, (config en app/config.py)
│   │   ├── db/                # database.py, models.py
│   │   ├── schemas/           # Pydantic (entrada/salida)
│   │   ├── services/          # ffmpeg_service, task_manager, import_service
│   │   ├── config.py          # ajustes por entorno (ANIVERSE_*)
│   │   ├── logging_config.py  # consola + archivo rotativo
│   │   └── main.py            # fábrica de la app FastAPI
│   ├── tests/                 # pytest con ffmpeg real
│   ├── requirements.txt       # runtime (MIT/BSD/Apache)
│   ├── requirements-dev.txt   # pytest + httpx
│   └── run.py                 # python run.py  → 127.0.0.1:8791
├── frontend/                  # React + TS + Vite (ver frontend/README.md)
├── desktop/                   # Electron (main.cjs, preload.cjs)
├── mobile/                    # Android (compañera, Java sin dependencias)
├── docs/                      # FASE1_AUDITORIA.md, FASE2_INFORME.md
└── data/                      # (generado) aniverse.db, logs/, thumbnails/
```

## Instalación (usuarios)

Descarga `AniVerse-Setup-<versión>.exe` de [Releases](https://github.com/Manuel15160410/AniVerse/releases): incluye el motor y FFmpeg. El `.apk` es una compañera para Android que se conecta a ese PC por la Wi‑Fi.

El resto de este apartado es para trabajar con el código.

## Requisitos

- Windows 10/11.
- **Python 3.11** (probado con 3.11.0).
- **Node.js ≥ 20** y **pnpm** (probado con node 24.19 + pnpm 12.6).
- **FFmpeg + ffprobe** en el PATH (probado con FFmpeg 9.0.1). Comprobación: `ffmpeg -version`.

## Puesta en marcha

### 1) Backend

```powershell
cd C:\Users\SASUKE\Downloads\AniVerse\backend
py -3.11 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-dev.txt
.venv\Scripts\python.exe run.py
# → http://127.0.0.1:8791  (Swagger: /docs)
```

### 2) Frontend (desarrollo)

```powershell
cd C:\Users\SASUKE\Downloads\AniVerse\frontend
pnpm install
pnpm dev          # http://localhost:5173
```

### 3) Aplicación de escritorio (Electron)

```powershell
cd C:\Users\SASUKE\Downloads\AniVerse\desktop
pnpm install
# Desarrollo (UI de Vite + backend gestionado):
pnpm dev
# Producción (requiere pnpm build previo en frontend/):
pnpm start
```

Electron arranca el backend como proceso hijo, espera a `/api/health`, abre la ventana y lo detiene al salir. Los datos van a `%APPDATA%\AniVerse` (o `ANIVERSE_DATA_DIR`).

### 4) Instalador de Windows y APK

El flujo **Release** (`.github/workflows/release.yml`) los construye y los prueba: instala el `.exe` en silencio, descarga los modelos y exporta un Short, y conecta el APK al motor desde un Android emulado. En un pull request deja los archivos como artefactos; lanzado a mano en `master` con *publish*, crea la versión.

Antes de publicar, sube el número en `desktop/package.json`, `backend/app/__init__.py` y `mobile/app/build.gradle` (también `versionCode`) y añade `docs/releases/v<versión>.md`.

Para que los APK futuros puedan actualizar a los anteriores, guarda una clave propia en los secretos `ANDROID_KEYSTORE_BASE64` y `ANDROID_KEYSTORE_PASSWORD` (alias `aniverse`). Sin ella se firma con una clave temporal y hay que desinstalar antes de actualizar.

## Pruebas automatizadas

```powershell
cd C:\Users\SASUKE\Downloads\AniVerse\backend
.venv\Scripts\python.exe -m pytest
```

Cubren sistema, proyectos, importación y render con **ffprobe/ffmpeg reales**, seguridad, tareas, análisis, edición de Shorts y modo automático. Las que necesitan los modelos descargados se omiten si faltan. GitHub Actions las ejecuta en Windows y Linux en cada pull request.

## Configuración (variables de entorno)

| Variable | Defecto | Descripción |
|---|---|---|
| `ANIVERSE_HOST` | `127.0.0.1` | Host del backend (mantener local) |
| `ANIVERSE_PORT` | `8791` | Puerto del backend |
| `ANIVERSE_DATA_DIR` | `backend\..\data` (dev) / `%LOCALAPPDATA%\AniVerse` (empaquetado) | Base de datos, logs y miniaturas |
| `ANIVERSE_ALLOWED_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | CORS (lista blanca) |
| `ANIVERSE_API_TOKEN` | *(vacío)* | Si se define, todas las rutas `/api` exigen `Authorization: Bearer <token>` |
| `ANIVERSE_LAN_TOKEN` | *(vacío)* | Código para el móvil. Con él (y `ANIVERSE_HOST=0.0.0.0`) otros equipos de la red pueden ver, crear y descargar Shorts; nada más |
| `ANIVERSE_FFMPEG_PATH` / `ANIVERSE_FFPROBE_PATH` | `ffmpeg` / `ffprobe` | Binarios (nombre en PATH o ruta absoluta) |

## Seguridad

- La API escucha **solo** en `127.0.0.1`, salvo que actives *Ajustes → Acceso desde el móvil*. Entonces los demás equipos necesitan el código y solo pueden ver, crear, exportar y descargar Shorts: ni importar, ni editar, ni borrar. El tráfico va sin cifrar por la red local; úsalo en redes de confianza.
- Validación de rutas: absolutas, locales (sin `http://`, sin `\\servidor\`), extensiones `mp4/mkv/avi/mov`, nombres reservados de Windows bloqueados, longitud limitada.
- Los archivos multimedia **nunca se ejecutan ni se interpretan como programas**: ffprobe lee metadatos y ffmpeg decodifica un fotograma.
- Procesos externos sin shell, con `CREATE_NO_WINDOW` y timeout; el vídeo nunca se carga completo en RAM.
- Electron con `contextIsolation`, `sandbox` y `nodeIntegration` desactivado; el preload expone solo los selectores de archivos, el acceso móvil, `getBackendUrl` y `platform`.
- Cero telemetría; los registros quedan en `data/logs/aniverse.log` (rotativo).

## Licencias de terceros (resumen)

Todo el código de `backend/`, `frontend/` y `desktop/` es original de AniVerse. Fuentes Poppins y Barlow Condensed incluidas (SIL OFL). Dependencias con licencias permisivas: FastAPI/Pydantic (MIT), SQLAlchemy (MIT), uvicorn (BSD-3), React/Vite (MIT), TypeScript (Apache-2.0), Electron (MIT), SQLite (dominio público). **No** se usa código de SupoClip (licencia no comercial; ver auditoría). FFmpeg: la build instalada (gyan.dev) es GPLv3 — para distribución comercial usar build LGPL o binario provisto por el usuario. Detalle completo en [`docs/FASE1_AUDITORIA.md`](docs/FASE1_AUDITORIA.md).

## Motor de análisis de anime (Fase 3)

La pestaña **Análisis** ejecuta el pipeline multimodal local sobre un episodio:

```
audio (RMS/onsets, streaming) → Silero VAD → TransNetV2 (cortes; respaldo
PySceneDetect) → fotogramas + movimiento OpenCV → WD14 (etiquetas anime,
DirectML) → SigLIP (14 categorías, multi-prompt) → faster-whisper large-v3-turbo
int8 (CPU) → fusión multimodal → puntuación explicable 0-100 → SQLite
```

- Modelos (≈2,85 GB) en `data/models/` con manifiesto SHA-256; descarga verificada desde la pestaña **Modelos**; todo offline después.
- VRAM: carga/descarga secuencial, pico medido **3.274 MB** de 8 GB (muestreo pynvml 0,25 s).
- Benchmark (vídeo sintético 24 min): **4,24 min** de análisis, recall de cortes 0,971 — [`docs/BENCHMARK_FASE3.json`](docs/BENCHMARK_FASE3.json).
- Puntuación explicable: desglose por señal (pesos configurables vía `GET/PUT /api/analysis/config`); interés relativo dentro del episodio, sin promesas de viralidad.


## Variables de entorno adicionales (Fase 3)

| Variable | Defecto | Descripción |
|---|---|---|
| `ANIVERSE_MODELS_DIR` | `<data_dir>/models` | Ruta de modelos compartible entre instalaciones (la app de escritorio la auto-comparte con el proyecto si ya están descargados) |

## Constructor de Shorts (Fase 4)

Las pestañas **Constructor de Shorts** y **Mis Shorts** convierten el análisis en clips verticales completos:

```
escenas (Fase 3) → momentos narrativos → candidatos 30-90 s (60 por defecto)
   → puntuación explicable 0-100 → revisión opcional con Ollama (Qwen2.5-7B local)
   → subtítulos SRT/ASS/VTT desde la transcripción (sin traducción)
   → reencuadre 9:16 (center/smart/blur/manual) → vista previa real 720×1280
   → reproductor integrado → exportación MP4 1080×1920 (H.264/AAC)
```

- **Agrupación inteligente**: escenas contiguas relacionadas por semántica (SigLIP),
  personajes (WD14), movimiento y continuidad de diálogo; nunca rellena clips.
- **Puntuación explicable**: desglose por señal (calidad de escenas, continuidad,
  movimiento, audio, diálogo, cortes, ajuste de duración). No es viralidad.
- **Ollama OPCIONAL**: si no responde o falta VRAM, se usa la puntuación heurística
  y la app sigue 100 % offline. Nunca se cierran procesos del usuario.
- **Subtítulos**: del audio original (faster-whisper); si el idioma no es español se
  indica con claridad. Sin traducción automática. Estilo configurable (ASS).
- **Reproductor real**: `<video>` con controles propios (play/pausa/reinicio,
  volumen, ±5/10 s, progreso, repetición, pista VTT conmutable).
- **Mis Shorts**: biblioteca persistente en SQLite (sobrevive al reinicio); borrar
  un Short nunca toca el vídeo fuente.

E2E medida contra el backend real: `backend/scripts/e2e_fase4.py`.

## De un episodio a Shorts en un clic

1. **Importar episodio** → deja marcada la casilla «crear 3 Shorts automáticamente».
2. La app analiza el episodio, elige los mejores momentos y exporta los MP4 1080×1920.
3. En **Mis Shorts** los revisas y editas; después **Guardar MP4** y súbelos a YouTube.

El botón «Crear N Shorts automáticamente» del Constructor hace lo mismo con cualquier
episodio, con la duración y cantidad que elijas.

**Editor** (pestañas bajo el reproductor):

- **Montaje**: entrada y salida sobre fotogramas reales, título (unos segundos o fijo todo el clip), velocidad,
  volumen, igualado a −14 LUFS, fundidos, color y fps.
  También remasteriza (menos ruido, líneas más nítidas; filtros de FFmpeg, no IA) y mezcla
  **música de fondo** propia, que baja sola cuando hay diálogo.
- **Subtítulos**: por defecto palabra a palabra (hasta 3 a la vez, en mayúsculas y con la
  que suena en amarillo). También frases clásicas, y texto y tiempos editables. Los episodios
  analizados con versiones anteriores reparten los tiempos: vuelve a analizarlos para que sean exactos.
- **Encuadre 9:16**: por defecto un marco con barras negras; también pantalla completa o
  fondo desenfocado. Localiza la acción en cada plano y salta con el corte. Mide movimiento, no reconoce caras.
- **YouTube**: título en presente con el personaje delante («Goku se enfrenta a Vegeta»),
  descripción y hashtags de la serie. Son propuestas a revisar: salen de las etiquetas del
  análisis o, si está disponible, del LLM local.

**Reproductor**: espacio/K reproduce, J/L ±10 s, flechas ±5 s, `,` y `.` fotograma a
fotograma, M silencio, R reinicia, F pantalla completa, velocidad 0,25–2×.

Reconstruir candidatos o borrar un episodio **conserva** los Shorts favoritos,
exportados o editados.

> **Derechos de autor**: las escenas de anime pertenecen a sus titulares. YouTube puede
> bloquear los vídeos, desviar sus ingresos o sancionar el canal. Aporta comentario o
> análisis propio y usa material para el que tengas permiso.

## Variables de entorno adicionales (Fase 4)

| Variable | Defecto | Descripción |
|---|---|---|
| `ANIVERSE_OLLAMA_URL` | `http://127.0.0.1:11434` | Servidor Ollama local (opcional) |
| `ANIVERSE_OLLAMA_MODEL` | `qwen2.5:7b-instruct-q4_K_M` | Modelo de selección local |
| `ANIVERSE_OLLAMA_ENABLED` | `true` | Desactiva la revisión LLM por completo |

## Hoja de ruta

- **Fase 2 (completada)**: núcleo — importación, biblioteca, proyectos, tareas con progreso real, Electron.
- **Fase 3 (completada)**: motor de análisis de anime multimodal local — [informe](docs/FASE3_INFORME.md).
- **Fase 4 (completada)**: constructor inteligente de Shorts + subtítulos + 9:16 + reproductor + Mis Shorts — [informe](docs/FASE4_INFORME.md).
- **Fase 5**: editor multipista, seguimiento avanzado de rostros y NVENC optimizado.
- **Fase 6**: cliente Android con Capacitor (backend remoto en el PC por LAN).

Limitaciones actuales: [`docs/FASE3_INFORME.md`](docs/FASE3_INFORME.md) y [`docs/FASE4_INFORME.md`](docs/FASE4_INFORME.md).
