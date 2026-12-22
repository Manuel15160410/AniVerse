"""Prueba de extremo a extremo del programa YA INSTALADO.

Abre el .exe, comprueba que la interfaz carga y, con el motor empaquetado,
descarga los modelos, importa un vídeo sintético y exporta un Short.
Solo biblioteca estándar: el instalador no debe depender de nada más.

    python smoke_release.py "C:\\ruta\\de\\instalación"
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

EXE = ".exe" if os.name == "nt" else ""
BASE = "http://127.0.0.1:8799"


def call(path: str, body: dict | None = None) -> dict | list:
    request = urllib.request.Request(
        BASE + path,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response)


def wait_task(task: dict, minutes: float) -> None:
    deadline = time.monotonic() + minutes * 60
    last = ""
    while time.monotonic() < deadline:
        task = call(f"/api/tasks/{task['id']}")
        if task["message"] != last:
            last = task["message"]
            print("   ", task["progress"], last, flush=True)
        if task["status"] == "completed":
            return
        if task["status"] in ("failed", "canceled"):
            raise SystemExit(f"Tarea fallida: {task['error']}")
        time.sleep(1)
    raise SystemExit("La tarea no terminó a tiempo")


def main(root: Path) -> None:
    resources = root / "resources"
    ffmpeg = resources / "ffmpeg" / "bin" / f"ffmpeg{EXE}"
    backend = resources / "backend" / f"aniverse-backend{EXE}"
    work = Path(tempfile.mkdtemp(prefix="aniverse "))  # con espacio, a propósito
    # Sin el PATH del equipo de compilación: ni su Python ni su FFmpeg.
    system = os.environ.get("SystemRoot", r"C:\Windows")
    clean_path = rf"{system}\System32;{system}" if os.name == "nt" else "/usr/bin:/bin"
    env = {
        **os.environ,
        "PATH": clean_path,
        "PYTHONUTF8": "1",
        "ANIVERSE_DATA_DIR": str(work / "datos"),
        "ANIVERSE_FFMPEG_PATH": str(ffmpeg),
        "ANIVERSE_FFPROBE_PATH": str(resources / "ffmpeg" / "bin" / f"ffprobe{EXE}"),
        "ANIVERSE_PORT": "8799",
    }

    print("1. Piezas del motor", flush=True)
    subprocess.run([str(backend), "--selfcheck"], env=env, check=True, timeout=300)

    print("2. La aplicación arranca y carga la interfaz", flush=True)
    app_env = {**env, "ANIVERSE_SMOKE": "1", "ELECTRON_ENABLE_LOGGING": "1"}
    for name in ("ANIVERSE_FFMPEG_PATH", "ANIVERSE_FFPROBE_PATH"):
        del app_env[name]  # las debe encontrar ella sola
    result = subprocess.run(
        [str(root / f"AniVerse{EXE}")], env=app_env, capture_output=True, timeout=240
    )
    output = (result.stdout + result.stderr).decode("utf-8", errors="replace")
    print(output[-3000:])
    if "ANIVERSE_SMOKE_OK" not in output:
        raise SystemExit("La aplicación no llegó a mostrar la interfaz")

    print("3. Flujo completo con el motor instalado", flush=True)
    log = open(work / "motor.log", "wb")
    server = subprocess.Popen([str(backend)], env=env, stdout=log, stderr=subprocess.STDOUT)
    try:
        for _ in range(120):
            try:
                health = call("/api/health")
                break
            except OSError:
                time.sleep(1)
        else:
            raise SystemExit("El motor no responde")
        expected = json.loads((Path(__file__).parents[1] / "package.json").read_text("utf-8"))["version"]
        assert health["version"] == expected, (health, expected)
        for model in call("/api/models"):
            print("  Modelo", model["name"], flush=True)
            wait_task(call(f"/api/models/{model['name']}/download", {})["task"], 15)
        video = work / "episodio de prueba.mp4"
        subprocess.run(
            [str(ffmpeg), "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=24:d=70",
             "-f", "lavfi", "-i", "sine=frequency=300:duration=70", "-c:v", "libx264", "-preset", "ultrafast",
             "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(video)],
            check=True, timeout=120,
        )
        imported = call("/api/episodes/import", {"path": str(video)})
        wait_task(call(f"/api/episodes/{imported['episode']['id']}/auto-shorts", {"top_n": 1})["task"], 25)
        short = next(item for item in call("/api/shorts")["items"] if item["has_export_video"])
        exported = work / "datos" / "shorts" / short["id"] / "export.mp4"
        info = subprocess.run([str(ffmpeg), "-hide_banner", "-i", str(exported)], capture_output=True).stderr.decode()
        assert re.search(r"1080x1920", info), info
        print("RELEASE_SMOKE_OK", exported.stat().st_size, "bytes")
    except BaseException:
        log.flush()
        print((work / "motor.log").read_text("utf-8", errors="replace")[-6000:])
        raise
    finally:
        server.terminate()
        server.wait(30)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
