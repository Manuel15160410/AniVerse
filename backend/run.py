"""Punto de entrada del backend AniVerse.

Uso:
    .venv\\Scripts\\python.exe run.py

El servidor escucha solo en 127.0.0.1 (nunca en 0.0.0.0) para que la API
no quede expuesta a la red local ni a Internet.
"""

from __future__ import annotations

import uvicorn

from app.config import get_settings


def main() -> None:
    settings = get_settings()
    uvicorn.run(
        "app.main:create_app",
        factory=True,
        host=settings.host,
        port=settings.port,
        log_config=None,
    )


if __name__ == "__main__":
    main()
