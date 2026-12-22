"""Punto de entrada del backend AniVerse.

Uso:
    .venv\\Scripts\\python.exe run.py            # servidor
    .venv\\Scripts\\python.exe run.py --selfcheck  # comprueba la instalación

El servidor escucha en 127.0.0.1. Solo si se define ANIVERSE_LAN_TOKEN (acceso
desde el móvil) tiene sentido usar ANIVERSE_HOST=0.0.0.0.
"""

from __future__ import annotations

import multiprocessing
import sys

import uvicorn

from app.config import get_settings


def selfcheck() -> int:
    """¿Están todas las piezas? Lo usa la prueba del instalador."""
    import subprocess
    from pathlib import Path

    import av  # noqa: F401
    import ctranslate2  # noqa: F401
    import cv2  # noqa: F401
    import faster_whisper
    import onnxruntime
    import scenedetect  # noqa: F401
    import tokenizers  # noqa: F401

    from app.api.routes.mobile import _PAGE
    from app.shorts.reframe import FONTS_DIR
    from app.shorts.render import resolve_binary

    settings = get_settings()
    vad = Path(faster_whisper.__file__).parent / "assets" / "silero_vad_v6.onnx"
    onnxruntime.InferenceSession(str(vad), providers=["CPUExecutionProvider"])
    missing = [str(path) for path in (_PAGE, FONTS_DIR / "Poppins-Bold.ttf") if not path.is_file()]
    if missing:
        print("SELFCHECK_FAIL faltan:", missing)
        return 1
    for binary in (settings.ffmpeg_path, settings.ffprobe_path):
        output = subprocess.run([resolve_binary(settings, binary), "-version"], capture_output=True, check=True)
        print(output.stdout.decode(errors="replace").splitlines()[0])
    filters = subprocess.run(
        [resolve_binary(settings, settings.ffmpeg_path), "-hide_banner", "-filters"], capture_output=True, check=True
    ).stdout.decode(errors="replace")
    if " ass " not in filters:
        print("SELFCHECK_FAIL FFmpeg sin subtítulos (libass)")
        return 1
    print("onnxruntime:", onnxruntime.get_available_providers())
    print("SELFCHECK_OK")
    return 0


def main() -> None:
    if "--selfcheck" in sys.argv:
        raise SystemExit(selfcheck())
    settings = get_settings()
    if settings.host not in ("127.0.0.1", "localhost", "::1") and not (settings.lan_token or settings.api_token):
        raise SystemExit("Para escuchar en la red define ANIVERSE_LAN_TOKEN: sin código no se expone la API.")
    from app.main import create_app

    uvicorn.run(create_app(), host=settings.host, port=settings.port, log_config=None)


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
