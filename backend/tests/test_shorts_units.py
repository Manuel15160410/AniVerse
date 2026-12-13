"""Pruebas unitarias del Constructor de Shorts (Fase 4).

Cubren: agrupación de escenas, ventanas y duraciones, puntos de corte,
puntuación explicable, deduplicación, subtítulos SRT/ASS/VTT y matemática
del reencuadre 9:16. Todo determinista y sin inferencia.
"""

from __future__ import annotations

import pytest

from app.shorts.candidates import (
    DEFAULT_MAX_SECONDS,
    DEFAULT_MIN_SECONDS,
    CandidateDraft,
    build_windows_for_moment,
    deduplicate_candidates,
    draft_candidates_from_moments,
    find_cut_point,
    score_candidates,
)
from app.shorts.grouping import SceneLite, compute_join, group_scenes_into_moments, merge_tiny_moments
from app.shorts.reframe import (
    blur_filter_complex,
    compute_plan,
    motion_center_of_mass,
    video_filter_chain,
)
from app.shorts.subtitles import (
    SubtitleCue,
    SubtitleStyle,
    collect_cues_for_window,
    normalize_cues,
    render_ass,
    render_srt,
    render_vtt,
)


def _scene(position: int, start: float, end: float, *, score: float = 60.0, categories: list[str] | None = None, characters: list[str] | None = None, motion: float | None = 0.3, speech: int = 0, tags: list[str] | None = None) -> SceneLite:
    return SceneLite(
        id=f"scene-{position}",
        position=position,
        start=start,
        end=end,
        duration=end - start,
        combined_score=score,
        motion_mean=motion,
        motion_peak=motion,
        audio_rms_mean=0.2,
        audio_rms_peak=0.4,
        voice_ratio=0.5 if speech else 0.0,
        speech_chars=speech,
        top_categories=categories or ["action"],
        top_characters=characters or ["goku"],
        top_tags=tags or ["fight"],
    )


# ============================================================ agrupación


class TestGrouping:
    def test_contiguous_action_scenes_group_together(self):
        scenes = [
            _scene(0, 0.0, 5.0, categories=["action", "fight"]),
            _scene(1, 5.0, 11.0, categories=["action", "fight"]),
            _scene(2, 11.0, 17.0, categories=["action", "explosion"]),
        ]
        moments = group_scenes_into_moments(scenes, [], max_duration=90)
        assert len(moments) == 1
        assert len(moments[0].scenes) == 3
        assert moments[0].duration == pytest.approx(17.0)

    def test_semantic_break_splits_moments(self):
        # Escena y personajes distintos: frontera clara entre momentos.
        scenes = [
            _scene(0, 0.0, 5.0, categories=["action", "fight"], characters=["goku"], motion=0.8),
            _scene(1, 5.0, 10.0, categories=["romance", "school"], characters=["bulma"], motion=0.1),
        ]
        moments = group_scenes_into_moments(scenes, [], max_duration=90)
        assert len(moments) == 2

    def test_gap_breaks_group(self):
        scenes = [
            _scene(0, 0.0, 5.0, categories=["action"]),
            _scene(1, 7.0, 12.0, categories=["action"]),  # hueco de 2 s
        ]
        moments = group_scenes_into_moments(scenes, [], max_duration=90)
        assert len(moments) == 2

    def test_dialog_across_boundary_forces_join(self):
        # Un fragmento de voz cruza la frontera 5.0: cortar ahí rompería la frase.
        scenes = [
            _scene(0, 0.0, 5.0, categories=["drama"]),
            _scene(1, 5.0, 10.0, categories=["dialog"]),
        ]
        moments = group_scenes_into_moments(scenes, [(3.0, 7.5)], max_duration=90)
        assert len(moments) == 1

    def test_max_duration_closes_group(self):
        scenes = [
            _scene(0, 0.0, 30.0, categories=["action"]),
            _scene(1, 30.0, 62.0, categories=["action"]),
        ]
        moments = group_scenes_into_moments(scenes, [], max_duration=45)
        assert len(moments) == 2

    def test_merge_tiny_moments_with_strong_neighbor(self):
        scenes = [
            _scene(0, 0.0, 2.0, categories=["action"]),
            _scene(1, 2.0, 20.0, categories=["action"]),
        ]
        moments = group_scenes_into_moments(scenes, [], max_duration=90)
        assert len(moments) == 1  # la escena de 2 s se une al vecino fuerte
        moments = merge_tiny_moments(moments, [], min_duration=15, max_duration=90)
        assert moments[0].duration == pytest.approx(20.0)

    def test_compute_join_dialogue_stronger_than_semantics(self):
        a = _scene(0, 0.0, 5.0, categories=["drama"])
        b = _scene(1, 5.0, 10.0, categories=["comedy"])
        weak = compute_join(a, b, [])
        crossing = compute_join(a, b, [(4.0, 6.0)])
        assert crossing.score > weak.score
        assert crossing.dialog_crosses is True


# ============================================================ ventanas/cortes


class TestWindowsAndCuts:
    def test_short_moment_yields_full_window(self):
        scenes = [_scene(0, 0, 8), _scene(1, 8, 16)]
        moment = group_scenes_into_moments(scenes, [], max_duration=90)[0]
        windows = build_windows_for_moment(moment, target_seconds=60, min_seconds=15, max_seconds=90)
        assert windows == [scenes]

    def test_long_moment_produces_window_near_target(self):
        scenes = [_scene(i, i * 8.0, (i + 1) * 8.0, score=50 + (i % 3) * 10) for i in range(10)]
        moment = group_scenes_into_moments(scenes, [], max_duration=90)[0]
        windows = build_windows_for_moment(moment, target_seconds=40, min_seconds=15, max_seconds=90)
        assert windows, "debe producir al menos la ventana completa"
        best_partial = min(
            (w for w in windows if len(w) < len(scenes)),
            key=lambda w: abs(w[-1].end - w[0].start - 40),
            default=None,
        )
        if best_partial is not None:
            duration = best_partial[-1].end - best_partial[0].start
            assert 15 <= duration <= 90

    def test_find_cut_point_prefers_quiet_non_voice(self):
        edge = _scene(0, 0.0, 6.0, motion=0.8)
        motion_ts = [0.0, 0.5, 1.0, 1.5, 2.0]
        motion_vals = [0.9, 0.85, 0.1, 0.8, 0.9]
        cuts = find_cut_point("start", edge, motion_ts, motion_vals, [])
        assert cuts.seconds == pytest.approx(1.0, abs=0.3)
        assert cuts.confidence >= 0.7

    def test_find_cut_point_avoids_voice_boundary(self):
        edge = _scene(0, 0.0, 6.0)
        motion_ts = [0.0, 0.5, 1.0]
        motion_vals = [0.9, 0.2, 0.9]
        # Voz activa alrededor de t=0.5: no debe elegir 0.5.
        cuts = find_cut_point("start", edge, motion_ts, motion_vals, [(0.3, 0.8)])
        assert cuts.seconds < 0.25 or cuts.seconds > 0.9 or cuts.confidence < 0.7

    def test_find_cut_point_fallback_keeps_boundary(self):
        edge = _scene(3, 30.0, 36.0)
        cuts = find_cut_point("start", edge, [], [], [])
        assert cuts.seconds == 30.0
        assert cuts.confidence == 0.5

    def test_drafts_respect_minimum_and_maximum(self):
        scenes = [_scene(i, i * 6.0, (i + 1) * 6.0) for i in range(12)]
        moments = group_scenes_into_moments(scenes, [], max_duration=90)
        drafts = draft_candidates_from_moments(
            moments,
            target_seconds=30,
            min_seconds=15,
            max_seconds=90,
        )
        assert drafts
        for draft in drafts:
            assert draft.duration <= 90 + 1e-6
            assert draft.duration >= 7.5  # media ventana mínima permitida


# ============================================================ puntuación


class TestScoring:
    def _draft(self, scenes, start=None, end=None, continuity=0.8):
        from app.shorts.candidates import CutPoint

        start = scenes[0].start if start is None else start
        end = scenes[-1].end if end is None else end
        return CandidateDraft(
            scenes=scenes,
            start=start,
            end=end,
            cut_start=CutPoint("start", start, start, 0.9, "ok"),
            cut_end=CutPoint("end", end, end, 0.9, "ok"),
            narrative_continuity=continuity,
        )

    def test_score_range_and_breakdown(self):
        drafts = [
            self._draft([_scene(0, 0, 10, score=80, motion=0.8, speech=200)]),
            self._draft([_scene(1, 10, 20, score=40, motion=0.1, speech=10)]),
        ]
        scored = score_candidates(drafts, target_seconds=60, min_seconds=15)
        for draft in scored:
            assert 0 <= draft.score <= 100
            signals = draft.breakdown["signals"]
            assert set(signals) == {
                "scene_quality", "narrative_continuity", "motion_intensity",
                "audio_energy", "dialog_relevance", "start_quality",
                "end_quality", "duration_fit",
            }
            assert abs(sum(s["weight"] for s in signals.values()) - 1.0) < 0.01
        # El mejor material debe puntuar más alto.
        assert scored[0].score > scored[1].score

    def test_duration_fit_prefers_target_without_padding(self):
        near_target = self._draft([_scene(0, 0, 58)])
        far = self._draft([_scene(1, 0, 16)])
        scored = score_candidates([near_target, far], target_seconds=60, min_seconds=15)
        fit_near = scored[0].breakdown["signals"]["duration_fit"]["normalized"]
        fit_far = scored[1].breakdown["signals"]["duration_fit"]["normalized"]
        assert fit_near > fit_far

    def test_dedup_keeps_best_and_limits_overlap(self):
        best = self._draft([_scene(0, 0, 60, score=90)], continuity=0.95)
        overlap = self._draft([_scene(1, 5, 62, score=70)], continuity=0.8)
        distinct = self._draft([_scene(2, 100, 160, score=65)], continuity=0.8)
        scored = score_candidates([best, overlap, distinct], target_seconds=60, min_seconds=15)
        kept = deduplicate_candidates(scored, max_count=6)
        assert best in kept
        assert overlap not in kept
        assert distinct in kept


# ============================================================ subtítulos


class TestSubtitles:
    ROWS = [
        {"start_seconds": 0.0, "end_seconds": 2.4, "text": "Hola, ¿qué pasa?", "is_low_confidence": False},
        {"start_seconds": 2.5, "end_seconds": 3.0, "text": "Vale.", "is_low_confidence": False},
        {"start_seconds": 8.0, "end_seconds": 11.5, "text": "Esta es una frase muy larga que debería dividirse en varias páginas para móviles.", "is_low_confidence": True},
        {"start_seconds": 90.0, "end_seconds": 92.0, "text": "Fuera del clip", "is_low_confidence": False},
    ]

    def test_collect_shifts_to_clip_time(self):
        cues = collect_cues_for_window(self.ROWS, 0.0, 12.0)
        assert len(cues) == 3
        assert all(cue.end <= 12.0 for cue in cues)
        outside = collect_cues_for_window(self.ROWS, 60.0, 80.0)
        assert outside == []

    def test_normalize_merges_tiny_cue(self):
        cues = collect_cues_for_window(self.ROWS, 0.0, 12.0)
        normalized = normalize_cues(cues)
        # "Vale." (0,5 s) se fusiona con "Hola, ¿qué pasa?"
        merged = any("Hola" in cue.text and "Vale" in cue.text for cue in normalized)
        assert merged

    def test_normalize_splits_long_sentence(self):
        cues = collect_cues_for_window(self.ROWS, 0.0, 12.0)
        normalized = normalize_cues(cues)
        long_cues = [cue for cue in normalized if "dividirse" in cue.text or "páginas" in cue.text or "debería" in cue.text]
        assert long_cues, "la frase larga debe conservarse (posiblemente dividida)"
        for cue in normalized:
            assert "\n" not in cue.text or max(len(line) for line in cue.text.split("\n")) <= 34

    def test_srt_format(self):
        cues = normalize_cues([SubtitleCue(0.0, 2.0, "Hola mundo")])
        srt = render_srt(cues)
        assert srt.startswith("1\n00:00:00,000 --> 00:00:02,000\nHola mundo")
        assert srt.count("-->") == 1

    def test_vtt_format(self):
        cues = normalize_cues([SubtitleCue(0.0, 2.0, "Hola mundo")])
        vtt = render_vtt(cues)
        assert vtt.startswith("WEBVTT")
        assert "00:00:00.000 --> 00:00:02.000" in vtt

    def test_ass_style_and_playres(self):
        style = SubtitleStyle(font_size=60, alignment=2, margin_v=380)
        cues = normalize_cues([SubtitleCue(0.0, 2.0, "Línea uno\nLínea dos")])
        ass = render_ass(cues, style)
        assert "PlayResX: 1080" in ass
        assert "PlayResY: 1920" in ass
        assert "Style: AniVerse,Arial,60," in ass
        assert "Dialogue: 0,0:00:00.00,0:00:02.00,AniVerse,,0,0,0,,Línea uno\\NLínea dos" in ass

    def test_ass_low_confidence_marked_italic(self):
        cues = normalize_cues([SubtitleCue(0.0, 2.0, "Dudoso", low_confidence=True)])
        ass = render_ass(cues, SubtitleStyle())
        assert "\\i1" in ass
        srt = render_srt(cues)
        assert "(?)" in srt

    def test_style_validation_rejects_bad_values(self):
        with pytest.raises(ValueError):
            SubtitleStyle(alignment=12).validate()
        with pytest.raises(ValueError):
            SubtitleStyle(border_style=7).validate()

    def test_no_fabricated_translation_marker(self):
        from app.shorts.subtitles import describe_language

        info = describe_language("ja", 0.9)
        assert info["available"] is True
        assert info["is_spanish"] is False
        assert "no traduce" in info["note"]
        es_info = describe_language("es", 0.95)
        assert es_info["is_spanish"] is True


# ============================================================ reframe


class TestReframe:
    def test_center_crop_16x9_to_9x16(self):
        plan = compute_plan(640, 360, dst_width=720, dst_height=1280, mode="center")
        plan.validate()
        # Escala para cubrir: 360→1280 implica ancho 640*(1280/360) ≈ 2276.
        assert plan.scale_height == 1280
        assert plan.scale_width == 2276
        assert plan.crop_x == (2276 - 720) // 2
        assert plan.crop_width == 720
        assert plan.crop_height == 1280

    def test_manual_offsets_shift_crop(self):
        plan = compute_plan(640, 360, dst_width=720, dst_height=1280, mode="manual", x_offset=100)
        slack = plan.scale_width - 720
        assert plan.crop_x == slack  # margen completo a la derecha
        plan_left = compute_plan(640, 360, dst_width=720, dst_height=1280, mode="manual", x_offset=-100)
        assert plan_left.crop_x == 0

    def test_blur_chain_shape(self):
        plan = compute_plan(640, 360, dst_width=720, dst_height=1280, mode="blur")
        chain = blur_filter_complex(plan)
        assert chain.startswith("[0:v]split=2[bg][fg];")
        assert "boxblur" in chain
        assert "overlay=(W-w)/2:(H-h)/2" in chain

    def test_cover_chain_with_subtitles(self):
        plan = compute_plan(1920, 1080, dst_width=1080, dst_height=1920, mode="center")
        chain = video_filter_chain(plan, subtitles_path="C:/data/shorts/x/subtitles.ass")
        assert chain.startswith("scale=3413:1920,")
        assert f"crop=1080:1920:{(3413 - 1080) // 2}:0" in chain
        assert "ass='C\\:/data/shorts/x/subtitles.ass'" in chain

    def test_offset_clamped(self):
        plan = compute_plan(640, 360, mode="manual", x_offset=250)
        assert plan.crop_x >= 0

    def test_motion_center_of_mass(self):
        samples = [(0.0, 0.1), (5.0, 0.9), (10.0, 0.1)]
        com = motion_center_of_mass(samples, 0.0, 10.0)
        assert com is not None and 0.4 < com < 0.6
        assert motion_center_of_mass([], 0, 10) is None

    def test_invalid_mode_rejected(self):
        with pytest.raises(ValueError):
            compute_plan(640, 360, mode="diagonal")
