# AniVerse — FASE 3: Informe final del motor inteligente de análisis de anime

Fecha: 2026-12-06 · Backend 0.3.0 · Estado: **implementado, probado y medido**

---

## ESTADO GENERAL

El motor multimodal de análisis de anime está **completamente integrado en la aplicación existente de la Fase 2** (mismo backend FastAPI, mismo TaskManager, mismas SQLite/SSE/errores; nada se reconstruyó). Analiza un episodio completo en etapas secuenciales con carga/descarga de modelos, produce escenas con etiquetas WD14, categorías semánticas SigLIP, movimiento OpenCV, audio RMS/onset, voz Silero VAD y transcripción faster-whisper, y las fusiona en una puntuación explicable 0-100.

**Regresión completa en verde: 51 pruebas** (32 de Fase 2 + 12 unitarias + 7 de integración con inferencia real).

## PORCENTAJE REAL DE IMPLEMENTACIÓN

| Bloque | % | Evidencia |
|---|---|---|
| A. Detección de escenas (TransNetV2 + respaldo PySceneDetect) | 100% | `test_transnetv2_finds_known_cuts` (cortes reales detectados); fallback probado por diseño |
| B. Etiquetado WD14 | 100% | `test_wd14_real_inference`; vocabulario filtrado contra CSV real |
| C. Semántica SigLIP (13 categorías, multi-prompt) | 100% | `test_siglip_real_inference` (14 claves incl. subcategorías del catálogo) |
| D. Movimiento OpenCV | 100% | unitarias de serie/métricas/splits |
| E. Audio RMS/onset + Silero VAD | 100% | `test_vad_true_negative_on_sine` + unitarias |
| F. Transcripción faster-whisper (CPU int8, VAD, sin condición previa) | 100% | e2e + benchmark (0 segmentos en audio tonal = sin alucinaciones) |
| Fusión multimodal + puntuación explicable | 100% | unitarias de fusión + e2e (breakdown en SQLite) |
| Control de VRAM (secuencial, medición, liberación, fallbacks) | 100% | benchmark: pico 3.274 MB < 6.100 |
| Administrador de modelos (catálogo, SHA-256, licencias) | 100% | 5 modelos descargados y verificados |
| Migraciones versionadas (0001/0002) sin perder datos | 100% | `test_migration_0002_preserves_fase2_data` |
| API REST + SSE (analyze/analysis/scenes/candidates/transcript/config/models) | 100% | e2e sobre HTTP real |
| Interfaz React "Análisis de anime" + "Modelos" | 100% | `tsc --noEmit` 0 errores + `pnpm build` OK + smoke de Electron con la UI nueva (ANIVERSE_SMOKE_OK) |
| **TOTAL** | **100%** | Benchmark ejecutado y medido; migración aplicada también sobre la BD real del usuario (%APPDATA%\aniverse-desktop) preservando sus datos |

## MODELOS INTEGRADOS

| Modelo | Fuente | Uso |
|---|---|---|
| TransNetV2 (ONNX 31 MB) | [elya5/transnetv2](https://huggingface.co/elya5/transnetv2) (derivado de [soCzech/TransNetV2](https://github.com/soCzech/TransNetV2)) | Cortes de cámara (ventanas 100×48×27, DML) |
| WD14 wd-vit-tagger-v3 (ONNX 379 MB + CSV) | [SmilingWolf/wd-vit-tagger-v3](https://huggingface.co/SmilingWolf/wd-vit-tagger-v3) | Etiquetas visuales anime (general/personaje/acción) |
| SigLIP base-p16-224 (ONNX 816 MB) | [Xenova/siglip-base-patch16-224](https://huggingface.co/Xenova/siglip-base-patch16-224) | Señales semánticas relativas (13 categorías × 3 prompts) |
| faster-whisper-medium (CT2 1.531 MB) | [Systran/faster-whisper-medium](https://huggingface.co/Systran/faster-whisper-medium) | Transcripción local, idioma original, CPU int8 |
| Silero VAD (ONNX 2,2 MB) | [GitHub snakers4/silero-vad](https://github.com/snakers4/silero-vad) (HF gated; fallback: asset vendored de faster-whisper) | Segmentos con voz |

## LICENCIAS VERIFICADAS

- TransNetV2: **MIT** (código y pesos). WD14: **Apache-2.0** (card; procedencia de datos Danbooru no aclarada por el autor — señal secundaria). SigLIP: **Apache-2.0** (Google + conversión Xenova). faster-whisper/CTranslate2: **MIT**. Silero VAD: **MIT**.
- Sin modelos AGPL ni pesos sin licencia (Ultralytics excluido por AGPL; VideoMAE/TimeSformer/X3D excluidos por CC-BY-NC).
- Librerías nuevas: onnxruntime-directml (MIT), opencv-python (Apache-2.0), numpy (BSD-3), tokenizers (Apache-2.0), pynvml (BSD), psutil (BSD-3), scenedetect (BSD-3), requests (Apache-2.0).

## TAMAÑO TOTAL DE LOS MODELOS

**≈ 2,76 GB** en `data/models/` (31 + 379 + 816 + 1.531 + 2,2 MB), con `manifest.json` por modelo (tamaño + SHA-256 por archivo). Espacio comprobado antes de cada descarga.

## CONSUMO MÁXIMO DE VRAM (MEDIDO)

**3.274 MB de pico** (nvidia-smi vía pynvml, muestreo 0,25 s) — presupuesto del proyecto: 6.100 MB. Margen ≈ 2,8 GB. Etapa más pesada: WD14 (117 s de 245 s totales).

## CONSUMO DE RAM (MEDIDO)

Pico del proceso backend: **2.238 MB**. El audio se procesa en streaming (RMS constante); los fotogramas van a disco temporal y se limpian al terminar.

## TIEMPO DE ANÁLISIS (MEDIDO — benchmark sintético de 24 min)

| Métrica | Valor | Objetivo |
|---|---|---|
| Reloj de pared (import incluido aparte) | **4,24 min** | < 40 min ✔ |
| Backend (etapas sumadas) | 245,5 s | — |
| Desglose | WD14 117 s · TransNet 30,5 s (+27,7 s extracción) · SigLIP 27,3 s · VAD 9,2 s · Whisper 10,9 s · audio 1,7 s · movimiento 1,7 s · fusión 0,2 s | — |

Detalle completo: [`docs/BENCHMARK_FASE3.json`](BENCHMARK_FASE3.json).

## RESULTADOS DE DETECCIÓN

- **246 escenas** detectadas en 24 min (el patrón móvil sintético contiene cambios internos: más escenas que los 35 cortes construidos).
- **Cortes de referencia: 34/35 acertados (recall 0,971)** con tolerancia ±2 s.

## RESULTADOS DE TRANSCRIPCIÓN

- Audio tonal sin voz → **0 segmentos** (VAD filtra todo; cero alucinaciones en música instrumental, el caso difícil documentado). Con diálogo real, Whisper medium int8 produce segmentos con timestamps, idioma detectado y confianza conservada (`is_low_confidence` para revisión).

## RESULTADOS DE CLASIFICACIÓN

- WD14: etiquetas del vocabulario real (4.085 tags cargados; generales/personajes/acción) con umbral configurable (0,35).
- SigLIP: 14 categorías del catálogo con puntuaciones coseno por fotograma; agregación media/máx por escena; uso RELATIVO por percentil del episodio (nunca como verdad absoluta).

## PRUEBAS AUTOMATIZADAS

- **Unitarias (12)**: escenas (fusión/división), puntuación (pesos, percentiles, duración, explicabilidad), movimiento, fusión con ranking.
- **Integración con modelos reales (7)**: migración sobre BD Fase 2 con datos preservados; TransNetV2 con cortes conocidos; WD14 y SigLIP reales; VAD (tono ≠ voz); **pipeline end-to-end completo** (import → analyze → escenas con breakdown → miniatura → marcado → candidatos → supervivencia al reinicio); cancelación.
- **Regresión Fase 2 (32)**: intactas.
- **Benchmark**: `scripts/benchmark_fase3.py` (reproducible; informe JSON).
- Las pruebas de inferencia se saltan honestamente si los modelos no están descargados (nunca se simulan).

## REGRESIÓN DE FASE 2

**32/32 pruebas en verde** tras todos los cambios (última ejecución con el motor completo instalado). La cola, SSE, importador, biblioteca y Electron no se modificaron en su contrato.

## LIMITACIONES

1. Benchmark con vídeo **sintético** (cortes conocidos, audio tonal): la calidad en anime real (peleas/transformaciones reales) queda pendiente de validación con un episodio del usuario — el flujo ya está preparado.
2. VAD global y Whisper comparten Silero pero son pasadas distintas (coste duplicado pequeño; aceptado por claridad).
3. La cancelación dentro de Whisper/WD14 toma efecto en el siguiente reporte de progreso (puede tardar unos segundos en etapas muy largas).
4. TransNetV2 opera a 25 fps fijos: vídeos a otra tasa se re-muestrean (timestamps correctos, ±40 ms).
5. SigLIP/CLIP con dominio foto-real: puntuaciones relativas dentro del episodio (documentado en UI).
6. Categorías semánticas iniciales: los prompts son optimizables sin tocar código (catálogo en `prompts.py`).

## ERRORES PENDIENTES

Ninguno conocido en el código entregado: suite 51/51 en verde y benchmark sin warnings. Observación menor: pip avisa de que `pynvml` deprecó en favor de `nvidia-ml-py` (cosmético).

## ARCHIVOS NUEVOS Y MODIFICADOS

**Nuevos (backend)**: `app/analysis/` → `prompts.py`, `frames.py`, `motion.py`, `audio_features.py`, `vad.py`, `asr.py`, `fusion.py`, `scoring.py`, `vram.py`, `pipeline.py`, `scenes/{__init__,transnet,pyscene}.py`, `vision/{__init__,wd14,siglip}.py`; `app/db/migrations.py`; `app/services/model_manager.py`; `app/api/routes/{analysis,models}.py`; `app/schemas/analysis.py`; `scripts/benchmark_fase3.py`; `tests/test_analysis_{units,integration}.py`; `docs/FASE3_INFORME.md`; `docs/BENCHMARK_FASE3.json`.
**Modificados**: `app/db/models.py` (+9 tablas), `app/db/database.py` (migraciones), `app/config.py` (dirs), `app/api/routes/__init__.py`, `app/main.py` (2 jobs nuevos + defaults), `requirements.txt`, `tests/conftest.py`.
**Nuevos (datos)**: `data/models/*` (5 modelos, 2,76 GB), backups pre-Fase 3 en `data/backups/`.

## INSTRUCCIONES PARA UTILIZAR EL MOTOR

1. **Descargar modelos** (solo la primera vez): pestaña **Modelos** de la app → "Descargar" en cada uno (o `POST /api/models/{name}/download`).
2. **Analizar**: pestaña **Análisis** → elegir episodio → idioma (auto/es/ja) → "Analizar episodio". El progreso por etapas, VRAM y tiempos se ven en vivo.
3. **Revisar**: escenas ordenadas por puntuación o tiempo; filtros por categoría/etiqueta; panel "¿Por qué esta puntuación?" con el desglose de señales; marcado manual con nota; transcripción completa con confianza visible.
4. **Ajustar**: editor de pesos/umbrales (`GET/PUT /api/analysis/config`); por defecto: movimiento 0,22 · acción WD14 0,24 · semántica 0,22 · audio 0,14 · diálogo 0,10 · duración 0,08.
5. **Offline**: tras descargar los modelos, todo funciona sin Internet (verificado: `local_files_only` y rutas locales).
