"""Configuración de registros (logging) del backend.

- Consola: formato legible para desarrollo.
- Archivo rotativo: ``<data_dir>/logs/aniverse.log`` (2 MB x 5 copias).

No se envía ningún registro a servicios externos (cero telemetría).
"""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler

from app.config import Settings

_LOG_FORMAT = "%(asctime)s | %(levelname)-7s | %(name)s | %(message)s"
_ROOT_LOGGER = logging.getLogger()


def configure_logging(settings: Settings) -> None:
    """Instala los manejadores de la aplicación (idempotente por proceso)."""
    settings.ensure_dirs()

    # Reinicia los manejadores propios para permitir reconfiguración en pruebas.
    for handler in list(_ROOT_LOGGER.handlers):
        _ROOT_LOGGER.removeHandler(handler)
        handler.close()

    console = logging.StreamHandler()
    console.setFormatter(logging.Formatter(_LOG_FORMAT))

    file_handler = RotatingFileHandler(
        settings.logs_dir / "aniverse.log",
        maxBytes=2_000_000,
        backupCount=5,
        encoding="utf-8",
    )
    file_handler.setFormatter(logging.Formatter(_LOG_FORMAT))

    _ROOT_LOGGER.setLevel(logging.INFO)
    _ROOT_LOGGER.addHandler(console)
    _ROOT_LOGGER.addHandler(file_handler)

    # Ruido de librerías: warnings solamente.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)
