"""Validación de seguridad para archivos multimedia y solicitudes.

Modelo de amenaza (Fase 2, app local):
- El frontend envía una ruta de archivo para importar por referencia.
- Nunca se ejecuta el archivo multimedia ni se interpreta como programa.
- Solo se aceptan rutas locales de disco con extensiones de vídeo conocidas;
  se rechazan URLs, rutas UNC de red, rutas relativas y nombres reservados
  de Windows (CON, NUL, ...).
- FFmpeg/ffprobe se invocan sin shell (lista de argumentos), con tiempo
  máximo de espera y sin cargar el vídeo completo en RAM.
"""

from __future__ import annotations

import re
from pathlib import Path

from app.config import ALLOWED_AUDIO_EXTENSIONS, ALLOWED_VIDEO_EXTENSIONS
from app.core.errors import AppError

#: Nombres reservados de Windows que no deben usarse ni siquiera como nombre.
_WINDOWS_RESERVED = re.compile(
    r"^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(\..*)?$", re.IGNORECASE
)

#: Caracteres de control y comodines no válidos en una ruta local.
#: (El ':' se valida aparte: solo se permite como separador de la unidad.)
_FORBIDDEN_CHARS = re.compile(r'[<>"|?*\x00-\x1f]')

MAX_PATH_LENGTH = 500


def _contains_forbidden_chars(candidate: str) -> bool:
    """Detecta comodines/caracteres de control, permitiendo 'C:' de unidad."""
    remainder = candidate
    if (
        len(candidate) >= 2
        and candidate[0].isalpha()
        and candidate[1] == ":"
    ):
        remainder = candidate[2:]
    if ":" in remainder:
        return True
    return bool(_FORBIDDEN_CHARS.search(remainder))


def validate_video_source(path_str: str) -> Path:
    """Valida y resuelve la ruta de un vídeo a importar."""
    return _validate_media_source(path_str, ALLOWED_VIDEO_EXTENSIONS)


def validate_audio_source(path_str: str) -> Path:
    """Valida y resuelve la ruta de una música de fondo."""
    return _validate_media_source(path_str, ALLOWED_AUDIO_EXTENSIONS)


def _validate_media_source(path_str: str, allowed_extensions: frozenset[str]) -> Path:
    """Valida y resuelve la ruta de un archivo multimedia local.

    Devuelve la ruta absoluta resuelta. Lanza :class:`AppError` con códigos
    estables si la ruta no es segura o no existe.
    """
    if not isinstance(path_str, str) or not path_str.strip():
        raise AppError(400, "invalid_path", "La ruta del archivo está vacía.")

    candidate = path_str.strip().strip('"')

    if len(candidate) > MAX_PATH_LENGTH:
        raise AppError(400, "invalid_path", "La ruta excede la longitud máxima permitida.")

    if "://" in candidate:
        raise AppError(
            400,
            "invalid_path",
            "No se permiten URLs ni rutas de red: la aplicación funciona 100% local.",
        )

    if candidate.startswith("\\\\"):
        raise AppError(
            400,
            "invalid_path",
            "No se permiten rutas UNC de red (\\\\servidor\\...). Usa un disco local.",
        )

    if _contains_forbidden_chars(candidate):
        raise AppError(400, "invalid_path", "La ruta contiene caracteres no válidos.")

    path = Path(candidate)

    if not path.is_absolute():
        raise AppError(
            400,
            "invalid_path",
            "La ruta debe ser absoluta (por ejemplo C:\\Videos\\episodio.mkv).",
        )

    extension = path.suffix.lower()
    if extension not in allowed_extensions:
        allowed = ", ".join(sorted(allowed_extensions))
        raise AppError(
            400,
            "unsupported_extension",
            f"Extensión '{extension or '(sin extensión)'}' no admitida. Permitidas: {allowed}.",
        )

    if _WINDOWS_RESERVED.match(path.stem):
        raise AppError(400, "invalid_path", "El nombre del archivo usa un nombre reservado de Windows.")

    try:
        resolved = path.resolve(strict=False)
    except OSError as exc:  # unidades inexistentes, permisos, etc.
        raise AppError(400, "invalid_path", f"No se pudo resolver la ruta: {exc}") from exc

    if not resolved.is_file():
        raise AppError(404, "file_not_found", "El archivo no existe en la ruta indicada.")

    return resolved


def sanitize_title(title: str | None, fallback: str) -> str:
    """Título seguro para la biblioteca: sin saltos de línea y con límite."""
    base = (title or fallback).strip()
    base = re.sub(r"[\x00-\x1f\r\n\t]+", " ", base).strip()
    return base[:300] or fallback[:300]


def sanitize_file_stem(path: Path) -> str:
    """Nombre base del archivo, saneado, para usar como título por defecto."""
    return sanitize_title(path.stem, path.stem[:60])
