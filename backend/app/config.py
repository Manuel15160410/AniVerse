"""Configuración central del backend.

Todas las opciones se leen de variables de entorno con prefijo ``ANIVERSE_``
(por ejemplo ``ANIVERSE_PORT``). Nunca se requiere conexión a Internet.

Nota sobre rutas de Windows: todo lo relacionado con archivos se maneja con
``pathlib.Path`` resuelto a ruta absoluta; SQLite y FFmpeg reciben rutas
correctamente formadas para unidades con letra (``C:\\...``).
"""

from __future__ import annotations

import os
import sys
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from app import APP_NAME, APP_VERSION  # noqa: F401  (reexportado por compatibilidad)

API_PREFIX = "/api"

#: Extensiones de vídeo aceptadas por el importador (Fase 2).
ALLOWED_VIDEO_EXTENSIONS: frozenset[str] = frozenset({".mp4", ".mkv", ".avi", ".mov"})

#: Música de fondo que el usuario puede mezclar en un Short.
ALLOWED_AUDIO_EXTENSIONS: frozenset[str] = frozenset({".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus"})


def _default_data_dir() -> Path:
    """Directorio de datos por defecto.

    - Aplicación empaquetada (Electron + backend congelado): %LOCALAPPDATA%\\AniVerse
    - Desarrollo: carpeta ``data/`` del proyecto (junto a ``backend/``).
    La variable ``ANIVERSE_DATA_DIR`` siempre tiene prioridad (la aplica
    pydantic-settings al construir ``Settings``).
    """
    if getattr(sys, "frozen", False):
        base = os.environ.get("LOCALAPPDATA")
        if base:
            return Path(base) / "AniVerse"
    return Path(__file__).resolve().parents[2] / "data"


class Settings(BaseSettings):
    """Ajustes de la aplicación, sobrescribibles por entorno."""

    model_config = SettingsConfigDict(env_prefix="ANIVERSE_", extra="ignore")

    # Red: por defecto solo localhost, con token opcional.
    host: str = "127.0.0.1"
    port: int = 8791
    allowed_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    api_token: str = ""  # si se define, todas las rutas /api exigen Bearer token

    # Código para el móvil (Fase 5): si se define, los demás equipos de la red
    # pueden usar una parte de la API con él. Vacío = sin acceso remoto.
    lan_token: str = ""

    # Almacenamiento.
    data_dir: Path = Field(default_factory=_default_data_dir)

    # Modelos de análisis (Fase 3): por defecto data_dir/models. Puede
    # compartirse entre instalaciones (p. ej. desarrollo + escritorio) con
    # ANIVERSE_MODELS_DIR.
    models_dir: Path | None = None

    # Binarios de FFmpeg (nombre en PATH o ruta absoluta).
    ffmpeg_path: str = "ffmpeg"
    ffprobe_path: str = "ffprobe"

    # Ollama local (Fase 4): OPCIONAL; sin él se usa la puntuación heurística.
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen2.5:7b-instruct-q4_K_M"
    ollama_enabled: bool = True

    # Límites del listado (evita respuestas gigantes).
    max_page_size: int = 200

    @property
    def db_path(self) -> Path:
        return self.data_dir / "aniverse.db"

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    @property
    def thumbnails_dir(self) -> Path:
        return self.data_dir / "thumbnails"

    @property
    def models_path(self) -> Path:
        """Ruta efectiva de los modelos locales (override o data_dir/models)."""
        return self.models_dir if self.models_dir is not None else self.data_dir / "models"

    @property
    def tmp_dir(self) -> Path:
        """Directorio temporal de análisis (se limpia tras cada trabajo)."""
        return self.data_dir / "tmp"

    @property
    def shorts_dir(self) -> Path:
        """Raíz de archivos generados por la Fase 4 (previews, subtítulos…)."""
        return self.data_dir / "shorts"

    @property
    def allowed_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.allowed_origins.split(",") if origin.strip()]

    def ensure_dirs(self) -> None:
        """Crea la estructura de directorios de datos si falta."""
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        self.thumbnails_dir.mkdir(parents=True, exist_ok=True)
        self.models_path.mkdir(parents=True, exist_ok=True)
        self.tmp_dir.mkdir(parents=True, exist_ok=True)
        self.shorts_dir.mkdir(parents=True, exist_ok=True)


@lru_cache
def get_settings() -> Settings:
    """Instancia única de ajustes (cacheada; ``cache_clear`` en pruebas)."""
    return Settings()
