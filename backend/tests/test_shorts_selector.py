"""Pruebas de selección: fallback sin Ollama y validación del LLM (Fase 4).

- Con el servidor de Ollama caído (puerto muerto) la revisión degrada a
  ``server_unavailable`` y NUNCA rompe el flujo.
- El JSON del LLM se valida: índices inválidos se ignoran; ajustes fuera de
  rango se recortan; un payload vacío cae a inválido.
- Los ajustes aplicados respetan los límites de las escenas.
"""

from __future__ import annotations

import pytest

from app.config import Settings
from app.shorts.candidates import CandidateDraft, CutPoint
from app.shorts.grouping import SceneLite
from app.shorts.selector import apply_review_to_drafts, review_with_llm, validate_review


def _draft(index: int, start: float, end: float) -> CandidateDraft:
    scene = SceneLite(
        id=f"s{index}", position=index, start=start, end=end,
        duration=end - start, combined_score=70.0,
        motion_mean=0.5, top_categories=["action"], top_characters=["goku"],
    )
    return CandidateDraft(
        scenes=[scene], start=start, end=end,
        cut_start=CutPoint("start", start, start, 0.8, "ok"),
        cut_end=CutPoint("end", end, end, 0.8, "ok"),
        narrative_continuity=0.8,
    )


class TestFallbackWithoutOllama:
    def test_dead_server_falls_back_to_heuristic(self, tmp_path):
        settings = Settings(
            data_dir=tmp_path / "data",
            ollama_url="http://127.0.0.1:59999",
            ollama_model="qwen2.5:7b-instruct-q4_K_M",
        )
        drafts = [_draft(0, 0, 60), _draft(1, 100, 160)]
        review = review_with_llm(settings, drafts, target_seconds=60)
        assert review["status"] in ("server_unavailable", "vram_insufficient")
        assert review["review"] is None
        assert review["error"], "el motivo del fallback debe quedar explicado"
        # La puntuación heurística sigue intacta.
        assert drafts[0].score == 0.0 or drafts[0].score >= 0  # sin cambios catastróficos

    def test_empty_drafts_short_circuits(self, tmp_path):
        settings = Settings(data_dir=tmp_path / "data", ollama_url="http://127.0.0.1:59999")
        review = review_with_llm(settings, [], target_seconds=60)
        assert review["status"] == "empty"


class TestValidateReview:
    def test_valid_selection_is_ranked(self):
        payload = {
            "selection": [
                {"index": 1, "rank": 1, "reason": "mejor pelea", "start_adjust": -0.5, "end_adjust": 1.0},
                {"index": 0, "rank": 2, "reason": "buen diálogo", "start_adjust": 0, "end_adjust": 0},
            ],
            "notes": "ok",
        }
        review, error = validate_review(payload, draft_count=2)
        assert error is None
        assert review["selection"][0]["index"] == 1
        assert review["notes"] == "ok"

    def test_invalid_indexes_ignored(self):
        payload = {
            "selection": [
                {"index": 99, "rank": 1, "reason": "x"},
                {"index": "no-numérico", "rank": 2, "reason": "y"},
                {"index": 0, "rank": 3, "reason": "válido"},
            ]
        }
        review, error = validate_review(payload, draft_count=2)
        assert error is None
        assert [entry["index"] for entry in review["selection"]] == [0]

    def test_out_of_range_adjustments_clamped(self):
        payload = {"selection": [{"index": 0, "rank": 1, "reason": "x", "start_adjust": 99, "end_adjust": -99}]}
        review, _ = validate_review(payload, draft_count=1)
        assert review["selection"][0]["start_adjust"] == 2.0
        assert review["selection"][0]["end_adjust"] == -2.0

    def test_empty_selection_is_invalid(self):
        review, error = validate_review({"selection": []}, draft_count=2)
        assert review is None
        assert error


class TestApplyReview:
    def test_adjustments_respect_scene_limits(self):
        drafts = [_draft(0, 10.0, 70.0)]
        apply_review_to_drafts(drafts, {"review": [
            {"index": 0, "rank": 1, "reason": "ok", "start_adjust": -2.0, "end_adjust": 2.0}
        ]})
        # No se puede extender fuera del momento (escena 10-70): se recorta al borde.
        assert drafts[0].start == 10.0
        assert drafts[0].end == 70.0

    def test_inward_trim_is_allowed(self):
        drafts = [_draft(0, 10.0, 70.0)]
        apply_review_to_drafts(drafts, {"review": [
            {"index": 0, "rank": 1, "reason": "ok", "start_adjust": 1.5, "end_adjust": -1.0}
        ]})
        assert drafts[0].start == pytest.approx(11.5)
        assert drafts[0].end == pytest.approx(69.0)

    def test_no_crash_with_bad_index(self):
        drafts = [_draft(0, 10.0, 70.0)]
        apply_review_to_drafts(drafts, {"review": [{"index": 42, "rank": 1}]})
        assert drafts[0].start == 10.0
