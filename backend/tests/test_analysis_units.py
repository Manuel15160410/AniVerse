"""Pruebas unitarias del motor de análisis (sin modelos: lógica pura)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.analysis.motion import compute_motion_series, find_split_points, scene_motion_metrics  # noqa: E402
from app.analysis.scenes import build_scenes  # noqa: E402
from app.analysis.scoring import (  # noqa: E402
    DEFAULT_WEIGHTS,
    duration_signal,
    percentile_ranks,
    score_scene,
    validate_weights,
)


# ------------------------------------------------------------------ escenas
def test_build_scenes_merges_short_segments() -> None:
    cuts = [0.5, 1.0, 5.0, 5.4, 5.8, 20.0]
    scenes = build_scenes(cuts, duration=30.0, min_scene_seconds=1.0, max_scene_seconds=25.0)
    # Los cortes que generan escenas <1 s deben haberse fusionado.
    durations = [end - start for start, end in scenes]
    assert all(duration >= 1.0 for duration in durations)
    assert scenes[0][0] == 0.0
    assert scenes[-1][1] == pytest.approx(30.0)


def test_build_scenes_splits_long_segments_by_motion() -> None:
    # Escena de 30 s → dividida en trozos ≤ max 12 s usando picos de movimiento.
    timestamps = [float(i) for i in range(0, 30)]
    values = [0.1] * 30
    values[15] = 1.0  # pico claro en t=15
    scenes = build_scenes(
        cuts=[],
        duration=30.0,
        min_scene_seconds=1.0,
        max_scene_seconds=12.0,
        motion_timestamps=timestamps,
        motion_values=values,
    )
    assert len(scenes) >= 3
    for start, end in scenes:
        assert end - start <= 12.0 + 0.001


def test_build_scenes_keeps_timestamps_within_duration() -> None:
    scenes = build_scenes([2.0, 9.0], duration=10.0)
    assert scenes[0][0] == 0.0
    assert scenes[-1][1] == pytest.approx(10.0)
    assert [start for start, _ in scenes] == sorted(start for start, _ in scenes)


# ------------------------------------------------------------------ puntuación
def test_weights_validation_renormalizes() -> None:
    # Pesos válidos individualmente pero con suma 2.0 → re-normalizados a 1.0.
    doubled = {key: value * 2 for key, value in DEFAULT_WEIGHTS.items()}
    weights = validate_weights(doubled)
    for key, expected in DEFAULT_WEIGHTS.items():
        assert weights[key] == pytest.approx(expected)
    with pytest.raises(ValueError):
        validate_weights({"inexistente": 0.5})  # clave desconocida
    with pytest.raises(ValueError):
        validate_weights({"motion": 2.0})  # valor individual fuera de rango


def test_score_scene_is_expllicable_and_bounded() -> None:
    signals = {
        "motion": 0.8, "wd14_action": 0.6, "semantic": 0.4,
        "audio": 0.2, "dialog": 0.0, "duration": 1.0,
    }
    score, breakdown = score_scene(signals)
    assert 0.0 <= score <= 100.0
    total_contribution = sum(item["contribution"] for item in breakdown["signals"].values())
    assert score == pytest.approx(round(total_contribution * 100, 2))
    assert set(breakdown["signals"]) == set(DEFAULT_WEIGHTS)


def test_scene_without_dialog_can_score_high() -> None:
    # Escena sin diálogo con señales visuales fuertes → puntuación alta.
    signals = {"motion": 0.95, "wd14_action": 0.9, "semantic": 0.85, "audio": 0.8, "dialog": 0.0, "duration": 1.0}
    score, _ = score_scene(signals)
    assert score >= 70.0


def test_percentile_ranks_relative() -> None:
    ranks = percentile_ranks([1.0, 2.0, 3.0, 4.0])
    assert ranks[0] < ranks[-1]
    assert ranks[-1] == pytest.approx(1.0)


def test_duration_signal_shape() -> None:
    assert duration_signal(8.0) == 1.0
    assert duration_signal(0.5) == 0.0
    assert duration_signal(2.0) < 1.0
    assert duration_signal(60.0) < 1.0


# ------------------------------------------------------------------ movimiento
def test_motion_series_detects_change_and_flat(tmp_path: Path) -> None:
    import numpy as np

    cv2 = pytest.importorskip("cv2")
    static = tmp_path / "a.jpg"
    changing = tmp_path / "b.jpg"
    cv2.imwrite(str(static), np.zeros((48, 48), dtype=np.uint8))
    noise = np.random.default_rng(7).integers(0, 255, size=(48, 48), dtype=np.uint8)
    cv2.imwrite(str(changing), noise.astype(np.uint8))
    series = compute_motion_series([static, static, changing, static])
    assert series[0] == 0.0
    assert series[1] == pytest.approx(0.0, abs=1e-6)
    assert series[2] > 0.05  # cambio real entre frames distintos
    assert series[3] > 0.05


def test_scene_motion_metrics_window() -> None:
    timestamps = [0.0, 0.5, 1.0, 1.5]
    values = [0.0, 0.1, 0.9, 0.1]
    metrics = scene_motion_metrics(timestamps, values, 0.0, 1.0)
    assert metrics["peak"] == pytest.approx(0.1)
    assert metrics["mean"] == pytest.approx(0.05)
    outside = scene_motion_metrics(timestamps, values, 1.0, 2.0)
    assert outside["peak"] == pytest.approx(0.9)


def test_find_split_points_respects_gap() -> None:
    timestamps = [float(i) for i in range(40)]
    values = [1.0 if i % 7 == 0 else 0.05 for i in range(40)]
    splits = find_split_points(timestamps, values, 0.0, 40.0, max_scene_seconds=10.0, min_gap=1.0)
    assert all(b - a >= 1.0 for a, b in zip(splits, splits[1:]))


# ------------------------------------------------------------------ fusión
def test_fusion_produces_ranking_and_breakdown() -> None:
    from app.analysis.fusion import fuse_scenes

    scenes = [(0.0, 4.0), (4.0, 8.0), (8.0, 12.0)]
    motion_ts = [0.5, 1.0, 4.5, 5.0, 8.5, 9.0]
    motion_vals = [0.1, 0.2, 0.9, 0.8, 0.05, 0.05]
    audio = {
        "rms_series": [0.2, 0.3, 0.9, 0.1, 0.1, 0.1],
        "rms_timestamps": [0.0, 2.0, 5.0, 8.0, 10.0, 11.5],
    }
    drafts = fuse_scenes(
        scenes=scenes,
        detector="test",
        motion_timestamps=motion_ts,
        motion_values=motion_vals,
        audio_series=audio,
        voice_segments=[(5.0, 7.0)],
        transcript={"language": "ja", "segments": [{"start": 5.0, "end": 7.0, "text": "au"}]},
        wd14_by_scene={0: {"action_evidence": {"explosion": {"score_max": 0.9, "frames": 3}}}},
        siglip_by_scene={0: {"categories": {"fight": {"mean": 0.8, "max": 0.9, "frames": 2}}}},
        weights=None,
    )
    assert len(drafts) == 3
    scores = [draft.combined_score for draft in drafts]
    assert max(scores) == scores[0]  # la escena con señales fuertes domina
    first_breakdown = drafts[0].breakdown
    assert "signals" in first_breakdown
    assert "no es una probabilidad de viralidad" in first_breakdown["note"].lower()
    assert drafts[1].raw["voice_ratio"] > 0.0
    assert drafts[0].transcript_fragments == []  # sin texto en escena 0
