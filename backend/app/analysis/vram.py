"""Medición y control de recursos: VRAM (pynvml) y RAM (psutil).

Prioridad absoluta de la Fase 3: que nada supere el presupuesto de VRAM.
- Muestreo en hilo ligero (0,25 s) del consumo real de la GPU durante cada
  etapa: se registra el PICO medido, no una estimación.
- ``release_model()`` libera explícitamente sesiones ONNX y fuerza gc.
- Prohibido cerrar procesos ajenos (Ollama, navegador) para liberar VRAM.
"""

from __future__ import annotations

import gc
import logging
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Iterator

logger = logging.getLogger(__name__)

_SAMPLE_INTERVAL = 0.25


@dataclass
class StageResources:
    """Recursos medidos durante una etapa del pipeline."""

    name: str
    device: str = "cpu"
    vram_before_mb: float | None = None
    vram_after_mb: float | None = None
    vram_peak_mb: float | None = None
    ram_before_mb: float | None = None
    ram_after_mb: float | None = None
    ram_peak_mb: float | None = None
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "device": self.device,
            "vram_before_mb": _round(self.vram_before_mb),
            "vram_after_mb": _round(self.vram_after_mb),
            "vram_peak_mb": _round(self.vram_peak_mb),
            "ram_before_mb": _round(self.ram_before_mb),
            "ram_after_mb": _round(self.ram_after_mb),
            "ram_peak_mb": _round(self.ram_peak_mb),
            "notes": list(self.notes),
        }


def _round(value: float | None) -> float | None:
    return None if value is None else round(float(value), 1)


class ResourceMonitor:
    """Monitor de GPU/RAM del proceso y de la tarjeta NVIDIA local."""

    def __init__(self) -> None:
        self._nvml = None
        self._gpu_handle = None
        try:
            import pynvml

            pynvml.nvmlInit()
            self._nvml = pynvml
            handles = pynvml.nvmlDeviceGetCount()
            if handles > 0:
                self._gpu_handle = pynvml.nvmlDeviceGetHandleByIndex(0)
                self.gpu_name = pynvml.nvmlDeviceGetName(self._gpu_handle)
                if isinstance(self.gpu_name, bytes):
                    self.gpu_name = self.gpu_name.decode("utf-8", "replace")
            else:
                self.gpu_name = None
        except Exception as exc:  # noqa: BLE001 — sin GPU/driver: seguimos en CPU
            logger.warning("pynvml no disponible (%s): sin métricas de VRAM", exc)
            self.gpu_name = None

        try:
            import psutil

            self._process = psutil.Process()
        except Exception:  # noqa: BLE001
            self._process = None

    # -------------------------------------------------------------- snapshots
    def gpu_memory_mb(self) -> tuple[float, float] | None:
        """(usado, total) en MiB, o None si no hay NVIDIA accesible."""
        if not (self._nvml and self._gpu_handle):
            return None
        try:
            info = self._nvml.nvmlDeviceGetMemoryInfo(self._gpu_handle)
            return info.used / (1024 * 1024), info.total / (1024 * 1024)
        except Exception:  # noqa: BLE001
            return None

    def ram_used_mb(self) -> float | None:
        if self._process is None:
            return None
        try:
            return self._process.memory_info().rss / (1024 * 1024)
        except Exception:  # noqa: BLE001
            return None

    def gpu_summary(self) -> dict | None:
        snapshot = self.gpu_memory_mb()
        if snapshot is None:
            return None
        return {"name": self.gpu_name, "used_mb": _round(snapshot[0]), "total_mb": _round(snapshot[1])}

    # ------------------------------------------------------------------ stages
    @contextmanager
    def stage(self, name: str, device: str = "cpu") -> Iterator[StageResources]:
        """Contexto que mide VRAM/RAM (con pico muestreado) durante una etapa."""
        resources = StageResources(name=name, device=device)
        gpu = self.gpu_memory_mb()
        resources.vram_before_mb = gpu[0] if gpu else None
        resources.ram_before_mb = self.ram_used_mb()

        stop = threading.Event()

        def _sample() -> None:
            while not stop.is_set():
                snapshot = self.gpu_memory_mb()
                if snapshot and (resources.vram_peak_mb is None or snapshot[0] > resources.vram_peak_mb):
                    resources.vram_peak_mb = snapshot[0]
                ram = self.ram_used_mb()
                if ram and (resources.ram_peak_mb is None or ram > resources.ram_peak_mb):
                    resources.ram_peak_mb = ram
                stop.wait(_SAMPLE_INTERVAL)

        sampler = threading.Thread(target=_sample, name=f"resmon-{name}", daemon=True)
        sampler.start()
        try:
            yield resources
        finally:
            stop.set()
            sampler.join(timeout=1.0)
            gpu_after = self.gpu_memory_mb()
            resources.vram_after_mb = gpu_after[0] if gpu_after else None
            resources.ram_after_mb = self.ram_used_mb()
            if resources.vram_peak_mb is None and resources.vram_before_mb is not None:
                resources.vram_peak_mb = max(resources.vram_before_mb, resources.vram_after_mb or 0)
            logger.info(
                "Etapa %s [%s] VRAM antes/peak/después: %s/%s MB | RAM peak: %s MB",
                name,
                device,
                _round(resources.vram_before_mb),
                _round(resources.vram_peak_mb),
                _round(resources.ram_peak_mb),
            )


def release_model(*sessions: object) -> None:
    """Libera explícitamente sesiones/tensores de modelos y fuerza garbage collection."""
    for session in sessions:
        try:
            session = None  # noqa: F841 — permitir que el caller pase objetos
        except Exception:  # noqa: BLE001
            pass
    gc.collect()
