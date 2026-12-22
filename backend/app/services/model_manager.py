"""Administrador local de modelos (Fase 3).

- Catálogo declarativo con procedencia, licencia, runtime y memoria.
- Descarga con verificación de tamaño ANTES de bajar (HEAD) y SHA-256 en
  streaming durante la descarga; manifiesto local por modelo.
- Los modelos viven en ``data/models/<nombre>/`` (nunca fuera de AniVerse).
- Una vez descargados, todo funciona offline (``local_files_only`` en
  faster-whisper y rutas locales en ONNX).
- Sin servicios de inferencia remota.
"""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
from dataclasses import dataclass
from pathlib import Path

import requests
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.core.errors import AppError
from app.db.models import ModelRegistry, utcnow

logger = logging.getLogger(__name__)

_HF_BASE = "https://huggingface.co/{repo}/resolve/{revision}/{path}"


@dataclass(frozen=True)
class ModelFile:
    path: str  # ruta dentro del repo
    expected_size: int | None  # verificado por HEAD antes de descargar
    output_name: str  # nombre local (misma carpeta del modelo)
    sha256: str  # huella fijada en el código; la descarga debe coincidir
    download_url: str | None = None  # si se define, URL absoluta (fuera del template HF)


@dataclass(frozen=True)
class ModelSpec:
    name: str
    repo: str
    revision: str  # commit fijado: el contenido no puede cambiar por sorpresa
    license: str
    license_notes: str
    source_url: str
    runtime: str
    memory_requirement_mb: int
    purpose: str
    files: tuple[ModelFile, ...]


WHISPER_MODEL = "faster-whisper-large-v3-turbo"
#: Modelo anterior: se aprovecha si ya estaba descargado y falta el nuevo.
LEGACY_WHISPER_MODEL = "faster-whisper-medium"


MODEL_CATALOG: tuple[ModelSpec, ...] = (
    ModelSpec(
        name="transnetv2",
        repo="elya5/transnetv2",
        revision="e1cfcb717af91e41ffb84b5fd851505682c576ee",
        license="MIT",
        license_notes="Conversión ONNX del repo original soCzech/TransNetV2 (MIT).",
        source_url="https://huggingface.co/elya5/transnetv2",
        runtime="onnxruntime (DirectML/CPU)",
        memory_requirement_mb=400,
        purpose="Detección de cortes de cámara.",
        files=(ModelFile("transnetv2.onnx", 31_300_000, "transnetv2.onnx", "c4d54a682bace32f25136ef83ca2c9d403e8f8193775efeb995172a0d95a8e0c"),),
    ),
    ModelSpec(
        name="wd14-vit-v3",
        repo="SmilingWolf/wd-vit-tagger-v3",
        revision="7f6b584d0bd3f55c4531f14ba3d4761b2bccdc0f",
        license="Apache-2.0",
        license_notes="Pesos marcados Apache-2.0 en la model card; entrenado con Danbooru (procedencia de datos no aclarada por el autor).",
        source_url="https://huggingface.co/SmilingWolf/wd-vit-tagger-v3",
        runtime="onnxruntime (DirectML/CPU)",
        memory_requirement_mb=800,
        purpose="Etiquetas visuales anime (general/personaje/acción).",
        files=(
            ModelFile("model.onnx", 378_536_310, "model.onnx", "35f23693620b668f4d53fd3c62bf65e40af739bc52c7eb0fbc49258b58d065b6"),
            ModelFile("selected_tags.csv", 308_468, "selected_tags.csv", "298633d94d0031d2081c0893f29c82eab7f0df00b08483ba8f29d1e979441217"),
        ),
    ),
    ModelSpec(
        name="siglip-base-16-224",
        repo="Xenova/siglip-base-patch16-224",
        revision="4649052661e53c7000355844105f8a1792088239",
        license="Apache-2.0",
        license_notes="Conversión ONNX del modelo Google SigLIP base (Apache-2.0).",
        source_url="https://huggingface.co/Xenova/siglip-base-patch16-224",
        runtime="onnxruntime (DirectML/CPU)",
        memory_requirement_mb=1200,
        purpose="Señales semánticas relativas por categoría.",
        files=(
            ModelFile("onnx/vision_model.onnx", 371_819_850, "vision_model.onnx", "f89d41bac7f4d4b87e010a467d93f98689d708916ed22f5a07f96fdfa26f475f"),
            ModelFile("onnx/text_model.onnx", 441_332_132, "text_model.onnx", "3aa7fdbd20eaa8740cce17bf82913de641fcb632a768fed59f661cdcd0c32553"),
            ModelFile("tokenizer.json", 2_398_744, "tokenizer.json", "4a17c975210be5ab4c36b47d8dae4eefb866dbfb1e676e394aad85dc30a3ae08"),
            ModelFile("preprocessor_config.json", 368, "preprocessor_config.json", "21ee046a8a52a65e5f9c177bf840bfb39ea66c9c54cf2760630efd58e0a3ec80"),
        ),
    ),
    ModelSpec(
        name="faster-whisper-large-v3-turbo",
        repo="deepdml/faster-whisper-large-v3-turbo-ct2",
        revision="4df90f75321148c3a29a9e2351b7ddf8f5b115a8",
        license="MIT",
        license_notes="Whisper large-v3-turbo de OpenAI (MIT) convertido a CTranslate2.",
        source_url="https://huggingface.co/deepdml/faster-whisper-large-v3-turbo-ct2",
        runtime="CTranslate2 CPU int8",
        memory_requirement_mb=1800,
        purpose="Transcripción local con timestamps (idioma original).",
        files=(
            ModelFile("config.json", 2_263, "config.json", "b0253ea6c0d3bea6b1e19e91a02acfd3b53f4467362efcb5a3e6b16c9b3a9b7e"),
            ModelFile("model.bin", 1_617_884_929, "model.bin", "e76620f83d5f5b69efd3d87e3dc180c1bd21df9fbebacfd4335e5e1efcc018da"),
            ModelFile("preprocessor_config.json", 340, "preprocessor_config.json", "7ccc62c6f2765af1f3b46c00c9b5894426835a05021c8b9c01eecb6dfb542711"),
            ModelFile("tokenizer.json", 2_710_337, "tokenizer.json", "297b13372ac43916285644fb9687add3cc62ee2a1adb60da3dc25cc94c1871fd"),
            ModelFile("vocabulary.json", 1_068_114, "vocabulary.json", "c69260f2ab26d659b7c398f9a2b2b48ed0df16c3b47d7326782fd9cba71690c1"),
        ),
    ),
    ModelSpec(
        name="silero-vad",
        repo="snakers4/silero-vad (GitHub raw)",
        revision="446da2ad95fc90d67a3b12e12ea3f5410b9b3ec4",
        license="MIT",
        license_notes="Código y pesos MIT (snakers4/silero-vad). El espejo de Hugging Face devuelve 401; se usa el archivo raw oficial del repositorio GitHub. Alternativa sin descarga: faster-whisper incluye assets/silero_vad_v6.onnx.",
        source_url="https://github.com/snakers4/silero-vad",
        runtime="onnxruntime CPU",
        memory_requirement_mb=100,
        purpose="Segmentos con voz (VAD).",
        files=(
            ModelFile(
                "src/silero_vad/data/silero_vad.onnx",
                2_204_103,
                "silero_vad.onnx",
                "f6f4407b41e05e277e7f5cfd9b9ae957b1dfe763c6076a934734c0b448e09b31",
                download_url="https://raw.githubusercontent.com/snakers4/silero-vad/446da2ad95fc90d67a3b12e12ea3f5410b9b3ec4/src/silero_vad/data/silero_vad.onnx",
            ),
        ),
    ),
)


def get_spec(name: str) -> ModelSpec:
    for spec in MODEL_CATALOG:
        if spec.name == name:
            return spec
    raise AppError(404, "model_not_found", f"Modelo desconocido: {name}")


def model_dir(settings: Settings, name: str) -> Path:
    return settings.models_path / name


def catalog_status(settings: Settings, db: Session) -> list[dict]:
    """Estado del catálogo (registro DB + archivos reales en disco)."""
    rows = {row.name: row for row in db.scalars(select(ModelRegistry)).all()}
    result: list[dict] = []
    for spec in MODEL_CATALOG:
        directory = model_dir(settings, spec.name)
        files_present = all((directory / file.output_name).is_file() for file in spec.files)
        total_expected = sum(file.expected_size or 0 for file in spec.files)
        size_on_disk = sum(
            (directory / file.output_name).stat().st_size
            for file in spec.files
            if (directory / file.output_name).is_file()
        )
        row = rows.get(spec.name)
        result.append(
            {
                "name": spec.name,
                "purpose": spec.purpose,
                "license": spec.license,
                "license_notes": spec.license_notes,
                "source_url": spec.source_url,
                "runtime": spec.runtime,
                "memory_requirement_mb": spec.memory_requirement_mb,
                "expected_size_bytes": total_expected,
                "size_on_disk_bytes": size_on_disk,
                "installed": files_present and size_on_disk > 0,
                "status": row.status if row else ("ready" if files_present else "missing"),
                "version": row.version if row else None,
                "sha256": row.sha256 if row else None,
                "local_path": str(directory) if directory.exists() else None,
                "error": row.error if row else None,
            }
        )
    return result


def _head_size(url: str) -> int | None:
    """Tamaño remoto vía HEAD; si no hay content-length, GET de rango 0-0."""
    try:
        response = requests.head(url, allow_redirects=True, timeout=15)
        length = response.headers.get("content-length")
        if length and int(length) > 1000:
            return int(length)
    except requests.RequestException:
        pass
    try:
        response = requests.get(url, headers={"Range": "bytes=0-0"}, allow_redirects=True, timeout=15)
        content_range = response.headers.get("content-range")  # "bytes 0-0/2204103"
        if content_range and "/" in content_range:
            return int(content_range.rsplit("/", 1)[-1])
    except requests.RequestException:
        return None
    return None


_DOWNLOAD_RETRIES = 3


def _download_file(url: str, partial: Path, expected_size: int | None, progress) -> int:  # noqa: ANN001
    """Descarga en streaming con reintentos; devuelve el tamaño final."""
    last_error: Exception | None = None
    for attempt in range(1, _DOWNLOAD_RETRIES + 1):
        try:
            response = requests.get(url, stream=True, timeout=60, allow_redirects=True)
            response.raise_for_status()
            digest_size = 0
            with open(partial, "wb") as handle:
                for block in response.iter_content(chunk_size=1024 * 1024):
                    handle.write(block)
                    digest_size += len(block)
                    if progress:
                        progress(digest_size, expected_size)
            return digest_size
        except (requests.RequestException, OSError) as exc:
            last_error = exc
            logger.warning("Descarga intento %d/%d falló: %s", attempt, _DOWNLOAD_RETRIES, exc)
            partial.unlink(missing_ok=True)
            if attempt < _DOWNLOAD_RETRIES:
                import time

                time.sleep(2 * attempt)
    raise AppError(502, "download_failed", f"La descarga falló tras {_DOWNLOAD_RETRIES} intentos: {last_error}")


def _sha256_of(path: Path, *, chunk: int = 1024 * 1024, progress=None) -> str:  # noqa: ANN001
    digest = hashlib.sha256()
    size = path.stat().st_size
    with open(path, "rb") as handle:
        done = 0
        while True:
            block = handle.read(chunk)
            if not block:
                break
            digest.update(block)
            done += len(block)
            if progress:
                progress(done, size)
    return digest.hexdigest()


def download_model(settings: Settings, name: str, *, progress=None) -> dict:  # noqa: ANN001
    """Descarga verificada de un modelo (tamaño previo + SHA-256 en streaming)."""
    spec = get_spec(name)
    directory = model_dir(settings, spec.name)
    directory.mkdir(parents=True, exist_ok=True)

    total_expected = sum(file.expected_size or 0 for file in spec.files)
    free = shutil.disk_usage(directory).free
    if free < max(total_expected * 1.2, 500_000_000):
        raise AppError(
            507,
            "insufficient_disk",
            f"Espacio insuficiente: se necesitan ~{total_expected / 1e9:.2f} GB y hay {free / 1e9:.2f} GB.",
        )

    manifest: dict[str, dict] = {}
    total_size = 0
    for file in spec.files:
        url = file.download_url or _HF_BASE.format(repo=spec.repo, revision=spec.revision, path=file.path)
        remote_size = _head_size(url)
        if file.expected_size and remote_size and abs(remote_size - file.expected_size) / file.expected_size > 0.01:
            raise AppError(
                409,
                "model_size_mismatch",
                f"El tamaño remoto de {file.path} ({remote_size} B) difiere del esperado "
                f"({file.expected_size} B). Descarga cancelada por seguridad.",
            )
        destination = directory / file.output_name
        partial = destination.with_suffix(destination.suffix + ".part")
        progress_total = remote_size or file.expected_size
        actual = _download_file(url, partial, progress_total, progress=progress)
        digest = hashlib.sha256()
        with open(partial, "rb") as handle:
            for block in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(block)
        if file.expected_size and abs(actual - file.expected_size) / file.expected_size > 0.01:
            partial.unlink(missing_ok=True)
            raise AppError(
                409,
                "model_size_mismatch",
                f"Tamaño descargado de {file.path} ({actual} B) no coincide con el esperado.",
            )
        if digest.hexdigest() != file.sha256:
            partial.unlink(missing_ok=True)
            raise AppError(
                409,
                "model_hash_mismatch",
                f"La huella SHA-256 de {file.path} no coincide con la esperada: descarga descartada.",
            )
        partial.replace(destination)
        manifest[file.output_name] = {"size": actual, "sha256": digest.hexdigest(), "repo_path": file.path}
        total_size += actual
        logger.info("Modelo %s: %s descargado (%d B, sha256 %s…)", name, file.output_name, actual, digest.hexdigest()[:12])

    manifest_path = directory / "manifest.json"
    manifest_path.write_text(
        json.dumps({"name": name, "repo": spec.repo, "license": spec.license, "files": manifest}, indent=2),
        encoding="utf-8",
    )
    registry_sha = hashlib.sha256(manifest_path.read_bytes()).hexdigest()

    return {
        "name": name,
        "size_bytes": total_size,
        "sha256": registry_sha,
        "local_path": str(directory),
        "files": manifest,
    }


def upsert_registry(db: Session, name: str, result: dict, *, status: str = "ready", error: str | None = None) -> None:
    spec = get_spec(name)
    row = db.scalar(select(ModelRegistry).where(ModelRegistry.name == name))
    if row is None:
        row = ModelRegistry(name=name)
        db.add(row)
    row.version = spec.source_url.rsplit("/", 1)[-1]
    row.source_url = spec.source_url
    row.license = spec.license
    row.license_notes = spec.license_notes
    row.runtime = spec.runtime
    row.memory_requirement_mb = spec.memory_requirement_mb
    row.size_bytes = result.get("size_bytes") if result else None
    row.sha256 = result.get("sha256") if result else row.sha256
    row.local_path = result.get("local_path") if result else row.local_path
    row.status = status
    row.error = error
    row.updated_at = utcnow()
    db.commit()


def ensure_defaults(db: Session) -> None:
    """Crea la configuración de análisis por defecto si no existe."""
    from app.analysis.scoring import DEFAULT_WEIGHTS
    from app.db.models import AnalysisConfig

    existing = db.scalar(select(AnalysisConfig).where(AnalysisConfig.is_default.is_(True)))
    if existing is None:
        db.add(
            AnalysisConfig(
                name="Por defecto (Fase 3)",
                is_default=True,
                weights_json=dict(DEFAULT_WEIGHTS),
                thresholds_json={
                    "wd14_threshold": 0.35,
                    "min_scene_seconds": 1.0,
                    "max_scene_seconds": 12.0,
                    "scene_sample_fps": 2.0,
                    "frames_per_scene": 8,
                    "vram_limit_mb": 6100,
                },
                options_json={
                    "language": "auto",
                    "whisper_model": WHISPER_MODEL,
                    "whisper_compute": "int8",
                    "scene_detector": "auto",
                },
            )
        )
        db.commit()
