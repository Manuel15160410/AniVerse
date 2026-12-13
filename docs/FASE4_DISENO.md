# Fase 4 — Diseño del Constructor Inteligente de Shorts

> Estado: implementación en curso. Este documento fija las decisiones técnicas
> que guían el código de la Fase 4 sobre las Fases 2 y 3 (sin reescribirlas).

## 1. Auditoría de partida (ETAPA 1) — resumen verificado

| Elemento | Estado comprobado |
|---|---|
| Suite de pruebas Fases 2+3 | **51 pruebas en verde** (ejecutadas en esta auditoría, exit 0) |
| Base de datos | `data/aniverse.db` (3,9 MB), migraciones 0001+0002 aplicadas, 1 episodio real (benchmark 24 min, 640×360) con 246 escenas |
| Problema A confirmado | duraciones de escena: mín 3,04 s · media 5,85 s · máx 11,0 s → ninguna sirve como Short directo |
| Transcripción en DB | vacía (vídeo sintético sin voz) → se añadirá episodio de prueba con voz real sintetizada |
| Ollama | instalado v0.40.17; `qwen3.5:4b` presente; **Qwen2.5-7B no instalado** → descarga iniciada tras verificar 222 GB libres |
| GPU | RTX 4060 Laptop 8188 MiB, 209 MiB en uso al arrancar |
| FFmpeg | 9.0.1 en PATH (comprobado) |
| Backend | FastAPI + SQLAlchemy WAL + TaskManager (worker asyncio, SSE, cancelación cooperativa) |

## 2. Principios de la Fase 4

1. **Una escena detectada ≠ un Short.** El constructor agrupa escenas contiguas
   relacionadas en «momentos» y construye candidatos de duración objetivo.
2. **Calidad sobre duración.** Si no hay material relevante para llegar al
   objetivo, el candidato queda más corto y el desglose lo explica (señal
   `duration_fit`). Nunca se rellena con escenas irrelevantes.
3. **Todo explicable.** Cada candidato guarda `score_breakdown` por señal
   (0-100). No se declara probabilidad de viralidad.
4. **Degradación honesta.** Sin Ollama, sin modelos o sin transcripción la app
   funciona y el estado se muestra con claridad (nada simulado).
5. **Recursos secuenciales.** El LLM solo corre tras comprobar VRAM libre; se
   descarga del contexto de Ollama al terminar (`keep_alive=0`). Nunca se
   cierran procesos del usuario.

## 3. Constructor de candidatos (ETAPA 3)

Entrada: escenas de la sesión de análisis elegida (SQLite), motion_samples,
audio_segments (voz/silencio/ruido), transcript_segments, escena_tags.

### 3.1 Momentos (agrupación)
Agrupamiento de escenas **contiguas** (la Fase 3 produce cobertura continua;
un hueco > 0,5 s rompe el grupo). Cada frontera candidata se evalúa con una
puntuación de unión `0..1`:

- `semantic`: superación (Jaccard) de categorías SigLIP top y etiquetas WD14
  de personaje;
- `motion`: continuidad `1 - |Δ motion_mean|` suavizada;
- `dialog`: un fragmento de transcripción que cruza la frontera = 1,0
  (prohibido cortar ahí salvo que el grupo supere `max_duration`);
- `gap`: 0 si son contiguas.

Unión aceptada si `join_score >= 0.45` (umbral configurable) o si el diálogo
cruza. El grupo se cierra al superar `max_duration` o ante frontera débil.

### 3.2 Ventanas por momento
Para cada momento (suma de duraciones de sus escenas) se generan ventanas:

- si `dur(momento) <= target` → una ventana completa;
- si `dur(momento) > target` → ventana deslizante de escenas cuyo total se
  acerque a `target` maximizando la suma ponderada de puntuaciones de escena
  (se descartan las escenas menos relevantes en los bordes);
- se registran `short_cut_points` (start/end) buscando dentro de la escena
  marginal un punto de corte amable: mínimo local de movimiento y no solapado
  con voz (VAD) en ±1,5 s; si no existe, frontera original con `confidence 0.5`.

### 3.3 Puntuación de candidatos (0-100, explicable)
Señales normalizadas dentro del episodio (percentiles) + pesos configurables
(`shorts_config`):

| Señal | Peso por defecto | Fuente |
|---|---:|---|
| `scene_quality` | 0.24 | media de `combined_score` de las escenas |
| `narrative_continuity` | 0.16 | unión media de los joins del grupo |
| `motion_intensity` | 0.14 | media/peak de movimiento |
| `audio_energy` | 0.10 | RMS peak |
| `dialog_relevance` | 0.12 | densidad de caracteres + voz |
| `start_quality` / `end_quality` | 0.06 / 0.06 | confianza de punto de corte |
| `duration_fit` | 0.12 | cercanía al objetivo sin relleno |

### 3.4 Deduplicación y límite
Ventanas con solape > 60 % respecto a un candidato mejor se descartan (se
conserva el mejor). Top N configurable (por defecto 6).

## 4. Ollama / Qwen (ETAPA 4) — opcional y seguro

- Cliente HTTP local `http://127.0.0.1:11434` (configurable con
  `ANIVERSE_OLLAMA_URL`); modelo por defecto `qwen2.5:7b-instruct-q4_K_M`
  (verificado su identificador real en `ollama list`).
- `GET /api/shorts/llm/status` expone: servidor, modelo instalado, cargado,
  VRAM libre (pynvml). Nunca descarga sin acción del usuario; el chequeo de
  espacio queda registrado antes de cualquier `pull`.
- Ejecución: `POST /api/generate` con `format: "json"`, `stream: false`,
  `options.num_ctx = 4096`, `num_predict = 700`, `temperature = 0.2`,
  `keep_alive: 0` (descarga el modelo de VRAM al terminar).
- **Guardián de VRAM**: si `free < 5500 MB` (presupuesto del 7B Q4 + margen)
  o el servidor no responde → se registra la causa y se usa el fallback
  heurístico. Nunca se mata Ollama ni ningún proceso del usuario.
- Entrada: resumen compacto de los top-12 candidatos (id, tiempos, duración,
  puntuación heurística + señales, 3 etiquetas, diálogo ≤ 160 car). Salida:
  JSON validado `{selection:[{index,rank,reason,start_adjust,end_adjust}],notes}`;
  índices inválidos se ignoran; si la validación falla → heurística pura y
  `llm_review.status = "invalid_json"`.
- La reordenación del LLM se guarda en `llm_review_json` y **no** destruye la
  puntuación heurística (auditable).

## 5. Subtítulos (ETAPA 5)

- Fuente: `transcript_segments` de la sesión (faster-whisper, Fase 3).
- **Sin traducción local ni online**: si el idioma no es español, se etiqueta
  «idioma original (sin traducción local fiable)». Nada inventado; los
  fragmentos de baja confianza se marcan (`is_low_confidence`).
- Generadores: `SRT`, `ASS` (estilo configurable) y `VTT` (para la pista
  configurable del reproductor).
- Reglas de legibilidad móvil: máx 2 líneas × 34 caracteres, máximo ~5 s por
  cartel, fusión de fragmentos < 0,9 s, división en pausas de puntuación.
- Estilo: fuente, tamaño, colores primario/contorno/sombra/fondo, outline,
  borde, posición (alignment ASS 1-9), margen vertical; el fondo y la sombra
  se implementan con etiquetas ASS (`BorderStyle`, `Shadow`, `BackColour`).
- Posición por defecto abajo-centro (evita cubrir rostros centrados en 9:16);
  configurable a arriba.

## 6. Reencuadre 9:16 (ETAPA 6)

Modos: `center` (recorte centrado), `smart` (centro de masa del movimiento
dentro del clip, fijado por clip), `blur` (encajar + fondo desenfocado) y
ajuste manual `x_offset` / `y_offset` (−100..100 % del margen).

- Matemática centralizada en `reframe.py` (probada sin FFmpeg): dado
  `src_w×src_h → dst_w×dst_h` devuelve escala y recorte exactos.
- Vista previa de encuadre: `GET /api/shorts/{id}/frame-preview` renderiza UN
  fotograma JPEG al tamaño objetivo con la misma cadena de filtros.
- 1080×1920 es el objetivo de exportación; la vista previa usa 720×1280 para
  acelerar (configurable).

## 7. Render (ETAPA 7)

- `-ss <inicio> -t <duración> -i` (seek rápido + re-encode preciso),
  `-progress pipe:1` → progreso real al TaskManager (SSE).
- Vista previa: H.264 `libx264` preset `veryfast`, CRF 23, `yuv420p`, 30 fps
  máx; audio AAC 128k 44.1 kHz (copia si ya es AAC compatible).
- Exportación: 1080×1920, CRF 20, preset `medium`, fps configurable; la
  estructura ya queda lista para NVENC (sondeo de `h264_nvenc` disponible,
  desactivado por defecto; nunca se usa sin comprobarlo).
- Cancelación: el worker comprueba el flag entre líneas de progreso y mata el
  proceso FFmpeg (TerminateProcess → árbol directo, sin shell).
- Los archivos viven en `data/shorts/<candidate_id>/…`; el original nunca se
  modifica ni se borra al eliminar un Short.

## 8. Base de datos (migración 0003)

Backup automático pre-migración (`data/backups/pre-fase4-*.db`). Tablas nuevas
(creación aditiva, no toca las existentes):

- `short_candidates` — candidato, tiempos, puntuaciones, estado
  (`candidate|preview_pending|preview_ready|ready_to_export|error`),
  favorito, reseña LLM.
- `short_scenes` — escenas asociadas (orden + contribución).
- `short_cut_points` — puntos de inicio/fin con motivo y confianza.
- `short_clip_configs` — duración objetivo/mín/máx, fps, presupuesto.
- `short_subtitles` — idioma, origen, archivos SRT/ASS/VTT, segmentos.
- `short_reframes` — modo, offsets, parámetros calculados.
- `short_renders` — previsualizaciones/exportaciones con estado, progreso,
  argumentos FFmpeg y error.
- `short_exports` — historial de exportaciones.

## 9. API (prefijo `/api`)

```
POST /episodes/{id}/shorts/build        202 → tarea build_shorts
GET  /episodes/{id}/shorts              candidatos del episodio
GET  /shorts                            biblioteca global (Mis Shorts)
GET  /shorts/{id}                       detalle completo
PATCH /shorts/{id}                      título/favorito/config/subtítulos/reframe
DELETE /shorts/{id}                     elimina candidato y sus archivos
POST /shorts/{id}/preview               202 → tarea render_short_preview
POST /shorts/{id}/export                202 → tarea export_short
GET  /shorts/{id}/video                 MP4 con soporte Range (reproductor)
GET  /shorts/{id}/thumbnail             JPEG
GET  /shorts/{id}/frame-preview         JPEG del encuadre (x,y dados)
GET  /shorts/{id}/subtitles/{fmt}       srt|ass|vtt
GET  /shorts/llm/status                 estado Ollama/modelo/VRAM
GET  /shorts/config  ·  PUT             presets y pesos del constructor
POST /shorts/llm/download-model         202 → descarga del modelo (pull con chequeo de espacio)
```

## 10. Frontend

- Navegación: Inicio · Proyectos · Biblioteca · Análisis · **Constructor de
  Shorts** · **Mis Shorts** · Tareas · Modelos (Ajustes permanece como modal).
- `ShortsBuilderView`: selector de episodio → presets (30/45/60/75/90 s,
  60 por defecto; mín/máx personalizables) → construir → tarjetas de
  candidato con desglose → editor de subtítulos y reencuadre → generar
  vista previa → reproductor.
- `MyShortsView`: biblioteca persistente con miniatura, duración, puntuación,
  categorías, estado, favoritos, acciones (reproducir/editar/regenerar/
  eliminar) y filtro por estado.
- `VideoPlayer`: `<video>` real con controles propios (reproducir, pausar,
  reanudar, reiniciar, volumen, silenciar, ±5/10 s, barra de progreso,
  duración, tiempo actual, repetición, pista VTT conmutable, aspecto vertical).

## 11. Riesgos y limitaciones declaradas

- El seguimiento avanzado de rostros/personajes (Fase 5) no está aquí: el
  modo `smart` usa el centro de masa del movimiento (aproximación honesta).
- Sin traducción automática (política del proyecto).
- La previsualización con subtítulos quemados re-codifica; en vídeos de 30-90 s
  el coste es asumible (medido en el informe).
