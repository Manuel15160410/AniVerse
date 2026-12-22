"""Fixtures compartidas de las pruebas del backend.

Las pruebas usan:
- Un directorio de datos temporal (ANIVERSE_DATA_DIR) por prueba.
- Videos SINTÉTICOS generados con ffmpeg local (lavfi): no se necesita
  ningún archivo de ejemplo y las pruebas ejercitan ffprobe real.
- Si ffmpeg no está disponible, las pruebas de metadatos se omiten (skip).
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi.testclient import TestClient  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.main import create_app  # noqa: E402

FFMPEG_BINARY = shutil.which("ffmpeg")
FFPROBE_BINARY = shutil.which("ffprobe")

#: Extensión → códecs aceptables por defecto para el contenedor.
_CREATION_FLAGS = 0x08000000 if sys.platform == "win32" else 0


def _make_video(
    output: Path,
    *,
    seconds: float = 2.0,
    width: int = 640,
    height: int = 360,
    fps: int = 30,
) -> Path:
    """Genera un vídeo de prueba con patrón y audio (ffmpeg real)."""
    assert FFMPEG_BINARY, "ffmpeg es necesario para las pruebas de importación"
    output.parent.mkdir(parents=True, exist_ok=True)
    command = [
        FFMPEG_BINARY,
        "-y",
        "-v", "error",
        "-f", "lavfi",
        "-i", f"testsrc2=size={width}x{height}:rate={fps}:duration={seconds}",
        "-f", "lavfi",
        "-i", f"sine=frequency=440:duration={seconds}",
        "-shortest",
        str(output),
    ]
    result = subprocess.run(
        command, capture_output=True, text=True, timeout=60, creationflags=_CREATION_FLAGS
    )
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg no pudo crear el vídeo de prueba: {result.stderr[:300]}")
    return output


@pytest.fixture()
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Directorio de datos aislado + ajustes recargados."""
    target = tmp_path / "data"
    monkeypatch.setenv("ANIVERSE_DATA_DIR", str(target))
    get_settings.cache_clear()
    yield target
    get_settings.cache_clear()


@pytest.fixture()
def client(data_dir: Path):
    """Cliente de API con aplicación recién creada (lifespan activo)."""
    app = create_app()
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def video_factory(tmp_path: Path) -> Callable[..., Path]:
    """Fábrica de vídeos sintéticos dentro del directorio temporal."""
    media_root = tmp_path / "media"

    def factory(
        name: str = "episodio_01.mp4",
        *,
        seconds: float = 2.0,
        width: int = 640,
        height: int = 360,
        fps: int = 30,
    ) -> Path:
        return _make_video(
            media_root / name, seconds=seconds, width=width, height=height, fps=fps
        )

    return factory


@pytest.fixture(scope="session")
def require_ffmpeg():
    if not (FFMPEG_BINARY and FFPROBE_BINARY):
        pytest.skip("ffmpeg/ffprobe no están disponibles en este entorno")


@pytest.fixture()
def require_models(data_dir):
    """Enlaza los modelos reales del proyecto (hardlinks por archivo, sin copia)
    al directorio de datos temporal de la prueba; omite si no están descargados."""
    project_models = Path(__file__).resolve().parents[2] / "data" / "models"
    if not project_models.is_dir() or not any(project_models.iterdir()):
        pytest.skip("Modelos de análisis no descargados aún (data/models/*)")

    required = {
        "transnetv2": ["transnetv2.onnx"],
        "wd14-vit-v3": ["model.onnx", "selected_tags.csv"],
        "siglip-base-16-224": ["vision_model.onnx", "text_model.onnx", "tokenizer.json", "preprocessor_config.json"],
        "faster-whisper-large-v3-turbo": ["config.json", "model.bin", "preprocessor_config.json", "tokenizer.json", "vocabulary.json"],
        "silero-vad": ["silero_vad.onnx"],
    }
    for name, file_names in required.items():
        for file_name in file_names:
            source = project_models / name / file_name
            if not source.is_file():
                pytest.skip(f"Modelo {name}/{file_name} no disponible")
            destination_dir = data_dir / "models" / name
            destination_dir.mkdir(parents=True, exist_ok=True)
            destination = destination_dir / file_name
            if not destination.exists():
                try:
                    destination.hardlink_to(source)  # mismo volumen: instantáneo
                except OSError:  # pragma: no cover — volúmenes distintos: copia
                    import shutil

                    shutil.copy2(source, destination)

    from app.config import get_settings

    get_settings.cache_clear()
    yield data_dir / "models"
    get_settings.cache_clear()


@pytest.fixture()
def project(client):
    response = client.post("/api/projects", json={"name": "Serie de prueba"})
    assert response.status_code == 201, response.text
    return response.json()


def wait_task(client: TestClient, task_id: str, *, timeout: float = 60.0) -> dict:
    """Espera a que la tarea termine (polling; el worker corre en el portal)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        response = client.get(f"/api/tasks/{task_id}")
        assert response.status_code == 200, response.text
        task = response.json()
        if task["status"] in {"completed", "failed", "canceled"}:
            return task
        time.sleep(0.15)
    raise AssertionError(f"La tarea {task_id} no terminó en {timeout} s")
