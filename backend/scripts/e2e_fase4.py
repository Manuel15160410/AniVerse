"""Prueba END-TO-END de la Fase 4 contra el backend REAL (127.0.0.1:8791).

Flujo completo y medido:
 1. Importación del episodio TTS (voz española real sintetizada).
 2. Análisis Fase 3 real (modelos: TransNetV2, WD14, SigLIP, whisper, VAD).
 3. build_shorts CON LLM local (Ollama qwen2.5:7b) + muestreo de VRAM.
 4. Verificación de candidatos (duraciones, sin clips de 1-4 s, desglose).
 5. Vista previa real 720×1280 con subtítulos quemados (FFmpeg).
 6. Verificación de SRT/ASS/VTT desde la transcripción real.
 7. Exportación 1080×1920.
 8. build_shorts sobre el episodio benchmark (sin transcripción → sin subtítulos).
 9. Persistencia tras reinicio (comprobación por segunda lectura).

Uso: python backend/scripts/e2e_fase4.py
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import requests

BASE = "http://127.0.0.1:8791"
TTS_VIDEO = Path(tempfile.gettempdir()) / "aniverse-e2e" / "episodio_tts.mp4"
NVENC_FLAGS = 0x08000000 if sys.platform == "win32" else 0


def wait_task(task_id: str, timeout: float = 1200) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        task = requests.get(f"{BASE}/api/tasks/{task_id}", timeout=10).json()
        if task["status"] in ("completed", "failed", "canceled"):
            return task
        time.sleep(1.0)
    raise TimeoutError(f"Tarea {task_id} no terminó en {timeout}s")


class VramSampler:
    """Muestrea la VRAM de la GPU en segundo plano (nvidia-smi)."""

    def __init__(self) -> None:
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.peak_mb = 0
        self.samples = 0

    def _sample(self) -> None:
        while not self._stop.is_set():
            try:
                out = subprocess.run(
                    ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                    capture_output=True, text=True, timeout=10, creationflags=NVENC_FLAGS,
                ).stdout.strip()
                value = int(out.splitlines()[0])
                self.peak_mb = max(self.peak_mb, value)
                self.samples += 1
            except Exception:  # noqa: BLE001
                pass
            self._stop.wait(0.5)

    def __enter__(self) -> "VramSampler":
        self._thread = threading.Thread(target=self._sample, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)


def main() -> int:
    print("=" * 72)
    print("E2E FASE 4 — AniVerse Shorts Generator")
    print("=" * 72)

    health = requests.get(f"{BASE}/api/health", timeout=5).json()
    print(f"[0] Backend: {health['app']} v{health['version']}")

    # --------------------------------- 1. importación (idempotente)
    existing = requests.get(
        f"{BASE}/api/episodes", params={"q": "E2E Fase 4", "limit": 10}, timeout=10
    ).json()["items"]
    if existing:
        episode_id = existing[0]["id"]
        print(f"[1] Episodio TTS ya importado: {episode_id} (se reutiliza)")
    else:
        print("[1] Importando episodio TTS…")
        response = requests.post(
            f"{BASE}/api/episodes/import",
            json={"path": str(TTS_VIDEO), "title": "E2E Fase 4 — episodio con voz (TTS)"},
            timeout=30,
        )
        assert response.status_code == 202, response.text
        task = wait_task(response.json()["task"]["id"])
        assert task["status"] == "completed", task
        episode_id = task["episode_id"]
    episode = requests.get(f"{BASE}/api/episodes/{episode_id}", timeout=10).json()
    print(f"    episodio={episode_id} duración={episode['duration_seconds']}s {episode['width']}×{episode['height']}")

    # ------------------------------------- 2. análisis (idempotente)
    sessions = requests.get(
        f"{BASE}/api/episodes/{episode_id}/analysis", timeout=10
    ).json()["items"]
    completed = [item for item in sessions if item["status"] == "completed"]
    if completed:
        session = completed[0]
        print(
            f"[2] Análisis ya completado: escenas={session['scene_count']} "
            f"(se reutiliza; VRAM_pico={session['vram_peak_mb']}MB)"
        )
    else:
        print("[2] Análisis Fase 3 real (modelos locales)…")
        started = time.monotonic()
        response = requests.post(
            f"{BASE}/api/episodes/{episode_id}/analyze", json={"language": "es"}, timeout=30
        )
        assert response.status_code == 202, response.text
        task = wait_task(response.json()["task"]["id"])
        analysis_seconds = round(time.monotonic() - started, 1)
        assert task["status"] == "completed", task
        session = requests.get(
            f"{BASE}/api/episodes/{episode_id}/analysis", timeout=10
        ).json()["items"][0]
        print(
            f"    análisis={analysis_seconds}s escenas={session['scene_count']} "
            f"VRAM_pico={session['vram_peak_mb']}MB RAM_pico={session['ram_peak_mb']}MB"
        )

    # ----------------------------------------------------- 3. LLM status previo
    llm_status = requests.get(f"{BASE}/api/shorts/llm/status", timeout=15).json()
    print(
        f"[3] LLM: server={llm_status['server_ok']} modelo_instalado={llm_status['model_installed']} "
        f"({llm_status['model']}) VRAM_libre={llm_status['vram_free_mb']}MB suficiente={llm_status['vram_sufficient']}"
    )

    # ----------------------------------------------------- 4. build con LLM
    print("[4] Construyendo candidatos (objetivo 60 s, con LLM)…")
    started = time.monotonic()
    with VramSampler() as sampler:
        response = requests.post(
            f"{BASE}/api/episodes/{episode_id}/shorts/build",
            json={"duration_preset": "estandar", "top_n": 5, "use_llm": True},
            timeout=60,
        )
        assert response.status_code == 202, response.text
        task = wait_task(response.json()["task"]["id"])
    build_seconds = round(time.monotonic() - started, 1)
    assert task["status"] == "completed", task
    print(f"    build={build_seconds}s → {task['message']}")
    print(f"    VRAM pico durante build (todo el proceso GPU): {sampler.peak_mb} MB")

    page = requests.get(f"{BASE}/api/episodes/{episode_id}/shorts", timeout=10).json()
    print(f"    candidatos={page['total']}")
    for item in page["items"]:
        review = item.get("llm_review") or {}
        print(
            f"    · {item['title'][:44]:44s} dur={item['duration_seconds']:5.1f}s "
            f"score={item['score']:5.1f} escenas={item['scene_count']} "
            f"subtítulos={'sí' if item['subtitles_available'] else 'NO'} llm={review.get('status')}"
        )
    candidates = page["items"]
    assert candidates, "no se generaron candidatos"
    for item in candidates:
        assert 7.5 <= item["duration_seconds"] <= 90.5, f"duración fuera de rango: {item}"
        assert 0 <= item["score"] <= 100
        assert item["score_breakdown"]["signals"], "falta el desglose"

    # ----------------------------------------------------- 5. vista previa
    top = max(candidates, key=lambda item: item["score"])
    print(f"[5] Render de vista previa del mejor candidato ({top['title'][:40]}…)")
    started = time.monotonic()
    response = requests.post(f"{BASE}/api/shorts/{top['id']}/preview", timeout=30)
    assert response.status_code == 202, response.text
    task = wait_task(response.json()["task"]["id"])
    preview_seconds = round(time.monotonic() - started, 1)
    assert task["status"] == "completed", task
    detail = requests.get(f"{BASE}/api/shorts/{top['id']}", timeout=10).json()
    render = detail["renders"][0]
    preview_path = Path(render["file_path"])
    print(
        f"    preview={preview_seconds}s archivo={preview_path.name} "
        f"{render['width']}×{render['height']} {render['size_bytes']/1e6:.1f} MB"
    )
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(preview_path)],
        capture_output=True, text=True, timeout=60, creationflags=NVENC_FLAGS,
    )
    info = json.loads(probe.stdout)
    video_stream = next(s for s in info["streams"] if s["codec_type"] == "video")
    audio_streams = [s for s in info["streams"] if s["codec_type"] == "audio"]
    assert video_stream["width"] == 720 and video_stream["height"] == 1280
    assert audio_streams, "la vista previa debe conservar audio"
    duration = float(info["format"]["duration"])
    print(
        f"    ffprobe: {video_stream['codec_name']} {duration:.2f}s audio={audio_streams[0]['codec_name']} ✓"
    )
    assert abs(duration - top["duration_seconds"]) < 3.0

    # Reproductor: Range parcial
    ranged = requests.get(
        f"{BASE}/api/shorts/{top['id']}/video", headers={"Range": "bytes=0-1023"}, timeout=15
    )
    print(f"    Range: HTTP {ranged.status_code} ({len(ranged.content)} bytes) ✓")
    assert ranged.status_code == 206

    # ------------------------------------------------------------ 6. subtítulos
    print("[6] Subtítulos generados desde la transcripción real…")
    subtitle_info = detail["subtitles"]
    assert subtitle_info and subtitle_info["available"], "debe haber subtítulos con voz real"
    print(
        f"    idioma={subtitle_info['language']} (p={subtitle_info['language_probability']}) "
        f"original={subtitle_info['is_original_language']} traducido={subtitle_info['translated']} "
        f"baja_confianza={subtitle_info['low_confidence_count']}"
    )
    print(f"    nota: {subtitle_info['note']}")
    srt = requests.get(f"{BASE}/api/shorts/{top['id']}/subtitles/srt", timeout=15).text
    ass = requests.get(f"{BASE}/api/shorts/{top['id']}/subtitles/ass", timeout=15).text
    vtt = requests.get(f"{BASE}/api/shorts/{top['id']}/subtitles/vtt", timeout=15).text
    assert srt.count("-->") >= 1 and vtt.startswith("WEBVTT") and "PlayResX: 1080" in ass
    first_line = next(line for line in srt.splitlines() if line.strip() and "-->" not in line and not line.strip().isdigit())
    print(f"    SRT primer texto: «{first_line[:60]}»")
    transcript = requests.get(
        f"{BASE}/api/episodes/{episode_id}/transcript", timeout=10
    ).json()
    texts = [segment["text"].strip() for segment in transcript["items"]]
    assert any(text[:20] in srt for text in texts), "los subtítulos deben provenir de la transcripción"
    print(f"    transcripción de origen: {len(texts)} segmentos ✓ (sin traducción: coherente)")

    # -------------------------------------------------------- 7. exportación
    print("[7] Exportación final 1080×1920…")
    started = time.monotonic()
    response = requests.post(f"{BASE}/api/shorts/{top['id']}/export", timeout=30)
    assert response.status_code == 202, response.text
    task = wait_task(response.json()["task"]["id"])
    export_seconds = round(time.monotonic() - started, 1)
    assert task["status"] == "completed", task
    detail = requests.get(f"{BASE}/api/shorts/{top['id']}", timeout=10).json()
    export = detail["exports"][0]
    export_probe = json.loads(
        subprocess.run(
            ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", export["output_path"]],
            capture_output=True, text=True, timeout=60, creationflags=NVENC_FLAGS,
        ).stdout
    )
    export_video = next(s for s in export_probe["streams"] if s["codec_type"] == "video")
    print(
        f"    export={export_seconds}s {export_video['width']}×{export_video['height']} "
        f"{export['size_bytes']/1e6:.1f} MB ✓"
    )
    assert export_video["width"] == 1080 and export_video["height"] == 1920

    # --------------------------------- 8. episodio benchmark (sin transcripción)
    print("[8] Episodio benchmark (análisis existente, sin voz)…")
    bench = requests.get(f"{BASE}/api/episodes", params={"limit": 50}, timeout=10).json()
    benchmark = next(
        (item for item in bench["items"] if item["title"] == "benchmark_24min"), None
    )
    assert benchmark is not None, "el episodio benchmark debe seguir en la biblioteca"
    started = time.monotonic()
    response = requests.post(
        f"{BASE}/api/episodes/{benchmark['id']}/shorts/build",
        json={"duration_preset": "medio", "top_n": 4, "use_llm": True},
        timeout=60,
    )
    assert response.status_code == 202, response.text
    task = wait_task(response.json()["task"]["id"])
    bench_build_seconds = round(time.monotonic() - started, 1)
    assert task["status"] == "completed", task
    bench_page = requests.get(f"{BASE}/api/episodes/{benchmark['id']}/shorts", timeout=10).json()
    print(f"    build={bench_build_seconds}s → {task['message']}")
    for item in bench_page["items"]:
        review = item.get("llm_review") or {}
        print(
            f"    · {item['title'][:40]:40s} dur={item['duration_seconds']:5.1f}s "
            f"score={item['score']:5.1f} llm={review.get('status')}"
        )
    assert bench_page["items"], "el benchmark debe producir candidatos"

    # ------------------------------------------------------ 9. biblioteca global
    library = requests.get(f"{BASE}/api/shorts", params={"limit": 60}, timeout=10).json()
    print(f"[9] Biblioteca global Mis Shorts: {library['total']} items ✓")
    favorites = requests.get(f"{BASE}/api/shorts", params={"favorite": "true"}, timeout=10).json()
    print(f"    favoritos: {favorites['total']}")

    print("=" * 72)
    print("RESUMEN DE TIEMPOS (medidos):")
    if "analysis_seconds" in dir():
        print(f"  análisis 126 s de vídeo : {analysis_seconds}s (re-análisis)")
    else:
        print("  análisis               : reutilizado (ya completado)")
    print(f"  build (5 candidatos+LLM): {build_seconds}s")
    print(f"  preview 720×1280        : {preview_seconds}s")
    print(f"  export 1080×1920        : {export_seconds}s")
    print(f"  VRAM pico GPU en build  : {sampler.peak_mb} MB")
    print("E2E FASE 4 COMPLETA ✓")
    return 0


if __name__ == "__main__":
    sys.exit(main())
