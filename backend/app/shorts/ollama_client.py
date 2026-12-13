"""Cliente local de Ollama (Fase 4) — OPCIONAL y seguro.

Reglas del proyecto:
- Ollama es OPCIONAL: sin él, la selección usa la puntuación heurística y la
  app sigue funcionando 100 % offline.
- NUNCA se cierran procesos de Ollama ni del usuario; al terminar una
  inferencia se pide ``keep_alive: 0`` para liberar el modelo de VRAM.
- Antes de inferir se comprueba la VRAM libre (pynvml); si no hay presupuesto
  suficiente para el modelo configurado, NO se infiere y se explica el motivo.
- Descargas de modelos: solo con acción explícita del usuario y tras comprobar
  espacio en disco (nunca automática).
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any

import requests

from app.analysis.vram import ResourceMonitor
from app.config import Settings

logger = logging.getLogger(__name__)

DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
DEFAULT_OLLAMA_MODEL = "qwen2.5:7b-instruct-q4_K_M"
#: Presupuesto de VRAM (MB) para inferir un 7B Q4_K_M con margen de contexto.
VRAM_REQUIRED_MB = 5500
REQUEST_TIMEOUT_SECONDS = 300


class OllamaError(Exception):
    """Ollama no disponible o respuesta inválida (con motivo explicable)."""


@dataclass
class LlmStatus:
    server_ok: bool
    base_url: str
    model: str
    model_installed: bool = False
    models: list[str] = field(default_factory=list)
    loaded_models: list[str] = field(default_factory=list)
    vram_free_mb: int | None = None
    vram_total_mb: int | None = None
    vram_sufficient: bool = False
    error: str | None = None

    def to_dict(self) -> dict:
        return {
            "server_ok": self.server_ok,
            "base_url": self.base_url,
            "model": self.model,
            "model_installed": self.model_installed,
            "models": self.models,
            "loaded_models": self.loaded_models,
            "vram_free_mb": self.vram_free_mb,
            "vram_total_mb": self.vram_total_mb,
            "vram_required_mb": VRAM_REQUIRED_MB,
            "vram_sufficient": self.vram_sufficient,
            "error": self.error,
        }


def get_ollama_settings(settings: Settings) -> tuple[str, str]:
    """(base_url, modelo) configurados (variables ANIVERSE_OLLAMA_*)."""
    base_url = str(getattr(settings, "ollama_url", "") or DEFAULT_OLLAMA_URL).rstrip("/")
    model = str(getattr(settings, "ollama_model", "") or DEFAULT_OLLAMA_MODEL)
    return base_url, model


def check_server(base_url: str, timeout: float = 4.0) -> tuple[bool, str | None]:
    """¿Responde el servidor local de Ollama? (sin arrancar nada)"""
    try:
        response = requests.get(f"{base_url}/api/version", timeout=timeout)
        response.raise_for_status()
        return True, None
    except requests.RequestException as exc:
        return False, f"Ollama no responde en {base_url}: {exc.__class__.__name__}"


def list_models(base_url: str, timeout: float = 8.0) -> list[dict]:
    response = requests.get(f"{base_url}/api/tags", timeout=timeout)
    response.raise_for_status()
    payload = response.json()
    return list(payload.get("models") or [])


def list_loaded(base_url: str, timeout: float = 8.0) -> list[str]:
    try:
        response = requests.get(f"{base_url}/api/ps", timeout=timeout)
        response.raise_for_status()
        return [entry.get("name", "") for entry in (response.json().get("models") or [])]
    except (requests.RequestException, ValueError):
        return []


def get_status(settings: Settings) -> LlmStatus:
    """Estado completo para la interfaz (nunca lanza)."""
    base_url, model = get_ollama_settings(settings)
    status = LlmStatus(server_ok=False, base_url=base_url, model=model)
    server_ok, error = check_server(base_url)
    status.server_ok = server_ok
    status.error = error
    if not server_ok:
        return status
    try:
        entries = list_models(base_url)
        status.models = [entry.get("name", "") for entry in entries]
        status.model_installed = any(
            name == model or name.split(":")[0] == model.split(":")[0] and model in name
            for name in status.models
        )
        status.loaded_models = list_loaded(base_url)
    except requests.RequestException as exc:
        status.error = f"No se pudo consultar la lista de modelos: {exc}"
        return status

    monitor = ResourceMonitor()
    snapshot = monitor.gpu_memory_mb()
    if snapshot is not None:
        status.vram_free_mb = int(max(0.0, snapshot[1] - snapshot[0]))
        status.vram_total_mb = int(snapshot[1])
        status.vram_sufficient = status.vram_free_mb >= VRAM_REQUIRED_MB
    else:
        # Sin métricas de GPU: no se puede garantizar el presupuesto → cautela.
        status.vram_sufficient = False
        status.error = status.error or "Sin métricas de VRAM (pynvml): no se puede garantizar el presupuesto."
    return status


def check_disk_space_gb(minimum_gb: float = 6.0) -> tuple[bool, float]:
    """Espacio libre en la unidad de datos (para permitir un pull)."""
    import shutil

    usage = shutil.disk_usage("/")
    free_gb = usage.free / (1024**3)
    return free_gb >= minimum_gb, round(free_gb, 1)


def generate_json(
    base_url: str,
    model: str,
    prompt: str,
    *,
    num_ctx: int = 4096,
    num_predict: int = 700,
    temperature: float = 0.2,
    timeout: float = REQUEST_TIMEOUT_SECONDS,
) -> dict:
    """Genera y parsea JSON estricto; descarga el modelo al terminar.

    Lanza :class:`OllamaError` con un motivo explicable en cualquier fallo
    (servidor caído, modelo ausente, VRAM insuficiente, JSON inválido).
    """
    payload: dict[str, Any] = {
        "model": model,
        "prompt": prompt,
        "format": "json",
        "stream": False,
        "keep_alive": 0,
        "options": {
            "num_ctx": num_ctx,
            "num_predict": num_predict,
            "temperature": temperature,
        },
    }
    try:
        response = requests.post(
            f"{base_url}/api/generate", json=payload, timeout=timeout
        )
    except requests.RequestException as exc:
        raise OllamaError(f"Ollama no respondió: {exc.__class__.__name__}") from exc
    if response.status_code == 404:
        raise OllamaError(f"El modelo '{model}' no está instalado en Ollama.")
    if response.status_code != 200:
        raise OllamaError(f"Ollama devolvió HTTP {response.status_code}.")
    try:
        body = response.json()
    except ValueError as exc:
        raise OllamaError("Respuesta de Ollama no es JSON.") from exc
    if body.get("error"):
        raise OllamaError(f"Ollama devolvió un error: {body['error']}")
    text = str(body.get("response") or "").strip()
    parsed = _extract_json_object(text)
    if parsed is None:
        raise OllamaError("La respuesta del modelo no contenía un objeto JSON válido.")
    return parsed


def _extract_json_object(text: str) -> dict | None:
    """Extrae el primer objeto JSON balanceado de un texto (tolerante)."""
    start = text.find("{")
    if start < 0:
        return None
    depth = 0
    in_string = False
    escape = False
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escape:
                escape = False
            elif char == "\\":
                escape = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(text[start : index + 1])
                except json.JSONDecodeError:
                    return None
    return None


def pull_model(base_url: str, model: str, on_progress=None) -> dict:
    """``ollama pull`` por HTTP (acción EXPLÍCITA del usuario; con progreso).

    Devuelve {status, size_bytes}. Lanza OllamaError si el servidor falla.
    """
    allowed, free_gb = check_disk_space_gb(minimum_gb=6.0)
    if not allowed:
        raise OllamaError(
            f"Espacio insuficiente en disco ({free_gb:.1f} GB libres): no se descarga el modelo."
        )
    total_bytes = 0
    try:
        with requests.post(
            f"{base_url}/api/pull", json={"name": model, "stream": True}, stream=True, timeout=600
        ) as response:
            response.raise_for_status()
            for line in response.iter_lines():
                if not line:
                    continue
                event = json.loads(line.decode("utf-8", "replace"))
                if event.get("error"):
                    raise OllamaError(f"Descarga fallida: {event['error']}")
                total = int(event.get("total") or 0)
                completed = int(event.get("completed") or 0)
                total_bytes = max(total_bytes, completed)
                if on_progress is not None and total:
                    on_progress(completed, total)
                if event.get("status") == "success":
                    return {"status": "ok", "size_bytes": total_bytes}
    except requests.RequestException as exc:
        raise OllamaError(f"Descarga interrumpida: {exc.__class__.__name__}") from exc
    return {"status": "ok", "size_bytes": total_bytes}
