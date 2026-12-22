"""Selección final de candidatos (Fase 4).

La puntuación heurística SIEMPRE produce la clasificación base. Ollama/Qwen
(opcional) revisa los mejores candidatos y devuelve una reordenación
explicable; su opinión se conserva en ``llm_review_json`` sin destruir la
puntuación heurística (auditable).

Sin Ollama / sin VRAM / respuesta inválida → fallback heurístico con el
motivo registrado. Nunca se inventa una reseña.
"""

from __future__ import annotations

import logging
from typing import Any

from app.config import Settings
from app.shorts import ollama_client
from app.shorts.candidates import CandidateDraft

logger = logging.getLogger(__name__)

MAX_LLM_CANDIDATES = 12
MAX_DIALOG_EXCERPT = 160


def build_prompt(
    drafts: list[CandidateDraft],
    *,
    target_seconds: float,
    dialog_excerpts: dict[int, str] | None = None,
) -> str:
    """Prompt compacto con datos ESTRUCTURADOS del análisis (no el vídeo)."""
    dialog_excerpts = dialog_excerpts or {}
    entries: list[str] = []
    for index, draft in enumerate(drafts[:MAX_LLM_CANDIDATES]):
        top_categories = sorted(
            {category for scene in draft.scenes for category in scene.top_categories[:3]}
        )[:6]
        characters = sorted({c for scene in draft.scenes for c in scene.top_characters[:3]})[:5]
        excerpt = (dialog_excerpts.get(index) or "")[:MAX_DIALOG_EXCERPT]
        entries.append(
            json_entry(
                index=index,
                start=round(draft.start, 2),
                end=round(draft.end, 2),
                duration=round(draft.duration, 2),
                heuristic=round(draft.score, 1),
                continuity=round(draft.narrative_continuity, 2),
                scenes=len(draft.scenes),
                categories=top_categories,
                characters=characters,
                dialog=excerpt,
            )
        )
    return (
        "Eres un editor experto de YouTube Shorts de anime. Recibes CANDIDATOS de clip "
        "(grupos de escenas contiguas de un episodio) con datos del análisis multimodal local. "
        f"El objetivo es clips de ~{int(target_seconds)} segundos.\n"
        "TAREA: ordena los candidatos de MÁS a MENOS interesantes para un Short vertical, "
        "evaluando continuidad narrativa, intensidad, y si el inicio/final cortan una acción o "
        "diálogo. Puedes sugerir ajustes finos de inicio/fin en segundos (±2.0 máx).\n"
        "Responde SOLO JSON con este formato exacto:\n"
        '{"selection": [{"index": 0, "rank": 1, "reason": "texto breve en español", '
        '"title": "Goku sorprende a Krilin con su estatura", '
        '"start_adjust": 0.0, "end_adjust": 0.0}], "notes": "resumen breve"}\n'
        "title: título para YouTube en español, máximo 80 caracteres, que cuente en presente "
        "QUÉ OCURRE con el personaje al principio, como en el ejemplo; sin hashtags ni emojis. "
        "Usa solo los personajes y el diálogo dados; si no bastan para saberlo, déjalo vacío.\n"
        f"CANDIDATOS:\n{chr(10).join(entries)}\n"
    )


def json_entry(**kwargs: Any) -> str:
    import json

    return json.dumps(kwargs, ensure_ascii=False)


def review_with_llm(
    settings: Settings,
    drafts: list[CandidateDraft],
    *,
    target_seconds: float = 60.0,
    dialog_excerpts: dict[int, str] | None = None,
) -> dict:
    """Revisa los candidatos con el LLM local (opcional) o registra el fallback.

    Devuelve {status, model, review|None, notes|None, error|None}. Estados:
    ok | server_unavailable | model_missing | vram_insufficient |
    invalid_json | request_failed | empty
    """
    if not drafts:
        return {"status": "empty", "model": None, "review": None, "notes": None, "error": None}
    base_url, model = ollama_client.get_ollama_settings(settings)
    server_ok, server_error = ollama_client.check_server(base_url)
    if not server_ok:
        return {
            "status": "server_unavailable",
            "model": model,
            "review": None,
            "notes": None,
            "error": server_error,
        }
    status = ollama_client.get_status(settings)
    if not status.model_installed:
        return {
            "status": "model_missing",
            "model": model,
            "review": None,
            "notes": None,
            "error": f"El modelo '{model}' no está instalado en Ollama (disponibles: {', '.join(status.models[:6]) or 'ninguno'}).",
        }
    if not status.vram_sufficient and status.loaded_models == []:
        return {
            "status": "vram_insufficient",
            "model": model,
            "review": None,
            "notes": None,
            "error": f"VRAM libre insuficiente ({status.vram_free_mb} MB < {ollama_client.VRAM_REQUIRED_MB} MB). Se usa la puntuación heurística.",
        }
    try:
        parsed = ollama_client.generate_json(
            base_url,
            model,
            build_prompt(
                drafts, target_seconds=target_seconds, dialog_excerpts=dialog_excerpts
            ),
        )
    except ollama_client.OllamaError as exc:
        return {
            "status": "request_failed",
            "model": model,
            "review": None,
            "notes": None,
            "error": str(exc),
        }
    review, invalid_reason = validate_review(parsed, len(drafts))
    if review is None:
        return {
            "status": "invalid_json",
            "model": model,
            "review": None,
            "notes": None,
            "error": invalid_reason,
        }
    return {
        "status": "ok",
        "model": model,
        "review": review["selection"],
        "notes": review.get("notes"),
        "error": None,
    }


def validate_review(parsed: dict, draft_count: int) -> tuple[dict | None, str | None]:
    """Valida el JSON del LLM; índices inválidos se ignoran."""
    selection = parsed.get("selection")
    if not isinstance(selection, list) or not selection:
        return None, "La selección del LLM está vacía o mal formada."
    valid: list[dict] = []
    for entry in selection:
        if not isinstance(entry, dict):
            continue
        try:
            index = int(entry.get("index"))
        except (TypeError, ValueError):
            continue
        if not 0 <= index < draft_count:
            continue
        try:
            rank = int(entry.get("rank", len(valid) + 1))
        except (TypeError, ValueError):
            rank = len(valid) + 1
        start_adjust = _clamp(entry.get("start_adjust"), 2.0)
        end_adjust = _clamp(entry.get("end_adjust"), 2.0)
        valid.append(
            {
                "index": index,
                "rank": rank,
                "reason": str(entry.get("reason") or "")[:400],
                "title": " ".join(str(entry.get("title") or "").split())[:90],
                "start_adjust": start_adjust,
                "end_adjust": end_adjust,
            }
        )
    if not valid:
        return None, "Ninguna entrada del LLM tenía un índice válido."
    valid.sort(key=lambda item: item["rank"])
    return {"selection": valid, "notes": str(parsed.get("notes") or "")[:600]}, None


def _clamp(value: Any, limit: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return max(-limit, min(limit, number))


def apply_review_to_drafts(
    drafts: list[CandidateDraft], review: dict
) -> None:
    """Aplica ajustes finos del LLM (±2 s) SIN salirse de las escenas del momento.

    Recortar hacia dentro es seguro (evita cortar a mitad de acción); extender
    más allá del momento incluiría contenido no agrupado, así que se limita.
    """
    selection = (review or {}).get("review") or []
    for entry in selection:
        index = entry.get("index")
        if not isinstance(index, int) or not 0 <= index < len(drafts):
            continue
        draft = drafts[index]
        new_start = draft.start + float(entry.get("start_adjust") or 0.0)
        new_end = draft.end + float(entry.get("end_adjust") or 0.0)
        first, last = draft.scenes[0], draft.scenes[-1]
        new_start = max(first.start, min(new_start, first.end - 0.5))
        new_end = max(last.start + 0.5, min(new_end, last.end))
        if new_end - new_start >= 3.0:
            draft.start, draft.end = round(new_start, 3), round(new_end, 3)
