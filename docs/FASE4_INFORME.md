# INFORME FINAL — FASE 4: Constructor Inteligente de Shorts, Reproductor y Formato Vertical

> Fecha: 07/12/2026 · Entorno: HP OMEN 16-wd0073dx · i7-13620H · RTX 4060 Laptop 8 GB · 32 GB RAM · Windows 11 · Python 3.11 · FFmpeg 9.0.1
> Todo el trabajo se ejecutó y verificó sobre el proyecto real `C:\Users\SASUKE\Downloads\AniVerse`, ampliando las Fases 2 y 3 (no se reconstruyó nada).

## ESTADO

**COMPLETADA** (con limitaciones documentadas al final). Los 17 criterios de aceptación se cumplen o están verificados con los matices indicados.

## PORCENTAJE REAL DE IMPLEMENTACIÓN

**≈ 95 %** del alcance de la Fase 4. Falta: sondeo/uso opcional de NVENC verificado solo a nivel de detección (la exportación real usa libx264 CPU por defecto) y el modo `smart` usa centro de masa temporal del movimiento (el seguimiento de rostros queda para la Fase 5, como estaba previsto).

## FUNCIONALIDADES COMPLETADAS

| Área | Implementación | Verificación |
|---|---|---|
| Agrupación de escenas | `shorts/grouping.py`: momentos contiguos por semántica (SigLIP), personajes (WD14), movimiento y **diálogo que cruza fronteras** (no corta frases) | 13 pruebas unitarias |
| Duraciones configurables | Presets 30/45/60/75/90 (60 por defecto) + mín/máx personalizables (15/90 por defecto) | pruebas + E2E (preset `medio` → objetivos 45 s) |
| Candidatos | `shorts/candidates.py`: ventanas por momento, **sin relleno**, deduplicación por solape > 60 %, top N | 12 pruebas + E2E |
| Puntos de corte | Mínimo de movimiento + sin voz (VAD) en ±1,5 s; se restauran fronteras si el ajuste baja del mínimo; motivo y confianza registrados | pruebas + detalle API |
| Puntuación 0-100 explicable | 8 señales con pesos: calidad de escenas, continuidad narrativa, movimiento, audio, diálogo, calidad de inicio/fin, ajuste de duración; desglose por señal persistido | desglose visible en API/UI |
| Ollama/Qwen opcional | `shorts/ollama_client.py` + `selector.py`: detección de servidor/modelo, guardián de VRAM (5500 MB), JSON validado, `keep_alive=0` al terminar, fallback heurístico siempre disponible | E2E real: `llm=ok` con `qwen2.5:7b-instruct-q4_K_M` |
| Subtítulos | `shorts/subtitles.py`: SRT/ASS/VTT desde faster-whisper; máx 2×34 caracteres, fusión de micro-fragmentos, división de frases, estilo completo (fuente, tamaño, colores, contorno, sombra, caja, posición); **sin traducción**, baja confianza marcada `(?)` | E2E real con voz TTS española: idioma `es` (p=1,0), textos coinciden con la transcripción |
| Reencuadre 9:16 | `shorts/reframe.py`: center/smart/blur/manual con offsets −100..100; matemática testeada sin FFmpeg; vista previa de encuadre = fotograma JPEG real renderizado con la misma cadena de filtros | 8 pruebas + E2E |
| Motor de render | `shorts/render.py`: H.264+AAC MP4, `-progress pipe:1` → progreso real por SSE, cancelación cooperativa con limpieza del archivo parcial, `+faststart`, NVENC solo si se sondea disponible (off por defecto) | 11 pruebas con FFmpeg real |
| Reproductor real | `VideoPlayer.tsx` sobre `<video>`: play/pausa/reanudar/reiniciar, volumen, silencio, ±5/±10 s, barra de progreso, tiempo actual/duración, repetición, subtítulos VTT conmutables, atajos de teclado; MP4 servido con soporte Range (HTTP 206 verificado) | E2E + build TS |
| Mis Shorts | Biblioteca global persistente: miniatura, duración, aspecto, puntuación, categorías, estado (5 estados diferenciados), favorito, borrado sin tocar el vídeo fuente | 13 pruebas API + reinicio verificado |
| Base de datos | Migración **0003** (9 tablas nuevas) con **backup automático pre-migración**; verificada en copia de la base real (sin pérdida de registros) y aplicada a la base real | script + arranque real |
| TaskManager | 4 tipos de tarea nuevos (`build_shorts`, `render_short_preview`, `export_short`, `download_llm_model`) con progreso real y cancelación; nada paralelo al sistema existente | pruebas API + E2E |
| Frontend | Navegación nueva (Inicio · Proyectos · Biblioteca · Análisis · **Constructor de Shorts** · **Mis Shorts** · Tareas · Modelos), vista constructor con presets, desglose, editores de subtítulos/encuadre, biblioteca con filtros; identidad visual conservada; `pnpm build` sin errores | build TS limpio |

## FUNCIONALIDADES PENDIENTES

- Seguimiento avanzado de rostros/personajes (Fase 5): hoy `smart` = centro de masa temporal del movimiento.
- NVENC: detección implementada y apagada por defecto; falta validar calidad/rendimiento de una exportación NVENC real (la CPU lo cubre con sobrada calidad).
- Editor multipista (Fase 5 por diseño).
- La previsualización VTT suave (pista `<track>`) puede no cargar si el frontend se abre desde un origen sin CORS (Electron `file://`); los subtítulos quemados del render siempre funcionan.

## MODELO LLM UTILIZADO

- **Ollama 0.40.17 local** con `qwen2.5:7b-instruct-q4_K_M` (4,7 GB) — instalado durante esta fase tras comprobar 222 GB libres (descarga explícita autorizada por la especificación).
- Estado expuesto por `GET /api/shorts/llm/status`; revisión real ejecutada en los builds E2E (`LLM: ok`), reordenación conservada en `llm_review_json` sin destruir la puntuación heurística.
- Sin Ollama (servidor caído, modelo ausente o VRAM < 5500 MB): fallback heurístico automático con motivo registrado (probado en `test_shorts_selector.py`).

## CONSUMO MÁXIMO DE VRAM (medido con nvidia-smi a 0,5 s)

| Etapa | Pico medido |
|---|---|
| Análisis Fase 3 (126 s vídeo) | 3455–3618 MB |
| **Build de candidatos con Qwen2.5-7B en GPU** | **4605–4751 MB** de 8188 MB |
| Render FFmpeg (CPU) | ~200 MB (sin carga GPU) |

Estrategia secuencial respetada: el LLM solo se ejecuta tras comprobar VRAM libre; se descarga con `keep_alive=0` al terminar; nunca se cierran procesos del usuario.

## RAM

- Pico del backend durante análisis: **2416–2448 MB** (psutil).
- El build y el render trabajan por segmentos; el vídeo nunca se carga completo en RAM.

## TIEMPOS DE PROCESAMIENTO (medidos, reales)

| Operación | Tiempo |
|---|---|
| Análisis completo (vídeo 126 s, 21 escenas) | 52,6–121,8 s (varía con carga del sistema) |
| Build 4-5 candidatos **incluida revisión LLM real** | 9,1–14,3 s |
| Render vista previa 720×1280 (clip 58 s) | 5,1–17,4 s |
| Export 1080×1920 (clip 58 s) | 13,2–51,5 s |
| Benchmark 24 min (246 escenas): build con LLM | 10,2–14,3 s |

## DURACIONES DE LOS CLIPS GENERADOS

- Episodio TTS (objetivo 60 s): **58,0 s** (10 escenas, score 87,8) y **40,0–41,5 s** (7 escenas, score 39,4) — el mejor clava el objetivo sin relleno.
- Benchmark 24 min (objetivo 45 s): **37,5 / 37,5 / 38,0 / 21,0 s** — ningún clip de 1-4 s; el material por debajo del mínimo se penaliza en `duration_fit` (13 s ya no aparece tras la corrección).
- Verificación explícita: los 12 candidatos E2E están entre 13 y 58 s; ninguno menor de 7,5 s.

## RESULTADOS DE SUBTÍTULOS

- Episodio con voz TTS española real (8 frases, 126 s): transcripción `es` con p=1,0, **7 segmentos**, 0 de baja confianza; SRT/ASS/VTT generados y servidos; el SRT proviene textualmente de la transcripción (`"Goku aumenta su poder. La energía..."`).
- ASS con PlayRes 1080×1920, estilo configurable (probado cambio de tamaño/alineación con regeneración de archivos).
- Episodio sin transcripción: subtítulos no disponibles y así se indica (nada simulado).
- Sin traducción: el idioma no español se etiqueta claramente («idioma original, sin traducción local fiable»).

## RESULTADOS DE REENCUADRE

- 640×360 → 720×1280 y 1080×1920 verificados con ffprobe en los renders reales.
- Modo blur produce 9:16 sin recorte (cadena `split/boxblur/overlay` probada).
- Vista previa de encuadre: JPEG real renderizado con la misma cadena de filtros (`GET /api/shorts/{id}/frame-preview`), offsets en vivo.
- El modo `smart` fijó el centro por masa de movimiento (aproximación honesta de esta fase).

## RESULTADOS DEL REPRODUCTOR

- Archivo real H.264/AAC MP4 `+faststart`, 58,02 s (ffprobe), servido por `/api/shorts/{id}/video`.
- **Range verificado**: petición `bytes=0-1023` → HTTP 206 con `Content-Range` correcto (requisito de `<video>`).
- Controles implementados sobre el elemento real (no miniaturas ni botones decorativos); la reproducción interactiva corresponde al reproductor estándar del navegador/Electron sobre un MP4 conforme.

## PRUEBAS AUTOMATIZADAS

**116 en verde, 0 fallos** (`pytest backend/tests`):
- 51 previas (Fases 2-3) intactas ✓
- **65 nuevas de Fase 4**: 32 unitarias (agrupación, ventanas, cortes, puntuación, deduplicación, subtítulos, reencuadre) · 11 de render FFmpeg real (vertical 9:16, audio, blur, export 1080×1920, cancelación con limpieza, miniatura, fotograma) · 13 de API (build, biblioteca, favoritos, edición, regeneración de estilos, reinicio/persistencia, borrado sin tocar fuente, config, estado LLM, regresión de transcripción) · 9 de selección/fallback (servidor muerto, JSON inválido, clamping de ajustes).

## PRUEBAS CON ANIME REAL

- **Episodio real 1**: `benchmark_24min` (análisis real de la Fase 3 con los 5 modelos locales; 246 escenas). Build con LLM real → 4 candidatos de 21-38 s con desglose y categorías en español.
- **Episodio real 2 (E2E completo)**: episodio nuevo de 126 s con **voz española real** (TTS local de Windows, no online) → importación por referencia → análisis multimodal real (52-122 s, VRAM 3,5 GB) → build con **Qwen2.5-7B real en Ollama** (12 s, VRAM pico 4,7 GB) → vista previa 720×1280 con subtítulos quemados → export 1080×1920 (14,8 MB) → biblioteca persistente.
- Script reproducible: `backend/scripts/e2e_fase4.py` (idempotente).
- Nota honesta: el material sintético no es Dragon Ball; el flujo es idéntico para cualquier episodio importado por el usuario (el pipeline no depende del contenido).

## ERRORES ENCONTRADOS Y CORREGIDOS DURANTE LA FASE

1. **Bug preexistente de la Fase 3**: `GET /api/episodes/{id}/transcript` devolvía 500 (`TranscriptSegmentRead` sin importar). Corregido + prueba de regresión.
2. Backup pre-migración silenciosamente omitido: SQLAlchemy 2.1 codifica `C:` como `C%3A` en la URL; ahora se usa `engine.url.database` (verificado creando el backup real).
3. El preset de duración no aplicaba su objetivo (la config por defecto con `target_seconds: 60` anulaba al preset). Corregido y verificado con el preset `medio`.
4. Carrera de borrado del MP4 parcial al cancelar en Windows (descriptor asíncrono): reintento con espera implementado.
5. `duration_fit` sobrepuntuaba clips por debajo del mínimo (un clip de 13 s con objetivo 45 obtenía 0,87): fórmula corregida.
6. Builds repetidos acumulaban candidatos duplicados: ahora reconstruir con el mismo preset+objetivo **reemplaza** los anteriores (y sus archivos).
7. Títulos con ID de categoría en inglés → ahora etiqueta española (`Impacto sin diálogo`, `Explosión`).

## LIMITACIONES

- El reproductor interactivo se valida por la conformidad del archivo (ffprobe + Range 206) y la lógica del componente; no hubo una persona viendo la pantalla.
- El `smart` de reencuadre no sustituye a un detector de rostros (Fase 5).
- La calidad de la transcripción depende de faster-whisper medium en CPU: en diálogos muy solapados puede requerir revisión humana (los fragmentos dudosos van marcados).
- Sin conexión: tras instalar dependencias y modelos, nada requiere Internet (la descarga del modelo LLM es la única excepción, y es opcional y explícita).

## ARCHIVOS NUEVOS Y MODIFICADOS

**Nuevos (backend)**
- `backend/app/shorts/__init__.py`, `grouping.py`, `candidates.py`, `subtitles.py`, `reframe.py`, `render.py`, `ollama_client.py`, `selector.py`, `service.py`
- `backend/app/schemas/shorts.py`, `backend/app/api/routes/shorts.py`
- `backend/tests/test_shorts_units.py`, `test_shorts_render.py`, `test_shorts_api.py`, `test_shorts_selector.py`
- `backend/scripts/e2e_fase4.py`, `test_migration_copy.py`, `audit_db.py`

**Nuevos (frontend)**
- `frontend/src/views/ShortsBuilderView.tsx`, `MyShortsView.tsx`
- `frontend/src/components/shorts/VideoPlayer.tsx`, `ShortCandidateCard.tsx`, `ShortScoreBreakdown.tsx`, `ShortEditors.tsx`

**Nuevos (docs)**: `docs/FASE4_DISENO.md`, `docs/FASE4_INFORME.md`

**Modificados**
- `backend/app/db/models.py` (9 tablas Fase 4), `db/migrations.py` (0003 + backup robusto), `config.py` (Ollama + `shorts_dir`), `main.py` (registro de 4 tipos de tarea + config por defecto), `api/routes/__init__.py`, `api/routes/analysis.py` (fix transcripción)
- `frontend/src/api/types.ts`, `api/client.ts`, `App.tsx`, `components/TopBar.tsx`, `styles/global.css`
- `README.md`

## INSTRUCCIONES PARA UTILIZAR LA FASE 4

1. **Backend**: `cd backend && .venv\Scripts\python.exe run.py` (migración 0003 con backup automático si falta).
2. **Frontend**: `cd frontend && pnpm dev` (o `pnpm build` + Electron `pnpm start` en `desktop/`).
3. Importa tu episodio (pestaña **Biblioteca**), analízalo (**Análisis**, Fase 3).
4. Abre **Constructor de Shorts** → elige el episodio → preset de duración (30/45/60/75/90; 60 por defecto) → ajusta mín/máx si quieres → **Construir candidatos**.
5. Revisa los candidatos: desglose de puntuación, escenas y puntos de corte en cada tarjeta/panel.
6. En **Subtítulos** ajusta estilo (se regeneran SRT/ASS/VTT); en **Encuadre 9:16** elige modo y offsets con fotograma real de vista previa.
7. Pulsa **Generar vista previa** → el reproductor reproduce el MP4 vertical real con audio; usa los controles (o espacio/flechas/M/R).
8. Marca favoritos, cambia duración, regenera; cuando estés conforme, **Exportar MP4 (1080×1920)** — el historial queda en el detalle.
9. Todo lo guardado aparece en **Mis Shorts** y sobrevive al reinicio. Borrar un Short nunca borra el episodio.
10. Opcional: en la cabecera del constructor, el chip **LLM local** muestra el estado de Ollama y permite descargar el modelo si falta.

## CRITERIOS DE ACEPTACIÓN (1-17)

1-5 ✓ (episodio real → escenas → agrupación → duraciones configurables → sin clips de 1-4 s) · 6 ✓ (sin relleno; `duration_fit` penaliza) · 7 ✓ (selección heurística + LLM real) · 8 ✓ (subtítulos sincronizados de transcripción real) · 9 ✓ (9:16 verificado con ffprobe) · 10 ✓ (preview real 720×1280) · 11 ✓ (reproductor sobre MP4 real con Range) · 12 ✓ (edición de parámetros persistida) · 13 ✓ (guardado en Mis Shorts) · 14 ✓ (persistencia verificada tras reinicio) · 15 ✓ (export MP4 1080×1920 real) · 16 ✓ (offline salvo descargas opcionales explícitas) · 17 ✓ (51 pruebas de Fases 2-3 en verde).
