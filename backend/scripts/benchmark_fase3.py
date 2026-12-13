"""Benchmark de la Fase 3: análisis de un vídeo sintético de 24 minutos.

Genera un vídeo de 1440 s con cortes duros CONOCIDOS (segmentos alternos de
patrón móvil y color estático) y audio tonal variable. Ejecuta el motor
completo sobre la app real (TestClient), mide:
- tiempo total y por etapa (timings del backend),
- pico de VRAM medido (pynvml),
- escenas detectadas vs. cortes de referencia,
- transcripción resultante.

Uso (desde backend/):
    .venv\\Scripts\\python.exe scripts\\benchmark_fase3.py

Resultado: docs/BENCHMARK_FASE3.json + resumen en consola.
NOTA HONESTA: es un benchmark SINTÉTICO (sin voz real). El benchmark con un
episodio real de anime queda preparado para cuando el usuario importe uno.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

sys.platform_check = None  # noqa
CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
FFMPEG = "ffmpeg"

TOTAL_SECONDS = 1440  # 24 minutos
SEGMENT_SECONDS = 40  # 36 segmentos → 35 cortes de referencia

OUTPUT_VIDEO = Path(r"C:\Users\SASUKE\Downloads\AniVerse\data\benchmark\benchmark_24min.mp4")
REPORT_PATH = Path(r"C:\Users\SASUKE\Downloads\AniVerse\docs\BENCHMARK_FASE3.json")


def generate_benchmark_video(force: bool = False) -> Path:
    """Genera el vídeo sintético de 24 min (36 segmentos, 35 cortes conocidos)."""
    if OUTPUT_VIDEO.is_file() and not force:
        return OUTPUT_VIDEO
    OUTPUT_VIDEO.parent.mkdir(parents=True, exist_ok=True)

    inputs: list[str] = []
    expected_cuts: list[float] = []
    named_colors = ["red", "blue", "green", "yellow", "magenta", "cyan"]
    offset = 0.0
    for index in range(TOTAL_SECONDS // SEGMENT_SECONDS):
        if index % 2 == 0:
            inputs += ["-f", "lavfi", "-i", f"testsrc2=size=640x360:rate=25:duration={SEGMENT_SECONDS}"]
        else:
            color = named_colors[(index // 2) % len(named_colors)]
            inputs += ["-f", "lavfi", "-i", f"color=c={color}:size=640x360:rate=25:duration={SEGMENT_SECONDS}"]
        if index > 0:
            expected_cuts.append(round(offset, 3))
        offset += SEGMENT_SECONDS

    n = TOTAL_SECONDS // SEGMENT_SECONDS
    filter_parts = "".join(f"[{i}:v]" for i in range(n)) + f"concat=n={n}:v=1:a=0[outv]"
    # Audio simplificado: una sola fuente tonal continua con beeps.
    command = [
        FFMPEG, "-y", "-v", "error", *inputs,
        "-f", "lavfi", "-i", f"sine=frequency=440:beep_factor=4:duration={TOTAL_SECONDS}",
        "-filter_complex", filter_parts,
        "-map", "[outv]", "-map", f"{n}:a",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "30",
        "-c:a", "aac", "-shortest",
        str(OUTPUT_VIDEO),
    ]
    print(f"Generando vídeo sintético de {TOTAL_SECONDS} s ({n} segmentos)…")
    started = time.monotonic()
    result = subprocess.run(command, capture_output=True, text=True, timeout=1800, creationflags=CREATE_NO_WINDOW)
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg falló: {result.stderr[:400]}")
    print(f"Vídeo generado en {time.monotonic() - started:.0f} s -> {OUTPUT_VIDEO}")
    return OUTPUT_VIDEO


def main() -> None:
    from fastapi.testclient import TestClient

    from app.config import get_settings
    from app.main import create_app

    settings = get_settings()
    settings.ensure_dirs()
    video = generate_benchmark_video()

    report: dict = {
        "video": str(video),
        "duration_seconds": TOTAL_SECONDS,
        "expected_cuts": SEGMENT_SECONDS - 1 if False else (TOTAL_SECONDS // SEGMENT_SECONDS) - 1,
        "kind": "sintético (patrón móvil + color, audio tonal; sin voz real)",
    }

    app = create_app()
    with TestClient(app) as client:
        # Importar (por referencia) si no existe.
        listing = client.get("/api/episodes", params={"q": "benchmark_24min"}).json()
        if listing["total"] > 0:
            episode_id = listing["items"][0]["id"]
            print(f"Episodio ya importado: {episode_id}")
        else:
            imported = client.post("/api/episodes/import", json={"path": str(video)}).json()
            task_id = imported["task"]["id"]
            while True:
                task = client.get(f"/api/tasks/{task_id}").json()
                if task["status"] in {"completed", "failed", "canceled"}:
                    break
                time.sleep(1.0)
            assert task["status"] == "completed", task
            episode_id = imported["episode"]["id"]
            print(f"Episodio importado: {episode_id}")

        # Analizar.
        print("Iniciando análisis (motor completo)…")
        started = time.monotonic()
        analyze = client.post(f"/api/episodes/{episode_id}/analyze", json={"language": "auto"})
        assert analyze.status_code == 202, analyze.text
        task_id = analyze.json()["task"]["id"]
        last_message = ""
        while True:
            task = client.get(f"/api/tasks/{task_id}").json()
            if task["message"] != last_message:
                last_message = task["message"]
                print(f"  [{task['progress']:3d}%] {task['message']}")
            if task["status"] in {"completed", "failed", "canceled"}:
                break
            time.sleep(3.0)
        wall_seconds = time.monotonic() - started
        assert task["status"] == "completed", task
        print(f"Análisis completado en {wall_seconds / 60:.1f} min")

        # Recoger métricas.
        sessions = client.get(f"/api/episodes/{episode_id}/analysis").json()
        session = sessions["items"][0]
        scenes = client.get(f"/api/episodes/{episode_id}/scenes", params={"limit": 200}).json()
        transcript = client.get(f"/api/episodes/{episode_id}/transcript").json()

        detected_bounds = sorted({round(scene["start_seconds"], 1) for scene in scenes["items"]})
        report.update(
            {
                "wall_clock_minutes": round(wall_seconds / 60, 2),
                "analysis_seconds_backend": session.get("analysis_seconds"),
                "vram_peak_mb": session.get("vram_peak_mb"),
                "ram_peak_mb": session.get("ram_peak_mb"),
                "timings": session.get("timings_json"),
                "model_versions": session.get("model_versions_json"),
                "scene_count_detected": scenes["total"],
                "scene_boundaries_detected": detected_bounds[:80],
                "expected_hard_cuts": 35,
                "transcript_segments": transcript["total"],
                "transcript_language": transcript.get("language"),
                "target_minutes": 40,
                "meets_target": wall_seconds / 60 < 40,
            }
        )
        # Evaluación de cortes: cuántos de los 35 cortes verdaderos caen cerca
        # de un límite de escena detectado (tolerancia 2 s).
        tolerance = 2.0
        matched = sum(
            1
            for index in range(1, 36)
            if any(abs(index * SEGMENT_SECONDS - boundary) <= tolerance for boundary in detected_bounds)
        )
        report["hard_cuts_matched"] = matched
        report["hard_cut_recall"] = round(matched / 35, 3)

        REPORT_PATH.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Escenas detectadas: {scenes['total']} | cortes acertados: {matched}/35")
        print(f"VRAM pico: {report['vram_peak_mb']} MB | RAM pico: {report['ram_peak_mb']} MB")
        print(f"Informe: {REPORT_PATH}")


def _expected_cut_list() -> list[float]:
    """Cortes verdaderos del vídeo sintético (t = 40 s, 80 s, … 1400 s)."""
    return [float(index * SEGMENT_SECONDS) for index in range(1, TOTAL_SECONDS // SEGMENT_SECONDS)]


if __name__ == "__main__":
    main()
