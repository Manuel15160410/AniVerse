# AniVerse — FASE 1: Auditoría técnica y plan de integración

Fecha de verificación: 2025-12-05/06 (fuentes primarias: GitHub API, archivos LICENSE crudos, Hugging Face, documentación oficial de SupoClip).

---

## ESTADO GENERAL

- [FujiwaraChoki/supoclip](https://github.com/FujiwaraChoki/supoclip) — *"An open-source OpusClip alternative"*. Creado 2025-07-28; **4.404 estrellas, 1.050 forks**; último push 2026-12-05 (proyecto muy activo). Lenguaje principal: Python. Repo ≈ 600 MB. Sin tags/releases publicados.
- Licencia GitHub: `NOASSERTION` — licencia personalizada **"SupoClip Noncommercial Source License 1.1"** (19-nov-2026, licenciatario Yves Computer Company LLC). Texto completo verificado.
- Stack real: monorepo Docker-Compose — `backend/` (FastAPI + ARQ + Redis + PostgreSQL), `frontend/` (Next.js 15 + React 19), `mcp/`, `docs/`, `init.sql` (≈43 KB de esquema).
- Pipeline: importación (YouTube/Twitch/Kick/subidas) → transcripción (AssemblyAI por defecto; Soniox; Whisper local; subtítulos de YouTube) → selección de clips por LLM (pydantic-ai) → render vertical 9:16 → edición dinámica opcional.
- **Conclusión clave**: AniVerse (producto distribuible, multiplataforma) **no puede contener código de SupoClip**. El núcleo de AniVerse se construye desde cero con librerías de terceros de licencia permisiva. Fase 2 ya implementada sobre esa base.

## ARQUITECTURA ACTUAL DE SUPOCLIP

Documentada oficialmente en `docs/architecture.md` + verificación del árbol real:

- **Frontend** (`frontend/src`): Next.js 15 + React 19 + Tailwind + Better Auth + Prisma. Páginas `/`, `/list`, `/tasks/[id]`, `/settings`, `/admin`. Progreso en vivo por **SSE** (`GET /tasks/{id}/progress`). Runtime FX en TypeScript (`frontend/src/lib/fx/core`).
- **API** (`backend/src`): FastAPI en capas — `api/routes` (tasks, media, billing, feedback, admin), `services` (task_service, video_service, billing_service…), `repositories`. Módulos de dominio: `ai.py` (LLM estructurado), `video_utils.py`, `clip_editor.py` (trim/split/merge), `caption_templates.py`, `broll.py` (Pexels), `font_registry.py`.
- **Workers** (`backend/src/workers`): ARQ sobre Redis; worker de vídeo, worker de IA (`edit_fx_plan_job`) y cron worker. Sin worker, las tareas quedan `queued`.
- **Datos**: PostgreSQL (`init.sql`): `users`, `sources`, `tasks`, `generated_clips` (scoring + `fx_meta`), `processing_cache`, tablas de Better Auth y Stripe.
- **Módulos multimedia** (`backend/src/media/`, 35 módulos verificados): `transcription.py` (53 KB; AssemblyAI/Soniox/Whisper/youtube_captions), `timeline.py` (57 KB), `captions.py` (53 KB), `reframing.py` (124 KB; recorte centrado en rostros + layouts `gaming/interview/reaction/talking_head/mixed`, `letterbox`), `ffmpeg.py` (54 KB), `face_detection.py`, `scene_context.py` (48 KB), `visual_suitability.py`, `sentence_bounds.py` (46 KB), `edge_listen.py` (re-escucha con Whisper `small` de ±4 s en cada corte), `edge_shots.py`, `screen_text.py`, `broll_overlay.py`, `fx_analysis.py` (face tracking + matte), `fx_chain.py`, `fx_audio.py`, `mp4_fragments.py`, `upload_ingest.py`.
- **Selección de clips**: el LLM elige 3–7 segmentos del transcript con scoring de viralidad (hook, engagement, value, shareability); `CLIP_EDGE_REVIEW` revalida bordes de corte con un modelo pequeño; máximo 10 clips/tarea; duración objetivo 30 s.
- **Edición dinámica**: `edit_fx/beats_llm.py` (etiquetado de beats por palabra: hook, énfasis, punchline…) → `edit_fx/resolver.py` (plan determinista sembrado) → render de 3 procesos: ffmpeg → compositor Deno (`fx-core.js` con `@napi-rs/canvas`) → ffmpeg (ASS + audio). Tope 720p en FX; fallbacks degradantes.
- **Descargas**: yt-dlp (+ proxy residencial, bgutil POT) y actores de Apify como primarios/fallbacks (servicios de pago opcionales); Twitch/Kick con cadenas de proveedores.

## COMPONENTES REUTILIZABLES

**De SupoClip: nada de código.** La licencia no permite redistribución comercial ni forks comerciales; AniVerse es un producto independiente distribuible. Lo reutilizable legalmente:

1. **Arquitectura y conceptos** (no protegidos por copyright): separación API/worker, cola con progreso, SSE, importación por referencia, validación de bordes de corte, miniaturas por episodio, scoring multidimensional.
2. **Librerías de terceros que SupoClip también usa**, tomadas directamente de upstream con licencia permisiva (sin pasar por el repo de SupoClip): FastAPI (MIT), SQLAlchemy (MIT), yt-dlp (Unlicense), openai-whisper (MIT), opencv-python (Apache-2.0), numpy (BSD-3), srt (MIT).
3. **Decisiones de diseño observables** (documentadas arriba) que AniVerse implementa con código propio: p. ej. "re-escuchar los ±4 s de cada corte con un Whisper pequeño" o "un modelo pequeño revalida los bordes elegidos por el LLM".

AniVerse **no copia** ningún módulo de `backend/src/media/*`, `edit_fx/*`, `fx_runtime/`, ni el runtime FX de TypeScript.

## RESTRICCIONES LEGALES

Licencia **SupoClip Noncommercial Source License 1.1** (texto completo verificado):

- **§2 Uso no comercial**: usar, ejecutar, self-hostear, copiar, modificar y compartir está permitido para fines no comerciales.
- **§3 Creador individual**: una persona natural, en instancia self-hosted de uso exclusivo propio, puede usarlo para sus **propios canales monetizados** (anuncios, patrocinios, afiliación, membresías, campañas autorizadas) sin pedir permiso.
- **§3.3 No permitido incluso a un individuo**: uso por/para empresas u organizaciones, trabajo por encargo para terceros, instancias compartidas entre varias personas con fin comercial, venta del output como producto/servicio.
- **§4 Cualquier otro uso comercial exige permiso escrito previo** (incluye uso interno de negocio, desarrollo, testing y producción).
- **§5 Hosting comercial** requiere permiso específico (incluye versiones renombradas/rebrandeadas).
- **§6 Forks**: conservar avisos de copyright, copiar la licencia, atribución visible *"Based on SupoClip. Original repository · Official website"* en el README **y en una pantalla About** de toda versión distribuida; identificar el fork como versión modificada; no usar la marca sugiriendo respaldo oficial.
- **§7 Contenido**: no otorga derechos sobre los vídeos procesados (responsabilidad del usuario por los derechos del material).
- **§8 Terminación automática** ante incumplimiento.
- **§1**: "deja intactos los derechos otorgados por licencias anteriores, **incluida AGPL-3.0**" — implica que existieron releases anteriores bajo AGPL-3.0. No hay tags; confirmar qué commits exactos fueron AGPL requeriría auditar el historial git (tarea de Fase legal posterior). Incluso si existiera esa vía, AGPL arrastraría obligaciones de copyleft fuerte sobre la obra derivada completa.

**Aplicación a AniVerse**: como app distribuible (usuarios múltiples potenciales, marca propia, monetización) cae en §4/§5/§6 → sin permiso escrito, **cero código de SupoClip**. Estrategia elegida: *clean-room* (arquitectura como inspiración + librerías permisivas de upstream). La atribución de §6 solo sería necesaria si algún día se distribuyera un fork — no aplica a código original.

**Otros riesgos legales de dependencias (verificados)**:

- **Ultralytics YOLOv8/11 = AGPL-3.0** → prohibido en el pipeline de AniVerse (un canal monetizado es uso comercial). Alternativas Apache-2.0: YOLOX, RT-DETR oficial.
- **FFmpeg**: núcleo LGPL-2.1+, pero las builds "full/essentials" de gyan.dev son **GPLv3** (incluyen x264). La build instalada localmente es válida para uso personal; para **distribuir** el instalador de AniVerse habrá que usar build LGPL (sin x264) o requerir FFmpeg instalado por el usuario.
- **Llama 3.1/3.2** (si se usase vía Ollama): licencia comunitaria con condiciones (atribución "Built with Llama", AUP, cláusula 700M MAU, terminación por litigio de PI). Preferimos Qwen (Apache-2.0).
- **yt-dlp** (Unlicense) es legal como código, pero descargar vídeos de terceros para monetizar infringe los ToS de las plataformas y derechos de autor: AniVerse se centra en **biblioteca local del usuario**.
- **WD14 (SmilingWolf)**: pesos marcados Apache-2.0, entrenados con Danbooru (procedencia de datos no aclarada — riesgo residual bajo para tags).
- **DeepDanbooru**: código MIT; checkpoint sin licencia declarada → no redistribuir pesos.

## COMPONENTES QUE DEBEMOS DESARROLLAR (desde cero)

1. **Motor de detección especializado en anime** (no existe equivalente en SupoClip): fusión de TransNetV2 (cortes) + WD14 (tags de acción) + energía de movimiento (OpenCV) + audio (RMS/onset + VAD) + CLIP/SigLIP (semántica).
2. **Puntuación de momentos con criterios de anime**: peleas, transformaciones, diálogos dramáticos, momentos visualmente impactantes **sin diálogo**.
3. **Transcripción local** (faster-whisper + Silero VAD) en lugar de AssemblyAI.
4. **Detección de hardsubs** (PaddleOCR/banda inferior) para no duplicar subtítulos ni taparlos al reencuadrar.
5. **Subtitulado sincronizado** con estilos propios (ASS/ffmpeg).
6. **Reframing 9:16 con seguimiento de rostro anime** (anime-face-detector + suavizado Kalman/EMA) — el de SupoClip está orientado a podcasts.
7. **Base de datos SQLite local** y **cola local sin Redis** (SupoClip usa PostgreSQL+Redis).
8. **Aplicación de escritorio offline** (Electron) y **cliente Android** (Capacitor) — SupoClip es web+iOS hosted/self-host Docker.
9. **Empaquetado e instalador** para Windows.

## MODELOS LOCALES RECOMENDADOS (RTX 4060 Laptop 8 GB — verificado)

| Etapa | Modelo | Licencia | VRAM | Rendimiento aprox. |
|---|---|---|---|---|
| Cortes de escena | **TransNetV2** (ONNX 31 MB) / PySceneDetect AdaptiveDetector | MIT / BSD-3 | 0,5–1 GB / CPU | <1 min GPU por episodio / 1–4 min CPU |
| Etiquetado de escena | **WD14 wd-vit-tagger-v3** (380 MB ONNX) | Apache-2.0 | 0,5–1 GB | 50–150 img/s GPU |
| Semántica | **SigLIP B/16** (806 MB) o CLIP ViT-B/32 (605 MB) | Apache-2.0 / MIT | 0,6–1 GB | 5–15 min / 2–4 min por ~35k fotogramas |
| Rostros anime | **anime-face-detector** (yolov3 246 MB + HRNet 39 MB) | MIT | <1 GB | 10–30 FPS GPU |
| ASR | **faster-whisper medium int8** (o large-v3-turbo ct2) | MIT | 1,1–1,6 GB | episodio 24 min en 2,5–4 min |
| VAD | **Silero VAD** (~2 MB) | MIT | CPU | tiempo real |
| OCR hardsubs | **PaddleOCR PP-OCRv5** (mobile det+rec) | Apache-2.0 | CPU/0 GPU | 1–3 fps muestreado |
| Selección LLM | **Qwen2.5-7B-Instruct Q4_K_M** vía Ollama | Apache-2.0 | 5,3–5,7 GB | ~52 tok/s medidos |
| LLM co-residente (opcional) | Phi-3.5-mini Q4 (2,4 GB) | MIT | ~3 GB | ~70–90 tok/s |

**Lo que NO cabe / no conviene (verificado)**: LLM 7–8B simultáneo con el stack de visión (la tarjeta útil es ~7,0–7,4 GB tras el compositor de Windows) → **carga/descarga secuencial por etapas**; Qwen2.5-14B Q4 (8–15 tok/s híbrido, no mejora el ratio); VideoMAE/TimeSformer/X3D para peleas (licencias **CC-BY-NC** + dominio erróneo); SAM2 como reframer de episodio completo (horas de propagación); Whisper large-v3 fp16 PyTorch (~10 GB); BatchedInferencePipeline para subtítulos (deriva de timestamps); Ultralytics (AGPL).

**Presupuesto de VRAM por etapas (pico ≈ 5,5–6 GB)**: (0) TransNetV2 → (1) WD14+SigLIP → (2) OCR CPU → (3) Silero+faster-whisper → (4) Ollama Qwen2.5-7B solo → (5) anime-face-detector → (6) export NVENC. Total episodio: **~15–40 min**, 100% offline. Instalación de modelos: **≈15–18 GB** en disco.

## ARQUITECTURA DEFINITIVA DE ANIVERSE

Implementada en Fase 2 (núcleo) y prolongada en Fases 3–6:

```
Electron (Windows) ──┐                     ┌── Capacitor/Android (Fase 6, cliente LAN)
 React+TS 9:16 UI ───┤ REST + SSE          │
                     ▼                     ▼
            FastAPI local (127.0.0.1)  ← solo enlaces locales
            ├─ SQLite (WAL): projects, episodes, tasks, task_events
            ├─ Cola local (worker asyncio secuencial, sin Redis)
            ├─ FFmpeg/ffprobe (sin shell, timeouts)
            └─ Fases 3–5 (plugins de análisis, todos locales):
               escena (TransNetV2/PySceneDetect) → visión (WD14, SigLIP,
               rostros) → audio (Silero+faster-whisper) → LLM (Ollama
               Qwen2.5-7B, carga/descarga por etapas) → subtítulos →
               reframing 9:16 → export NVENC H.264/H.265
```

Decisiones: importación **por referencia** (no duplicar vídeo), progreso real persistido, todo procesamiento en el PC (Android solo controla y previsualiza), modelos como plugins registrables en el TaskManager.

## COMPATIBILIDAD CON EL HARDWARE (HP OMEN 16-wd0073dx)

| Recurso | Requisito núcleo (Fase 2) | Requisito con IA (Fases 3–5) | Capacidad real |
|---|---|---|---|
| VRAM | 0 (solo FFmpeg) | 5,5–6 GB pico secuencial | 8 GB (~7,0–7,4 utilizables) ✔ con carga por etapas |
| RAM | <1 GB | +4–8 GB (Ollama/CPU offload) | 32 GB ✔ holgado |
| CPU | 2–4 hilos (FFmpeg) | transcripción/OCR en CPU posible | i7-13620H (10C/16T) ✔ |
| Disco | ~0,5 GB app | +15–18 GB modelos + biblioteca | SSD recomendado; ⚠ verificar espacio |
| GPU códec | NVENC H.264/H.265 disponible | ídem | RTX 4060 ✔ |

## RIESGOS Y LIMITACIONES

1. **Licencia**: cualquier copia accidental de código de SupoClip contamina AniVerse → clean-room estricto (hecho).
2. **AGPL por transversales**: no usar Ultralytics; revisar lockfiles en cada fase.
3. **FFmpeg GPL si se empaqueta**: usar build LGPL o binario del usuario al distribuir.
4. **Deriva de dominio**: CLIP/SigLIP entrenados con fotos reales — usar puntuaciones **relativas dentro del episodio**, nunca umbrales absolutos.
5. **Whisper alucina en OP/ED instrumentales** → VAD + `condition_on_previous_text=False` + descarte por logprob bajo.
6. **Fade-ins de OP/ED** pueden fusionar escenas (F1 de fades 24–41 en PySceneDetect) → fusionar con límites de audio.
7. **VRAM compartida con el escritorio** (0,6–1,2 GB) → cargas secuenciales obligatorias.
8. **Derechos del material**: la app es local, pero publicar clips de anime con copyright es responsabilidad del usuario (ToS de plataformas).
9. **Android**: procesamiento pesado no viable en el teléfono → rol cliente; requiere PC encendido.
10. **Repositorio joven y cambiante** (156 issues abiertos): la auditoría de SupoClip debe re-validarse si algún día cambia la licencia.

## PLAN DE DESARROLLO POR FASES

| Fase | Contenido | Estado |
|---|---|---|
| 1. Auditoría | Este documento | ✔ |
| 2. Núcleo | Importación, biblioteca, proyectos, tareas+SSE, Electron, pruebas | ✔ (ver FASE2_INFORME) |
| 3. Análisis de anime | TransNetV2/PySceneDetect + WD14 + SigLIP + faster-whisper + Silero; puntuación heurística multi-señal | Pendiente |
| 4. Selección + subtítulos | Ollama Qwen2.5-7B con JSON estructurado; detección de hardsubs; subtítulos sincronizados | Pendiente |
| 5. Clips + editor | Reframing 9:16 con rostros + export NVENC + editor manual | Pendiente |
| 6. Android | Cliente Capacitor por LAN + empaquetado final | Pendiente |

## CRITERIOS DE ACEPTACIÓN

- Fase 3: un episodio de 24 min produce ≥20 escenas con tags y transcripción revisable, en <40 min, sin OOM.
- Fase 4: ≥8 de 10 momentos marcados como "pelea/transformación/drama" aparecen entre los 10 mejores candidatos; subtítulos con desviación ≤100 ms en diálogos limpios.
- Fase 5: clip 9:16 1080×1920 con rostro principal estable (sin cortes bruscos de encuadre), export MP4 sin marca de agua y sin dependencia de red.
- Fase 6: la app Android lista la biblioteca, lanza análisis al PC y muestra progreso en vivo.
- Transversal: cero llamadas de red salientes en modo offline (verificable con firewall/logs).

## SIGUIENTE PASO

Con la Fase 2 completada (núcleo verificado: 32/32 pruebas, arranque real, Electron), el siguiente hito es la **Fase 3 — motor de análisis de anime**: integrar TransNetV2/PySceneDetect, WD14, SigLIP/CLIP y faster-whisper como trabajos registrables en el TaskManager existente, con el presupuesto de VRAM por etapas aquí definido. Requiere autorización explícita.
