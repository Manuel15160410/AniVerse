"""Editor de Shorts, modo automático y regresiones de pérdida de datos."""

from __future__ import annotations

import subprocess
import time

import pytest

from app.core.errors import AppError
from app.db.models import AnalysisSession, Episode, Scene, ShortCandidate, ShortRender
from app.services import model_manager
from app.shorts.reframe import _escape_filter_path, compute_plan, video_filter_chain
from app.shorts.render import RenderRequest, build_render_args, run_render_with_progress
from app.shorts.subtitles import SubtitleCue, SubtitleStyle, normalize_cues, render_ass
from app.shorts.tracking import center_at, compute_track
from tests.conftest import _CREATION_FLAGS, FFMPEG_BINARY, FFPROBE_BINARY, wait_task
from tests.test_shorts_api import _seed_analysis, episode_with_video  # noqa: F401 (fixture)

pytestmark = pytest.mark.usefixtures("require_ffmpeg")


class _Binaries:
    ffmpeg_path = FFMPEG_BINARY
    ffprobe_path = FFPROBE_BINARY


def _probe(path, entries: str, stream: str = "v:0") -> str:
    return subprocess.run(
        [FFPROBE_BINARY, "-v", "error", "-select_streams", stream, "-show_entries", entries, "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, timeout=60, creationflags=_CREATION_FLAGS, check=True,
    ).stdout.strip().splitlines()[0]


def _build(client, episode_id: str, **options) -> list[dict]:
    task = client.post(f"/api/episodes/{episode_id}/shorts/build", json={"use_llm": False, **options}).json()["task"]
    finished = wait_task(client, task["id"], timeout=120)
    assert finished["status"] == "completed", finished
    return client.get(f"/api/episodes/{episode_id}/shorts").json()["items"]


def _trim(client, item: dict, seconds: float = 6.0, **extra) -> dict:
    start = item["start_seconds"]
    response = client.patch(
        f"/api/shorts/{item['id']}", json={"start_seconds": start, "end_seconds": start + seconds, **extra}
    )
    assert response.status_code == 200, response.text
    return response.json()


def _run(client, item_id: str, action: str) -> dict:
    task = client.post(f"/api/shorts/{item_id}/{action}").json()["task"]
    return wait_task(client, task["id"], timeout=180)


@pytest.fixture()
def short(client, episode_with_video):  # noqa: F811
    return _build(client, episode_with_video, top_n=1)[0]


# ------------------------------------------------------- pérdida de datos


def test_rebuild_keeps_user_work_and_replaces_untouched(client, episode_with_video):  # noqa: F811
    items = _build(client, episode_with_video, top_n=4, max_seconds=30, min_seconds=10, duration_preset="corto")
    favorite, *untouched = items
    client.patch(f"/api/shorts/{favorite['id']}", json={"favorite": True, "title": "Mi pelea"})
    after = _build(client, episode_with_video, top_n=4, max_seconds=30, min_seconds=10, duration_preset="corto")
    ids = {item["id"] for item in after}
    assert favorite["id"] in ids
    assert next(i for i in after if i["id"] == favorite["id"])["title"] == "Mi pelea"
    assert not ids & {item["id"] for item in untouched}
    same = [i for i in after if abs(i["start_seconds"] - favorite["start_seconds"]) < 0.01]
    assert len(same) == 1, "no debe duplicar un Short ya guardado"


def test_canceled_export_preserves_previous_file(client, short, data_dir):
    _trim(client, short, 40)
    assert _run(client, short["id"], "export")["status"] == "completed"
    export = data_dir / "shorts" / short["id"] / "export.mp4"
    original = export.read_bytes()

    task = client.post(f"/api/shorts/{short['id']}/export").json()["task"]
    deadline = time.time() + 60
    while client.get(f"/api/tasks/{task['id']}").json()["progress"] < 5:
        assert time.time() < deadline
        time.sleep(0.02)
    client.post(f"/api/tasks/{task['id']}/cancel")
    assert wait_task(client, task["id"], timeout=60)["status"] == "canceled"
    assert export.read_bytes() == original
    assert not list(export.parent.glob("*.part.mp4"))
    assert client.get(f"/api/shorts/{short['id']}").json()["candidate"]["status"] == "ready_to_export"


def test_delete_episode_cleans_analysis_but_keeps_exported_shorts(client, short, data_dir):
    episode_id = short["episode_id"]
    _trim(client, short)
    assert _run(client, short["id"], "export")["status"] == "completed"
    _build(client, episode_id, top_n=2, duration_preset="corto", min_seconds=10, max_seconds=30)
    assert client.delete(f"/api/episodes/{episode_id}").status_code == 204
    with client.app.state.session_factory() as db:
        assert db.query(Scene).count() == 0
        assert db.query(AnalysisSession).count() == 0
    remaining = client.get("/api/shorts").json()["items"]
    assert [item["id"] for item in remaining] == [short["id"]]
    assert client.get(f"/api/shorts/{short['id']}/video?kind=export").status_code == 200
    detail = client.get(f"/api/shorts/{short['id']}").json()
    assert detail["source_available"] is False
    assert _run(client, short["id"], "export")["status"] == "failed"
    assert (data_dir / "shorts" / short["id"] / "export.mp4").is_file()


def test_restart_closes_interrupted_states(client, short, data_dir):
    from fastapi.testclient import TestClient

    from app.main import create_app

    with client.app.state.session_factory() as db:
        db.get(Episode, short["episode_id"]).status = "probing"
        db.get(ShortCandidate, short["id"]).status = "preview_pending"
        db.add(ShortRender(candidate_id=short["id"], kind="preview", status="running"))
        db.add(AnalysisSession(id="viva", episode_id=short["episode_id"], status="running"))
        db.commit()
    with TestClient(create_app()) as fresh:
        episode = fresh.get(f"/api/episodes/{short['episode_id']}").json()
        assert episode["status"] == "error"
        detail = fresh.get(f"/api/shorts/{short['id']}").json()
        assert detail["candidate"]["status"] == "candidate"
        assert detail["renders"][0]["status"] == "failed"
        with fresh.app.state.session_factory() as db:
            assert db.get(AnalysisSession, "viva").status == "failed"


def test_failed_import_can_be_retried(client, video_factory):
    video = video_factory("reintento.mp4", seconds=2)
    first = client.post("/api/episodes/import", json={"path": str(video)}).json()
    wait_task(client, first["task"]["id"])
    assert client.post("/api/episodes/import", json={"path": str(video)}).status_code == 409
    with client.app.state.session_factory() as db:
        db.get(Episode, first["episode"]["id"]).status = "error"
        db.commit()
    again = client.post("/api/episodes/import", json={"path": str(video)})
    assert again.status_code == 202
    assert again.json()["episode"]["id"] == first["episode"]["id"]
    assert wait_task(client, again.json()["task"]["id"])["status"] == "completed"


# ----------------------------------------------------------------- edición


def test_edited_export_applies_trim_speed_fps_and_effects(client, short, data_dir):
    _trim(
        client, short, 8, fps=24, speed=2, hook_text="¡Mira {esto}!", color="vivid",
        fade_seconds=0.5, volume=1.5, cues=[{"start": 1, "end": 3, "text": "Hola a todos"}],
    )
    task = _run(client, short["id"], "export")
    assert task["status"] == "completed", task
    export = data_dir / "shorts" / short["id"] / "export.mp4"
    assert _probe(export, "stream=width,height,avg_frame_rate") == "1080,1920,24/1"
    assert float(_probe(export, "stream=duration")) == pytest.approx(4.0, abs=0.15)
    assert float(_probe(export, "stream=duration", "a:0")) == pytest.approx(4.0, abs=0.15)
    burned = (export.parent / "burn.ass").read_text(encoding="utf-8")
    assert "¡MIRA (ESTO)!" in burned and "{\\c&H00FFFF&}HOLA{\\c&HFFFFFF&} A TODOS" in burned
    # Los archivos descargables siguen el tiempo del vídeo final (velocidad x2).
    assert "00:00:00,500 --> 00:00:01,500" in client.get(f"/api/shorts/{short['id']}/subtitles/srt").text


def test_trim_shifts_edited_cues_and_marks_render_outdated(client, short):
    _trim(client, short, 10, cues=[{"start": 4, "end": 6, "text": "Editado"}])
    assert _run(client, short["id"], "preview")["status"] == "completed"
    before = client.get(f"/api/shorts/{short['id']}").json()["candidate"]
    assert before["preview_outdated"] is False
    start = before["start_seconds"]
    client.patch(f"/api/shorts/{short['id']}", json={"start_seconds": start + 2, "end_seconds": start + 10})
    detail = client.get(f"/api/shorts/{short['id']}").json()
    edited = [cue for cue in detail["subtitles"]["cues"] if cue["text"] == "Editado"]
    assert edited == [{"start": 2.0, "end": 4.0, "text": "Editado", "low_confidence": False}]
    assert detail["candidate"]["preview_outdated"] is True


@pytest.mark.parametrize(
    "payload",
    [
        {"start_seconds": 0, "end_seconds": 1},
        {"start_seconds": 0, "end_seconds": 500},
        {"start_seconds": 20, "end_seconds": 10},
        {"subtitle_style": {"font_name": "Arial,99,&H00"}},
        {"subtitle_style": {"font_size": "grande"}},
        {"cues": [{"start": 5, "end": 4, "text": "al revés"}]},
        {"color": "sepia"},
    ],
)
def test_invalid_edits_are_rejected_without_changes(client, short, payload):
    before = client.get(f"/api/shorts/{short['id']}").json()
    assert client.patch(f"/api/shorts/{short['id']}", json=payload).status_code == 422
    assert client.get(f"/api/shorts/{short['id']}").json() == before


def test_media_endpoints(client, short):
    _trim(client, short)
    _run(client, short["id"], "preview")
    url = f"/api/shorts/{short['id']}/video"
    full = client.get(url).content
    tail = client.get(url, headers={"Range": "bytes=-500"})
    assert tail.status_code == 206 and tail.content == full[-500:]
    assert client.get(url, params={"download": "true"}).headers["content-disposition"].startswith("attachment")
    assert client.get(f"/api/shorts/{short['id']}/frame-preview?mode=zzz").status_code == 422
    assert client.get(f"/api/shorts/{short['id']}/frame-preview?at=1").content[:2] == b"\xff\xd8"
    assert client.get(f"/api/episodes/{short['episode_id']}/frame?at=9999").content[:2] == b"\xff\xd8"


def test_scenes_default_to_latest_completed_session(client, episode_with_video):  # noqa: F811
    _seed_analysis(client, episode_with_video)
    assert client.get(f"/api/episodes/{episode_with_video}/scenes").json()["total"] == 10


# -------------------------------------------------------------- automático


def test_auto_shorts_analyzes_builds_and_exports(client, video_factory, data_dir):
    """Sin modelos descargados el análisis degrada a señales de imagen y audio."""
    video = video_factory("auto.mp4", seconds=40, width=320, height=180)
    imported = client.post("/api/episodes/import", json={"path": str(video)}).json()
    # Se encola sin esperar a que termine la importación.
    response = client.post(
        f"/api/episodes/{imported['episode']['id']}/auto-shorts",
        json={"top_n": 1, "duration_preset": "corto", "min_seconds": 5, "use_llm": False},
    )
    assert response.status_code == 202, response.text
    task = wait_task(client, response.json()["task"]["id"], timeout=240)
    assert task["status"] == "completed", task
    item = client.get("/api/shorts").json()["items"][0]
    assert item["has_export_video"] is True
    assert _probe(data_dir / "shorts" / item["id"] / "export.mp4", "stream=width,height") == "1080,1920"
    publish = client.get(f"/api/shorts/{item['id']}").json()["publish"]
    assert "#shorts" in publish["hashtags"] and 0 < len(publish["title"]) <= 100


# ----------------------------------------------------------------- unidades


def test_smart_track_follows_action_across_cuts(tmp_path):
    """Acción a la izquierda, corte, acción a la derecha: un salto exacto."""
    video = tmp_path / "accion.mp4"
    box = "drawbox=x={x}:y='60+50*sin(12*t)':w=40:h=40:color={color}:t=fill"
    subprocess.run(
        [
            FFMPEG_BINARY, "-y", "-v", "error",
            "-f", "lavfi", "-i", "color=black:s=640x360:r=24:d=3",
            "-f", "lavfi", "-i", "color=white:s=640x360:r=24:d=3",
            "-filter_complex",
            f"[0]{box.format(x=60, color='white')}[a];[1]{box.format(x=540, color='black')}[b];[a][b]concat[v]",
            "-map", "[v]", str(video),
        ],
        check=True, timeout=60, creationflags=_CREATION_FLAGS,
    )
    track = compute_track(_Binaries(), video, 0, 6, fps=24)
    assert len(track) == 2
    assert center_at(track, 1) < 0.25 and center_at(track, 5) > 0.75
    assert track[1][0] == pytest.approx(3.0, abs=1 / 24)

    plan = compute_plan(640, 360, mode="smart", track=track)
    assert plan.crop_track[0][1] < plan.crop_track[1][1]
    request = RenderRequest(
        source_path=video, output_path=tmp_path / "o'brien" / "salida.mp4", start_seconds=0,
        duration_seconds=6, plan=plan, kind="preview", source_has_audio=False,
    )
    subtitles = tmp_path / "o'brien" / "burn.ass"
    subtitles.parent.mkdir()
    subtitles.write_text(render_ass([SubtitleCue(0, 2, "Hola")]), encoding="utf-8")
    request.subtitles_path = subtitles  # apóstrofo en la ruta (usuarios de Windows)
    assert run_render_with_progress(_Binaries(), request)["output_bytes"] > 0


def test_without_effects_filter_chain_is_minimal():
    plan = compute_plan(1920, 1080, mode="center")
    assert video_filter_chain(plan).endswith("setsar=1")
    assert _escape_filter_path("C:\\a\\b.ass") == "C\\:/a/b.ass"


def test_partial_file_never_overwrites_command_target(tmp_path):
    request = RenderRequest(
        source_path=tmp_path / "x.mp4", output_path=tmp_path / "o.mp4", start_seconds=0,
        duration_seconds=5, plan=compute_plan(640, 360), kind="preview", source_audio_codec="aac",
    )
    assert "copy" in build_render_args(_Binaries(), request)


def test_long_subtitles_keep_every_word():
    text = "palabra " * 8 + "extraordinariamente larguísima " * 3 + "fin"
    for width in (16, 24, 34):
        cues = normalize_cues([SubtitleCue(0, 5, text)], max_chars=width)
        assert " ".join(cue.text for cue in cues).split() == text.split()
        assert all(cue.text.count("\n") <= 1 for cue in cues)


def test_ass_escapes_override_tags():
    output = render_ass([SubtitleCue(0, 1, "{\\an8}hola")], SubtitleStyle())
    assert "{\\an8}" not in output


def test_model_download_rejects_wrong_hash(tmp_path, monkeypatch):
    spec = model_manager.get_spec("siglip-base-16-224")
    small = next(file for file in spec.files if file.output_name == "preprocessor_config.json")
    fake = model_manager.ModelSpec(**{**spec.__dict__, "files": (small,)})
    monkeypatch.setattr(model_manager, "get_spec", lambda name: fake)
    monkeypatch.setattr(model_manager, "_head_size", lambda url: small.expected_size)

    def download(url, partial, expected, progress):
        assert "/resolve/main/" not in url
        partial.write_bytes(b"x" * small.expected_size)
        return small.expected_size

    monkeypatch.setattr(model_manager, "_download_file", download)
    settings = type("S", (), {"models_path": tmp_path, "data_dir": tmp_path})()
    with pytest.raises(AppError) as failure:
        model_manager.download_model(settings, spec.name)
    assert failure.value.code == "model_hash_mismatch"
    assert not list((tmp_path / spec.name).iterdir())


def test_bundled_vad_works_without_downloads_and_receives_context():
    """Instalación limpia: el VAD de faster-whisper debe servir de respaldo."""
    from pathlib import Path

    import faster_whisper
    import numpy as np

    from app.analysis.vad import SileroVAD

    vad = SileroVAD(Path(faster_whisper.__file__).parent / "assets" / "silero_vad_v6.onnx")
    received: list[np.ndarray] = []
    real_session = vad.session

    class Spy:
        def run(self, outputs, feed):
            received.append(feed["input"][0])
            return real_session.run(outputs, feed)

    vad.session = Spy()
    audio = np.random.default_rng(1).normal(0, 0.01, 512 * 4).astype(np.float32)
    assert vad.speech_segments(iter([audio])) == []
    assert [len(item) for item in received] == [576] * 4
    assert np.array_equal(received[1][:64], audio[512 - 64 : 512])


def test_track_ignores_leftover_frames_of_previous_shot():
    """Dos fotogramas del plano anterior no deben desplazar el encuadre."""
    import numpy as np

    from app.shorts.tracking import SAMPLE_HEIGHT, SAMPLE_WIDTH, track_from_frames

    def frame(background: int, x: int, y: int):
        image = np.full((SAMPLE_HEIGHT, SAMPLE_WIDTH), background, dtype=np.uint8)
        image[y : y + 20, x : x + 16] = 255 - background
        return image

    frames = [frame(0, 140, 30 + i) for i in range(2)]
    frames += [frame(255, 10, 20 + (i * 3) % 40) for i in range(48)]
    track = track_from_frames(frames, 24)
    assert len(track) == 1 and track[0][0] == 0
    assert track[0][1] == pytest.approx(18 / SAMPLE_WIDTH, abs=0.04)


def test_scenes_group_without_vision_models():
    from app.shorts.grouping import group_scenes_into_moments
    from tests.test_shorts_units import _scene

    scenes = [_scene(i, i * 4.0, i * 4.0 + 4, motion=0.3) for i in range(6)]
    assert len(group_scenes_into_moments(scenes, [], max_duration=60)) == 1


@pytest.mark.parametrize("mode", ["blur", "center"])
def test_music_is_looped_and_ducks_under_dialogue(tmp_path, mode):
    """Música de 1 s en bucle: suena sola y baja mientras habla el episodio."""

    def ffmpeg(*args: str) -> str:
        return subprocess.run(
            [FFMPEG_BINARY, "-y", "-hide_banner", "-nostats", *args],
            check=True, capture_output=True, text=True, timeout=60, creationflags=_CREATION_FLAGS,
        ).stderr

    source, music, output = tmp_path / "v.mp4", tmp_path / "m.wav", tmp_path / "o.mp4"
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=320x180:r=24:d=6",
           "-f", "lavfi", "-i", "sine=f=300:d=6,volume='if(lt(t,3),0,6)':eval=frame", str(source))
    ffmpeg("-f", "lavfi", "-i", "sine=f=3000:d=1", str(music))
    request = RenderRequest(
        source_path=source, output_path=output, start_seconds=0, duration_seconds=6,
        plan=compute_plan(320, 180, mode=mode, dst_width=180, dst_height=320),
        kind="preview", music_path=music, music_volume=1.0, remaster=True,
    )
    run_render_with_progress(_Binaries(), request)
    assert float(_probe(output, "stream=duration", "a:0")) == pytest.approx(6, abs=0.15)

    def music_level(start: float) -> float:
        report = ffmpeg("-ss", str(start), "-t", "1", "-i", str(output),
                        "-af", "bandpass=f=3000:w=200,volumedetect", "-f", "null", "-")
        return float(report.split("mean_volume:")[1].split(" dB")[0])

    assert music_level(1.5) > -40
    assert music_level(4.5) < music_level(1.5) - 4


def test_invalid_or_missing_music_is_reported(client, short, tmp_path):
    url = f"/api/shorts/{short['id']}"
    script = tmp_path / "nota.txt"
    script.write_text("x")
    assert client.patch(url, json={"music_path": str(script)}).status_code == 400
    song = tmp_path / "tema.wav"
    song.write_bytes(b"x")
    assert client.patch(url, json={"music_path": str(song)}).status_code == 200
    song.unlink()
    assert "música" in _run(client, short["id"], "export")["error"]
    assert client.patch(url, json={"music_path": ""}).status_code == 200


def test_publish_kit_uses_narrative_titles_and_series_hashtags():
    from app.shorts.editing import narrative_title, publish_kit

    summary = {
        "characters": [["son_goku", 4], ["vegeta_(dragon_ball)", 2]],
        "categories": [["explosion", 3], ["fight", 2]],
    }
    assert narrative_title(summary) == "Goku se enfrenta a Vegeta"
    assert narrative_title({"categories": [["fight", 1]]}) is None
    candidate = ShortCandidate(title="Goku se enfrenta a Vegeta", category_summary_json=summary)
    kit = publish_kit(candidate, Episode(title="Dragon Ball Super - Episodio 12"))
    assert kit["title"] == "Goku se enfrenta a Vegeta #dragonballsuper #goku #anime"


# ---------------------------------------------- estilo «palabra a palabra»


def _word_dialogues(cues, words=None, **style):
    output = render_ass(cues, SubtitleStyle(animation="words", uppercase=True, **style), timed_words=words)
    events = [line.split(",", 9) for line in output.splitlines() if line.startswith("Dialogue")]
    return [(event[1], event[2], event[9]) for event in events]


def test_words_are_highlighted_at_their_spoken_time():
    words = [(1.0, 1.3, "¿Qué"), (1.3, 1.8, "piensas"), (1.8, 2.2, "hacer?"), (2.3, 2.9, "Nada.")]
    events = _word_dialogues([SubtitleCue(1.0, 3.0, "¿Qué piensas\nhacer? Nada.")], words)
    yellow, white = "{\\c&H00FFFF&}", "{\\c&HFFFFFF&}"
    pop = "{\\fscx86\\fscy86\\t(0,90,\\fscx100\\fscy100)}"
    assert events == [
        ("0:00:01.00", "0:00:01.30", f"{pop}{yellow}¿QUÉ{white} PIENSAS HACER?"),
        ("0:00:01.30", "0:00:01.80", f"¿QUÉ {yellow}PIENSAS{white} HACER?"),
        ("0:00:01.80", "0:00:02.30", f"¿QUÉ PIENSAS {yellow}HACER?{white}"),
        ("0:00:02.30", "0:00:03.15", f"{pop}{yellow}NADA{white}"),
    ]


def test_edited_or_untimed_words_never_overlap_and_keep_text():
    words = [(0.0, 0.5, "De"), (0.5, 1.0, "acuerdo"), (1.0, 1.4, "Coco,")]
    for timed in (words, None):
        events = _word_dialogues([SubtitleCue(0, 2, "De acuerdo Goku, mátame ahora mismo")], timed)
        assert len(events) == 6
        assert all(start < end for start, end, _ in events)
        assert all(first[1] <= second[0] for first, second in zip(events, events[1:]))
        assert "GOKU" in events[2][2]


def test_moved_cue_ignores_original_speech_time():
    events = _word_dialogues([SubtitleCue(10, 11, "Hola")], [(1.0, 1.5, "Hola")])
    assert events[0][0] == "0:00:10.00"


def test_framed_mode_leaves_black_bars(tmp_path):
    source, output = tmp_path / "v.mp4", tmp_path / "o.mp4"
    subprocess.run(
        [FFMPEG_BINARY, "-y", "-v", "error", "-f", "lavfi", "-i", "color=white:s=640x360:r=24:d=1", str(source)],
        check=True, timeout=60, creationflags=_CREATION_FLAGS,
    )
    plan = compute_plan(640, 360, mode="framed", track=[(0.0, 0.5)], dst_width=1080, dst_height=1920)
    request = RenderRequest(
        source_path=source, output_path=output, start_seconds=0, duration_seconds=1, plan=plan,
        kind="preview", source_has_audio=False, color="vivid", remaster=True,
    )
    run_render_with_progress(_Binaries(), request)
    column = subprocess.run(
        [FFMPEG_BINARY, "-v", "error", "-i", str(output), "-frames:v", "1",
         "-vf", "crop=2:1920:540:0,scale=1:1920,format=gray", "-f", "rawvideo", "-"],
        check=True, capture_output=True, timeout=60, creationflags=_CREATION_FLAGS,
    ).stdout
    assert len(column) == 1920
    assert max(column[:290]) < 40 and max(column[1640:]) < 40
    assert min(column[320:1600]) > 200


def test_migration_adds_word_times_to_existing_database(tmp_path):
    from sqlalchemy import text

    from app.db.database import create_engine_for
    from app.db.migrations import ensure_schema

    engine = create_engine_for(tmp_path / "vieja.db")
    ensure_schema(engine)
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE transcript_segments DROP COLUMN words_json"))
        conn.execute(text("DELETE FROM schema_migrations WHERE version = '0004'"))
        conn.execute(text(
            "INSERT INTO transcript_segments (session_id, episode_id, start_seconds, end_seconds, text, is_low_confidence) "
            "VALUES ('s', 'e', 0, 1, 'hola', 0)"
        ))
    assert ensure_schema(engine) == ["0004:tiempos_por_palabra"]
    with engine.connect() as conn:
        assert conn.execute(text("SELECT text, words_json FROM transcript_segments")).one() == ("hola", None)
    engine.dispose()


def test_fixed_title_covers_whole_clip_over_the_frame():
    output = render_ass([], hook_text="Goku y Krilin", hook_until=58.0, framed=True)
    assert "Dialogue: 1,0:00:00.00,0:00:58.00,Hook,,0,0,0,,GOKU Y KRILIN" in output
    assert ",2,50,50,1626,1" in output
    assert "0:00:03.00,Hook" in render_ass([], hook_text="Goku", hook_seconds=3)


# --------------------------------- regresiones halladas con episodios reales


def _tone_episode(seed: int, opening, ending, seconds: int = 300):
    """Ruido coloreado distinto por episodio con opening y ending comunes."""
    import numpy as np

    body = _colored_noise(seed, seconds)
    body[8000 * 5 : 8000 * 5 + len(opening)] = opening
    body[-len(ending) :] = ending
    return body.astype(np.float32)


def _colored_noise(seed: int, seconds: int):
    import numpy as np

    random = np.random.default_rng(seed)
    pieces = []
    for _ in range(seconds * 2):
        spectrum = np.fft.rfft(random.normal(size=4000))
        envelope = np.interp(np.arange(len(spectrum)), np.linspace(0, len(spectrum), 12), random.uniform(0.01, 1, 12))
        pieces.append(np.fft.irfft(spectrum * envelope, 4000))
    return np.concatenate(pieces)


def test_opening_and_ending_are_found_by_shared_audio():
    from app.analysis.themes import common_ranges, fingerprint_samples

    opening, ending = _colored_noise(100, 60), _colored_noise(200, 50)
    first = fingerprint_samples(_tone_episode(1, opening, ending))
    second = fingerprint_samples(_tone_episode(2, opening, ending))
    ranges = common_ranges(first, second)
    assert len(ranges) == 2
    assert ranges[0] == pytest.approx((5, 65), abs=3)
    assert ranges[1] == pytest.approx((250, 300), abs=3)
    assert common_ranges(first, first) == [], "el mismo episodio repetido no es un opening"
    assert common_ranges(first, fingerprint_samples(_colored_noise(3, 300))) == []


def test_theme_margins_without_other_episodes():
    from app.analysis.themes import find_theme_ranges

    assert find_theme_ranges(None, ("a", None), [], 1452.0) == [(0.0, 110.0), (1342.0, 1452.0)]
    assert find_theme_ranges(None, ("a", None), [], 300.0) == []


def test_wd14_receives_bgr_0_255_padded_square(tmp_path):
    """Con RGB 0-1 el modelo daba las mismas etiquetas a cualquier imagen."""
    import cv2
    import numpy as np

    from app.analysis.vision.wd14 import WD14Tagger

    image = np.zeros((100, 200, 3), dtype=np.uint8)
    image[:, :] = (250, 100, 10)  # BGR
    path = tmp_path / "f.png"
    cv2.imwrite(str(path), image)
    tagger = WD14Tagger.__new__(WD14Tagger)
    tagger.input_size, tagger.channels_last = 448, True
    array = tagger._preprocess(path)
    assert array.shape == (448, 448, 3)
    assert array[224, 224].tolist() == [250, 100, 10]
    assert array[5, 224].tolist() == [255, 255, 255]


def test_siglip_uses_joint_embedding_output():
    from types import SimpleNamespace

    import numpy as np

    from app.analysis.vision.siglip import _pooled_output

    session = SimpleNamespace(
        get_outputs=lambda: [SimpleNamespace(name="last_hidden_state"), SimpleNamespace(name="pooler_output")]
    )
    pooled = np.ones((2, 768))
    assert _pooled_output(session, [np.zeros((2, 196, 768)), pooled]) is not None
    assert np.array_equal(_pooled_output(session, [np.zeros((2, 196, 768)), pooled]), pooled)


def test_auto_reanalyzes_outdated_sessions():
    from app.analysis.pipeline import ANALYSIS_VERSION, is_current_analysis

    assert not is_current_analysis(AnalysisSession(model_versions_json={"wd14-vit-v3": "onnx"}))
    assert is_current_analysis(AnalysisSession(model_versions_json={"pipeline": ANALYSIS_VERSION}))


def test_transcript_phrases_follow_pauses_and_punctuation():
    from app.analysis.asr import split_phrases

    words = [
        [0.0, 12.0, "¿Quién"], [12.0, 12.4, "eres?"], [12.5, 12.9, "Ese"], [12.9, 19.0, "canalla"],
        [30.0, 30.4, "Kakaroto"],
    ]
    assert split_phrases(words) == [
        [[11.4, 12.0, "¿Quién"], [12.0, 12.4, "eres?"]],
        [[12.5, 12.9, "Ese"], [12.9, 13.5, "canalla"]],
        [[30.0, 30.4, "Kakaroto"]],
    ]


def test_title_quotes_dialogue_when_characters_are_uncertain():
    from app.shorts.editing import narrative_title, quote_title

    summary = {"scene_count": 25, "characters": [["vegeta", 6]], "categories": [["fight", 13]]}
    assert narrative_title(summary) is None
    transcript = [
        {"start_seconds": 1, "end_seconds": 3, "text": "Ese canalla de Kakaroto."},
        {"start_seconds": 4, "end_seconds": 6, "text": "¡Te haré volar en pedazos!"},
        {"start_seconds": 90, "end_seconds": 92, "text": "¡Esto queda fuera del clip, no vale!"},
    ]
    assert quote_title(transcript, 0, 60) == "«¡Te haré volar en pedazos!»"


def test_sliding_windows_cover_a_whole_scene_without_cutting_dialogue():
    """Planos muy distintos entre sí: el tramo bueno debe salir entero."""
    from app.shorts.candidates import sliding_windows
    from tests.test_shorts_units import _scene

    scenes = [
        _scene(i, i * 4.0, i * 4.0 + 4, score=90 if 20 <= i < 35 else 30, categories=[f"c{i}"], motion=(i % 5) / 5)
        for i in range(60)
    ]
    phrases = [(82.0 + 6 * n, 85.0 + 6 * n) for n in range(9)]
    windows = sliding_windows(scenes, phrases, target_seconds=60, min_seconds=15, max_seconds=90)
    best = windows[0]
    start, end = best[0].start, best[-1].end
    assert 51 <= end - start <= 66
    assert 72 <= start <= 84 and 128 <= end <= 144
    assert not any(a + 0.1 < edge < b - 0.1 for edge in (start, end) for a, b in phrases)
    for index, one in enumerate(windows):
        for other in windows[index + 1 :]:
            overlap = min(one[-1].end, other[-1].end) - max(one[0].start, other[0].start)
            assert overlap <= 0.1 * 66


def test_uncertain_characters_are_ignored():
    from types import SimpleNamespace

    from app.shorts.grouping import SceneLite

    tags = {"character": [
        {"tag": "son_goku", "mean": 0.97, "frames": 6},
        {"tag": "vegeta", "mean": 0.55, "frames": 8},
        {"tag": "kirby", "mean": 0.9, "frames": 1},
    ]}
    scene = SimpleNamespace(
        id="x", position=0, start_seconds=0, end_seconds=4, duration_seconds=4, combined_score=50,
        motion_mean=0, motion_peak=0, audio_rms_mean=0, audio_rms_peak=0, voice_ratio=0, speech_chars=0,
        tags_json=tags, categories_json={},
    )
    assert SceneLite.from_model(scene).top_characters == ["son_goku"]


def test_ad_break_announcements_are_found_by_text() -> None:
    from app.analysis.themes import announcement_ranges

    def segment(start: float, end: float, text: str) -> dict:
        return {"start_seconds": start, "end_seconds": end, "text": text}

    transcript = [
        segment(700, 703, "Finalmente regresaré a la vida."),
        segment(751, 754, "Me muero de ganas por volver a la vida, ya quiero regresar."),
        segment(765, 769, "No se vayan, dentro de un momento regresaremos con Dragon Ball Z."),
        segment(772, 775, "Aquí estamos para continuar con Dragon Ball Z."),
        segment(900, 903, "¡No se vayan!"),
    ]
    assert announcement_ranges(transcript, "Dragon Ball Z 021") == [(763.5, 776.5)]
    second = [segment(753, 756, "Aquí estamos para la segunda parte de Dragon Ball Z.")]
    assert announcement_ranges(second, "Dragon Ball Z - S01E01 - Gohan") == [(751.5, 757.5)]
    assert announcement_ranges(second, "021") == []


# ------------------------------------------- calidad del texto y agrupación


def test_word_groups_read_naturally():
    from app.shorts.subtitles import _group_words

    def groups(text: str) -> list[str]:
        words = [(i * 0.3, i * 0.3 + 0.2, word) for i, word in enumerate(text.split())]
        return [" ".join(word for _, _, word in group) for group in _group_words(words, 3, 20)]

    assert groups("Solo te tomará dos días en llegar.") == ["Solo te tomará", "dos días", "en llegar."]
    for text in ("Gohan trata de resistir el duro entrenamiento de Piccolo.", "Ellos te pueden oír, Goku."):
        result = groups(text)
        assert " ".join(result) == text
        assert not any(group.split()[-1] in ("de", "el", "te") for group in result)


def test_cues_have_no_orphan_words_or_leading_commas():
    text = "Los Tsufurujin pelearon con la ayuda de unas armas muy avanzadas que ellos mismos inventaron"
    pages = [cue.text for cue in normalize_cues([SubtitleCue(0, 6, text)])]
    assert " ".join(" ".join(pages).split()) == text
    assert all(len(page.split()) > 1 for page in pages)
    text = "Porque si los Saiyajin veían la luna llena del planeta, sufrían una gran metamorfosis y perdían"
    assert not any(cue.text.startswith(",") for cue in normalize_cues([SubtitleCue(0, 6, text)]))


def test_partial_phrases_only_show_words_heard_in_the_clip():
    from app.shorts.subtitles import collect_cues_for_window

    row = {
        "start_seconds": 8.0, "end_seconds": 12.0, "text": "No te confíes nada más", "is_low_confidence": False,
        "words": [[8.0, 8.5, "No"], [8.5, 9.0, "te"], [9.0, 9.9, "confíes"], [10.1, 10.9, "nada"], [11.0, 12.0, "más"]],
    }
    assert [cue.text for cue in collect_cues_for_window([row], 10.0, 20.0)] == ["nada más"]


def test_cuts_include_the_whole_phrase_or_leave_it_out():
    from app.shorts.candidates import CandidateDraft, CutPoint, snap_to_phrases

    def snapped(phrases, **options):
        draft = CandidateDraft(
            [], 100.0, 150.0, CutPoint("start", 100.0, 100.0, 1, ""), CutPoint("end", 150.0, 150.0, 1, ""), 1.0
        )
        snap_to_phrases(draft, phrases, max_seconds=90, **options)
        assert (draft.cut_start.seconds, draft.cut_end.seconds) == (draft.start, draft.end)
        return draft.start, draft.end

    assert snapped([(99.0, 101.0), (149.0, 151.0)]) == (98.85, 151.25)
    assert snapped([(99.0, 101.0)], excluded=[(0.0, 99.5)]) == (101.05, 150.0)
    assert snapped([(149.0, 158.0)]) == (100.0, 148.95)
    assert snapped([(110.0, 120.0)]) == (100.0, 150.0)


def test_glossary_takes_names_from_embedded_subtitles():
    from app.analysis.glossary import build_glossary

    text = (
        "1\n00:00:01,000 --> 00:00:02,000\nHoy veremos a Luffy y a Roronoa Zoro.\n\n"
        "2\n00:00:03,000 --> 00:00:04,000\n¡Vamos! Creo que Luffy ganó. Pero nadie sabe.\n\n"
        "3\n00:00:05,000 --> 00:00:06,000\nEl barco de Roronoa Zoro. Pero no.\n"
    )
    assert build_glossary("One Piece 1", text) == ["Luffy", "Roronoa Zoro"]
    known = build_glossary("Dragon Ball Z 020", "Contra los Tsufrujin.\n\nCon los Tsufrujin.")
    assert "Tsufurujin" in known and "Tsufrujin" not in known
    assert build_glossary("Sin pistas") == []


def test_whisper_loops_and_prompt_echo_are_removed():
    from app.analysis.asr import build_prompt, drop_loops, is_invented, is_prompt_echo

    def words(text: str) -> list[list]:
        return [[i, i + 0.5, word] for i, word in enumerate(text.split())]

    assert len(drop_loops(words("¡No, " * 40))) == 3
    assert len(drop_loops(words("ven aquí " * 20 + "Goku"))) == 7
    assert len(drop_loops(words("No, no, no lo hagas"))) == 5
    prompt = build_prompt(["Goku", "Gohan", "Piccolo", "Bulma"], "es")
    assert is_prompt_echo("Goku, Gohan, Piccolo, Bulma", prompt)
    assert not is_prompt_echo("¡Goku!", prompt) and not is_prompt_echo("Goku, ven aquí ahora", prompt)
    assert build_prompt([], "es") is None
    assert is_invented("¡Suscríbete al canal!") and not is_invented("¡Gracias, Goku!")


def test_quote_title_prefers_what_is_at_stake():
    from app.shorts.editing import quote_title

    def pick(*texts: str) -> str | None:
        rows = [{"start_seconds": i, "end_seconds": i + 1, "text": text} for i, text in enumerate(texts)]
        return quote_title(rows, 0, 60)

    assert pick("¿Qué tonterías estás diciendo, amigo?", "Entonces te rogamos que revivas a Goku.") == (
        "«Entonces te rogamos que revivas a Goku»"
    )
    long = "Me siento ligero, muy ligero, me siento tan ligero como una pluma en el aire."
    assert pick(long) == "«Me siento ligero, muy ligero»"
    assert pick("¡Suéltame, yo, yo!", "ya los hice esperar mucho.") == "«Ya los hice esperar mucho»"
    assert pick("¿Hicieron algo muy egoísta?", "Su poder de pelea fue aumentando") == "«Su poder de pelea fue aumentando»"


def test_split_keeps_sentence_order():
    text = (
        "Es una frase corta. Kaio-sama, por pura casualidad me estás diciendo que no me vas a mandar "
        "volando al mundo de allá abajo, ¿verdad? Fin."
    )
    assert " ".join(" ".join(cue.text for cue in normalize_cues([SubtitleCue(0, 5, text)])).split()) == text


def test_misheard_names_and_split_words_are_repaired():
    from app.analysis.asr import join_pieces, split_phrases
    from app.analysis.glossary import build_glossary, correct_names

    names = build_glossary("Dragon Ball Z")

    def fixed(text: str) -> str:
        return " ".join(word for _, _, word in correct_names([[0, 1, word] for word in text.split()], names))

    assert fixed("¡Tikoro, aún no! Kaiju-sama y el Kaiyoken") == "¡Piccolo, aún no! Kaio-sama y el Kaio-ken"
    assert fixed("Los Saiyajins vieron a Shenlong.") == "Los Saiyajins vieron a Shen Long."
    for normal in ("Cuidado, Goku. Rápido, vámonos a la Tierra.", "Mañana Gohan entrenará."):
        assert fixed(normal) == normal
    assert join_pieces([(0, 0.4, " Kaio"), (0.4, 0.8, "-sama,"), (0.9, 1.0, " ven")]) == [
        [0, 0.8, "Kaio-sama,"], [0.9, 1.0, "ven"]
    ]
    assert join_pieces([(0, 0.4, " 12"), (0.4, 0.8, ".909.")]) == [[0, 0.8, "12.909."]]
    phrases = split_phrases([[58.0, 58.3, "No"], [124.0, 124.2, "te"], [124.2, 124.8, "confíes."]])
    assert [[word for _, _, word in phrase] for phrase in phrases] == [["No", "te", "confíes."]]
    assert phrases[0][0][0] == 123.7


def test_glossary_puts_episode_names_first():
    from app.analysis.glossary import build_glossary

    assert build_glossary("Dragon Ball Z", "Hoy Oolong habla con Bulma y Kami.")[:3] == ["Bulma", "Kami-sama", "Oolong"]


def test_inner_commas_stay_and_final_ones_go():
    events = _word_dialogues([SubtitleCue(0, 2, "¡Oh, es imposible, amigo mío!")], font_size=60)
    text = [event[2].split("}")[-1] for event in events]
    assert any("¡OH," in event[2] for event in events) and not any(line.endswith(",") for line in text)


# ------------------------------------------------ ventanas de voz y selección


def test_speech_windows_are_continuous_and_cut_at_pauses():
    from app.analysis.asr import speech_windows

    # Dos conversaciones lejanas nunca comparten ventana.
    assert speech_windows([(10, 12), (12.5, 15), (60, 62)], 100) == [(9.6, 15.4), (59.6, 62.4)]
    # Charla larga: se corta en la pausa mayor, no donde se agota el límite.
    speech = [(0, 8), (8.2, 16), (17.5, 22), (22.2, 30), (30.2, 38)]
    windows = speech_windows(speech, 40)
    assert windows == [(0.0, 16.4), (17.1, 38.4)]
    many = [(i * 2.0, i * 2.0 + 1.8) for i in range(100)]
    windows = speech_windows(many, 200)
    assert all(end - start <= 28 for start, end in windows)
    assert all(a[1] <= b[0] for a, b in zip(windows, windows[1:]))
    assert all(any(start <= a and b <= end for start, end in windows) for a, b in many)
    assert speech_windows([], 50) == []


def test_phrase_strength_values_what_is_at_stake():
    from app.shorts.dialogue import phrase_strength

    assert phrase_strength("¡Entonces moriremos juntos, Kakaroto!") > phrase_strength("¿Hay alguien en casa?")
    assert phrase_strength("¡Ah!") < phrase_strength("Te haré volar en pedazos, Goku")
    assert phrase_strength("") == 0 and phrase_strength("Voy a comer algo") == 0


def _flat_scenes(scores: list[float], seconds: float = 6.0):
    from app.shorts.grouping import SceneLite

    return [
        SceneLite(
            id=str(index), position=index, start=index * seconds, end=(index + 1) * seconds,
            duration=seconds, combined_score=score,
        )
        for index, score in enumerate(scores)
    ]


def test_selection_prefers_strong_dialogue():
    from app.shorts.candidates import sliding_windows

    scenes = _flat_scenes([0.5] * 40)
    phrases = [(i * 6 + 2.5, i * 6 + 4.5) for i in range(40)]
    strengths = [0.3 if 20 <= i < 29 else 0.0 for i in range(40)]
    best = sliding_windows(scenes, phrases, target_seconds=60, min_seconds=15, max_seconds=90, strengths=strengths)[0]
    assert min(best[-1].end, 174) - max(best[0].start, 120) >= 42


def test_selection_does_not_stop_in_the_middle_of_the_climax():
    from app.shorts.candidates import sliding_windows

    scores = [0.2] * 10 + [0.9] * 9 + [0.2] * 10
    best = sliding_windows(_flat_scenes(scores), [], target_seconds=60, min_seconds=15, max_seconds=90)[0]
    assert best[-1].end >= 19 * 6


def test_clip_is_extended_to_the_outcome():
    from app.shorts.candidates import sliding_windows

    # Diálogo fuerte al principio y, pegado, un ataque que no cabría en 66 s.
    scores = [0.3] * 5 + [0.6] * 9 + [0.95] * 3 + [0.1] * 12
    phrases = [(i * 6 + 2.5, i * 6 + 4.0) for i in range(5, 14)]
    best = sliding_windows(
        _flat_scenes(scores), phrases, target_seconds=60, min_seconds=15, max_seconds=90, strengths=[0.3] * 9
    )[0]
    assert best[0].start <= 36 and best[-1].end == 17 * 6
    from app.shorts.candidates import draft_candidates_from_moments

    draft = draft_candidates_from_moments([], extra_windows=[best])[0]
    assert (draft.start, draft.end) == (best[0].start, best[-1].end)


def test_words_start_when_the_voice_is_heard():
    from app.analysis.asr import align_to_speech

    speech = [(10.0, 12.0), (15.0, 16.0)]
    assert align_to_speech([[9.6, 10.4, "Hola,"], [10.4, 12.7, "Goku"]], speech) == [
        [9.95, 10.4, "Hola,"], [10.4, 12.0, "Goku"]
    ]
    moved = align_to_speech([[14.2, 14.5, "No"], [14.5, 14.9, "te"], [14.9, 15.8, "vayas"]], speech)
    assert moved[0][0] == 14.95 and moved[-1][1] <= 16.0
    assert all(a[1] <= b[0] and a[0] < a[1] for a, b in zip(moved, moved[1:]))
    # Sin voz cerca (un susurro que el detector no ve) no se toca nada.
    assert align_to_speech([[5.0, 5.5, "eh"]], speech) == [[5.0, 5.5, "eh"]]
    assert align_to_speech([[1.0, 1.5, "ya"]], []) == [[1.0, 1.5, "ya"]]


def test_score_prefers_a_threat_over_small_talk():
    from app.shorts.candidates import draft_candidates_from_moments, score_candidates

    scenes = _flat_scenes([0.5] * 30)
    drafts = draft_candidates_from_moments([], extra_windows=[scenes[:10], scenes[10:20], scenes[20:]])
    talk = [(i * 5.0, i * 5.0 + 3, 0.05) for i in range(12)]
    threat = [(60 + i * 5.0, 60 + i * 5.0 + 3, 0.7) for i in range(12)]
    small, strong, silent = score_candidates(drafts, dialogue=talk + threat)
    assert strong.score > small.score + 10 and small.score >= silent.score


def test_every_word_gets_screen_time_even_if_times_collide():
    timed = [(1.0, 1.4, "¡Piccolo!"), (1.0, 1.5, "¡Hazlo"), (1.5, 2.0, "rápido!")]
    cues = [SubtitleCue(1.0, 1.4, "¡Piccolo!"), SubtitleCue(1.0, 2.0, "¡Hazlo rápido!")]
    events = _word_dialogues(cues, timed)
    assert len(events) == 3 and "¡PICCOLO!" in events[0][2]


def test_very_short_phrases_are_kept():
    from app.shorts.subtitles import collect_cues_for_window

    def row(start: float, end: float, text: str) -> dict:
        return {"start_seconds": start, "end_seconds": end, "text": text, "is_low_confidence": False}

    rows = [row(9.0, 10.1, "Fuera"), row(12.0, 12.16, "¡Hazlo rápido!"), row(19.95, 22, "Tarde")]
    assert [cue.text for cue in collect_cues_for_window(rows, 10.0, 20.0)] == ["¡Hazlo rápido!"]
