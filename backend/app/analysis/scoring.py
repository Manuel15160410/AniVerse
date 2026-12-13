"""Puntuación heurística explicable (0-100) por escena.

- Entrada: señales NORMALIZADAS dentro del episodio (percentil 0-1; la
  normalización relativa ocurre en ``fusion.py``).
- Salida: puntuación + desglose {señal: {normalizado, peso, contribución}}.
- Pesos configurables (AnalysisConfig); se re-normalizan a suma 1 y se
  registra la suma original si difiere.
- NO se declara probabilidad de viralidad: es una heurística de interés
  relativo dentro del episodio (así se etiqueta en la interfaz).
"""

from __future__ import annotations

from typing import Any

#: Pesos por defecto (suman 1.0). Documentados en el informe y la interfaz.
DEFAULT_WEIGHTS: dict[str, float] = {
    "motion": 0.22,        # movimiento visual normalizado
    "wd14_action": 0.24,   # evidencia de acción/efectos en etiquetas anime
    "semantic": 0.22,      # mejor categoría SigLIP relevante (acción/drama)
    "audio": 0.14,         # energía de audio normalizada
    "dialog": 0.10,        # densidad de diálogo transcrito
    "duration": 0.08,      # duración útil para un clip corto
}

SIGNAL_LABELS_ES = {
    "motion": "Movimiento visual",
    "wd14_action": "Acción (etiquetas WD14)",
    "semantic": "Semántica (SigLIP)",
    "audio": "Energía de audio",
    "dialog": "Diálogo",
    "duration": "Duración útil",
}


def validate_weights(weights: dict[str, float] | None) -> dict[str, float]:
    """Valida y re-normaliza los pesos a suma 1.0."""
    merged = dict(DEFAULT_WEIGHTS)
    if weights:
        for key, value in weights.items():
            if key not in merged:
                raise ValueError(f"Peso desconocido: {key}")
            if not isinstance(value, (int, float)) or value < 0 or value > 1:
                raise ValueError(f"Peso inválido para {key}: {value}")
            merged[key] = float(value)
    total = sum(merged.values())
    if total <= 0:
        raise ValueError("La suma de los pesos debe ser positiva.")
    if abs(total - 1.0) > 1e-6:
        merged = {key: value / total for key, value in merged.items()}
    return merged


def percentile_ranks(values: list[float]) -> list[float]:
    """Ranking por percentil 0-1 (normalización RELATIVA dentro del episodio)."""
    if not values:
        return []
    sorted_values = sorted(values)
    count = len(sorted_values)

    def rank(value: float) -> float:
        lo = 0
        while lo < count and sorted_values[lo] < value:
            lo += 1
        hi = lo
        while hi < count and sorted_values[hi] == value:
            hi += 1
        return ((lo + hi - 1) / 2) / max(1, count - 1) if count > 1 else 0.5

    return [rank(value) for value in values]


def duration_signal(duration_seconds: float) -> float:
    """Señal de duración útil: 1.0 en [4, 20] s con rampas fuera."""
    if duration_seconds <= 0:
        return 0.0
    if 4.0 <= duration_seconds <= 20.0:
        return 1.0
    if duration_seconds < 4.0:
        return max(0.0, (duration_seconds - 1.5) / (4.0 - 1.5))
    return max(0.0, 1.0 - (duration_seconds - 20.0) / 12.0)


def score_scene(normalized_signals: dict[str, float], weights: dict[str, float] | None = None) -> tuple[float, dict[str, Any]]:
    """Puntuación 0-100 con desglose explicable por señal."""
    effective = validate_weights(weights)
    breakdown: dict[str, Any] = {}
    total = 0.0
    for signal_name, weight in effective.items():
        normalized = max(0.0, min(1.0, float(normalized_signals.get(signal_name, 0.0))))
        contribution = normalized * weight
        total += contribution
        breakdown[signal_name] = {
            "label_es": SIGNAL_LABELS_ES[signal_name],
            "normalized": round(normalized, 4),
            "weight": round(weight, 4),
            "contribution": round(contribution, 4),
        }
    score = round(max(0.0, min(100.0, total * 100.0)), 2)
    return score, {"signals": breakdown, "weights_sum": round(sum(effective.values()), 4)}
