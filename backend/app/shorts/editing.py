"""Edición de un Short: montaje, efectos, subtítulos y ficha de publicación.

Los ajustes viven en ``ShortClipConfig.options_json['edit']``; no hace falta
migrar la base de datos. Nada de esto modifica el vídeo original.
"""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any

from sqlalchemy import select

from app.core.errors import AppError
from app.db.models import (
    Episode,
    ShortCandidate,
    ShortClipConfig,
    ShortReframe,
    ShortSubtitle,
    TranscriptSegment,
)
from app.shorts.subtitles import (
    SubtitleCue,
    SubtitleStyle,
    TimedWord,
    collect_cues_for_window,
    normalize_cues,
    render_ass,
    render_srt,
    render_vtt,
    rewrap_cues,
)

MIN_CLIP_SECONDS = 3.0
#: YouTube admite Shorts de hasta 3 minutos.
MAX_CLIP_SECONDS = 180.0

DEFAULT_EDIT: dict[str, Any] = {
    "hook_text": "",
    "hook_seconds": 3.0,
    "hook_always": False,
    "speed": 1.0,
    "volume": 1.0,
    "normalize_audio": True,
    "fade_seconds": 0.0,
    "color": "none",
    "remaster": True,
    "music_path": "",
    "music_volume": 0.25,
}


def edit_settings(config: ShortClipConfig | None) -> dict[str, Any]:
    stored = ((config.options_json or {}).get("edit") or {}) if config else {}
    return {**DEFAULT_EDIT, **{k: v for k, v in stored.items() if k in DEFAULT_EDIT}}


def edited_at(config: ShortClipConfig | None) -> float:
    return float((config.options_json or {}).get("edited_at") or 0.0) if config else 0.0


def mark_edited(config: ShortClipConfig, *, affects_render: bool, **changes: Any) -> None:
    """Anota la edición (JSON nuevo: SQLAlchemy no detecta cambios internos)."""
    options = dict(config.options_json or {})
    options["user_edited"] = True
    if affects_render:
        options["edited_at"] = time.time()
    options.update(changes)
    config.options_json = options


# ---------------------------------------------------------------- subtítulos


def cues_from_record(subtitle: ShortSubtitle | None) -> list[SubtitleCue]:
    payload = ((subtitle.cues_json or {}).get("cues") or []) if subtitle else []
    return [
        SubtitleCue(
            start=float(cue["start"]),
            end=float(cue["end"]),
            text=str(cue["text"]),
            low_confidence=bool(cue.get("low_confidence", False)),
            fragments=cue.get("fragments") or [],
        )
        for cue in payload
    ]


def style_from_record(subtitle: ShortSubtitle | None) -> SubtitleStyle:
    """Estilo validado; un valor inválido es un error del usuario, no un 500."""
    known = SubtitleStyle.__dataclass_fields__
    stored = (subtitle.style_json or {}) if subtitle else {}
    try:
        style = SubtitleStyle(**{key: value for key, value in stored.items() if key in known})
        style.validate()
    except (TypeError, ValueError) as exc:
        raise AppError(422, "invalid_subtitle_style", f"Estilo de subtítulos inválido: {exc}") from exc
    return style


def store_cues(subtitle: ShortSubtitle, cues: list[SubtitleCue], *, edited: bool) -> None:
    subtitle.cues_json = {
        "edited": edited,
        "cues": [
            {
                "start": round(cue.start, 3),
                "end": round(cue.end, 3),
                "text": cue.text,
                "low_confidence": cue.low_confidence,
                "fragments": cue.fragments,
            }
            for cue in cues
        ],
    }
    subtitle.available = bool(cues)
    subtitle.low_confidence_count = sum(1 for cue in cues if cue.low_confidence)


def write_subtitle_files(subtitle: ShortSubtitle, directory: Path, *, speed: float = 1.0) -> None:
    """Escribe SRT/VTT/ASS sincronizados con el vídeo FINAL (tras la velocidad)."""
    cues = cues_from_record(subtitle)
    if not cues:
        subtitle.srt_path = subtitle.ass_path = subtitle.vtt_path = None
        return
    style = style_from_record(subtitle)
    timed = [
        SubtitleCue(cue.start / speed, cue.end / speed, cue.text, cue.low_confidence)
        for cue in cues
    ]
    directory.mkdir(parents=True, exist_ok=True)
    contents = {
        "srt": render_srt(timed),
        "ass": render_ass(timed, style),
        "vtt": render_vtt(timed),
    }
    for extension, content in contents.items():
        path = directory / f"subtitles.{extension}"
        path.write_text(content, encoding="utf-8")
        setattr(subtitle, f"{extension}_path", str(path))


def write_burn_file(
    subtitle: ShortSubtitle | None,
    edit: dict[str, Any],
    directory: Path,
    *,
    framed: bool = False,
    clip_seconds: float = MAX_CLIP_SECONDS,
    timed_words: list[TimedWord] | None = None,
) -> Path | None:
    """ASS que se quema en el render: subtítulos activos + título de gancho."""
    burn = bool(subtitle and subtitle.available and subtitle.enabled and subtitle.burned_in)
    cues = cues_from_record(subtitle) if burn else []
    hook = str(edit.get("hook_text") or "").strip()
    if not cues and not hook:
        return None
    path = directory / "burn.ass"
    path.write_text(
        render_ass(
            cues,
            style_from_record(subtitle),
            hook_text=hook,
            hook_seconds=float(edit["hook_seconds"]) * float(edit["speed"]),
            hook_until=clip_seconds if edit["hook_always"] else None,
            framed=framed,
            timed_words=timed_words,
        ),
        encoding="utf-8",
    )
    return path


def set_user_cues(subtitle: ShortSubtitle, items: list[dict], clip_duration: float) -> None:
    cues: list[SubtitleCue] = []
    for item in sorted(items, key=lambda entry: entry["start"]):
        text = str(item["text"]).strip()
        start = max(0.0, float(item["start"]))
        end = min(clip_duration, float(item["end"]))
        if not text:
            continue
        if end <= start:
            raise AppError(
                422, "invalid_cue", f"El subtítulo «{text[:40]}» termina antes de empezar o queda fuera del clip."
            )
        if cues and start < cues[-1].end:
            cues[-1].end = start
            if cues[-1].end <= cues[-1].start:
                raise AppError(422, "invalid_cue", f"El subtítulo «{text[:40]}» se solapa con el anterior.")
        cues.append(SubtitleCue(start, end, text))
    store_cues(subtitle, cues, edited=True)


def rewrap_record(subtitle: ShortSubtitle) -> None:
    style = style_from_record(subtitle)
    edited = bool((subtitle.cues_json or {}).get("edited"))
    store_cues(
        subtitle, rewrap_cues(cues_from_record(subtitle), max_chars=style.max_chars_per_line), edited=edited
    )


# ------------------------------------------------------------------- montaje


def trim_clip(
    db,
    candidate: ShortCandidate,
    episode: Episode | None,
    subtitle: ShortSubtitle | None,
    reframe: ShortReframe | None,
    *,
    start: float,
    end: float,
) -> bool:
    """Cambia entrada/salida conservando los subtítulos editados a mano."""
    start, end = round(float(start), 3), round(float(end), 3)
    limit = float(episode.duration_seconds or 0.0) if episode else 0.0
    if start < 0 or (limit and end > limit + 0.05):
        raise AppError(422, "invalid_trim", "El corte queda fuera de la duración del episodio.")
    if not MIN_CLIP_SECONDS <= end - start <= MAX_CLIP_SECONDS:
        raise AppError(
            422,
            "invalid_trim",
            f"El Short debe durar entre {MIN_CLIP_SECONDS:.0f} y {MAX_CLIP_SECONDS:.0f} segundos.",
        )
    old_start, old_end = candidate.start_seconds, candidate.end_seconds
    if abs(start - old_start) < 0.001 and abs(end - old_end) < 0.001:
        return False

    if subtitle is not None:
        rows = db.scalars(
            select(TranscriptSegment)
            .where(TranscriptSegment.session_id == candidate.session_id)
            .order_by(TranscriptSegment.start_seconds.asc())
        ).all()
        max_chars = style_from_record(subtitle).max_chars_per_line

        def from_transcript(window_start: float, window_end: float) -> list[SubtitleCue]:
            if window_end - window_start < 0.2:
                return []
            found = normalize_cues(
                collect_cues_for_window(rows, window_start, window_end), max_chars=max_chars
            )
            for cue in found:
                cue.start += window_start - start
                cue.end += window_start - start
            return found

        if (subtitle.cues_json or {}).get("edited"):
            kept: list[SubtitleCue] = []
            for cue in cues_from_record(subtitle):
                cue.start = max(0.0, cue.start + old_start - start)
                cue.end = min(end - start, cue.end + old_start - start)
                if cue.end - cue.start >= 0.1:
                    kept.append(cue)
            # Solo el metraje recién incorporado se rellena con la transcripción.
            before = from_transcript(start, min(old_start, end))
            after = from_transcript(max(old_end, start), end)
            store_cues(subtitle, before + kept + after, edited=True)
        else:
            store_cues(subtitle, from_transcript(start, end), edited=False)

    candidate.start_seconds, candidate.end_seconds = start, end
    candidate.duration_seconds = round(end - start, 3)
    if reframe is not None and reframe.plan_json:
        reframe.plan_json = {k: v for k, v in reframe.plan_json.items() if k != "track"}
    return True


# --------------------------------------------------------------- publicación


#: Nombres del doblaje latino para etiquetas japonesas de Danbooru.
_CHARACTER_NAMES = {
    "son_goku": "Goku",
    "son_gohan": "Gohan",
    "son_goten": "Goten",
    "kuririn": "Krilin",
    "chi-chi_(dragon_ball)": "Milk",
    "muten_roushi": "Maestro Roshi",
    "tenshinhan": "Ten Shin Han",
    "chaozu": "Chaoz",
    "beerus": "Bills",
    "android_17": "Androide 17",
    "android_18": "Androide 18",
}


def _display_tag(tag: str) -> str:
    if tag in _CHARACTER_NAMES:
        return _CHARACTER_NAMES[tag]
    return " ".join(re.sub(r"\(.*?\)", " ", tag).replace("_", " ").split()).title()


def _hashtag(text: str) -> str:
    return "#" + re.sub(r"[^\w]", "", text).lower()


#: Frases en presente con el personaje delante: (con rival/compañero, en solitario).
_NARRATIVE_TEMPLATES: dict[str, tuple[str, str]] = {
    "fight": ("{a} se enfrenta a {b}", "{a} entra en combate"),
    "action": ("{a} y {b} en plena acción", "{a} en plena acción"),
    "transformation": ("{a} se transforma frente a {b}", "{a} se transforma"),
    "power_up": ("{a} libera su poder frente a {b}", "{a} libera su poder"),
    "special_attack": ("{a} lanza su ataque especial frente a {b}", "{a} lanza su ataque especial"),
    "drama": ("{a} y {b} se encaran", "{a} vive un momento dramático"),
    "emotional": ("{a} y {b} en su momento más emotivo", "{a} en su momento más emotivo"),
    "reveal": ("{a} descubre algo inesperado sobre {b}", "{a} descubre algo inesperado"),
    "tension": ("{a} y {b} en máxima tensión", "{a} en máxima tensión"),
}


def _characters(summary: dict) -> list[str]:
    """Personajes con presencia clara; una etiqueta suelta suele ser un error."""
    minimum = max(1, 0.3 * int(summary.get("scene_count") or 0))
    names = [
        _display_tag(name) for name, count in (summary.get("characters") or [])[:3] if count >= minimum
    ]
    return [name for name in dict.fromkeys(names) if name]


def narrative_title(summary: dict) -> str | None:
    """«Goku se enfrenta a Vegeta»: propuesta a revisar, basada en etiquetas."""
    names = _characters(summary)
    if not names:
        return None
    for category, _ in summary.get("categories") or []:
        if category in _NARRATIVE_TEMPLATES:
            pair, single = _NARRATIVE_TEMPLATES[category]
            return pair.format(a=names[0], b=names[1]) if len(names) > 1 else single.format(a=names[0])
    return None


#: Vocabulario de combate y de lo que está en juego: hace mejor título.
_STRONG_WORDS = re.compile(
    r"\b(?:mat|muer|mor[ií]|mur|poder|pele|luch|atac|ataque|destru|venc|derrot|gan(?:ar|as|aré)|reviv|"
    r"viv[oa]|salv|elimin|acab(?:ar|es|aré)|venganza|guerrer|fuerte|monstruo|transform|invadir|deseo|"
    r"kill|die|dead|fight|power|destroy|save|strong)",
    re.IGNORECASE,
)


def quote_title(transcript: list[dict], start: float, end: float) -> str | None:
    """La frase más expresiva del clip, literal: nunca afirma algo falso."""
    best: tuple[float, str] | None = None
    for segment in transcript:
        if segment["start_seconds"] < start or segment["end_seconds"] > end:
            continue
        for sentence in re.findall(r"[^.!?…]+[.!?…]*", segment["text"]):
            text = sentence.strip(" .,")
            if len(text.split()) > 10 and text[:1] not in "¡¿":
                # Frase larga: sirve su comienzo hasta una coma.
                heads = [text[: match.start()] for match in re.finditer(",", text)]
                text = next((head for head in reversed(heads) if len(head.split()) <= 10), text)
            words = len(text.split())
            if 3 <= words <= 10 and len(text) <= 60:
                value = 0.15 * words + (2.0 if text.endswith("!") else 1.2 if text.endswith("?") else 0.0)
                value += 1.0 * min(2, len(_STRONG_WORDS.findall(text)))
                # Un nombre propio (mayúscula en mitad de frase) sitúa al espectador.
                value += 1.0 * bool(re.search(r"[a-záéíóúñ,] [A-ZÁÉÍÓÚÑ]", text))
                value -= 0.8 * bool(re.match(r"[¡¿]?(?:y|pero|que|porque|sí|no) ", text, re.IGNORECASE))
                spoken = re.findall(r"\w+", text.lower())
                value -= 2.0 * any(left == right for left, right in zip(spoken, spoken[1:]))  # titubeos
                if best is None or value > best[0]:
                    best = (value, text)
    if best is None:
        return None
    # Solo la primera letra: el resto conserva los nombres propios.
    return "«" + re.sub(r"[^\W\d_]", lambda match: match[0].upper(), best[1], count=1) + "»"


def _series_name(summary: dict, episode_title: str) -> str:
    """Serie según el título del episodio o el sufijo de Danbooru «(dragon_ball)»."""
    name = re.split(
        r"\s*(?:[-–|:]|\b(?:ep|cap|episodio|cap[ií]tulo|temporada|s\d+)\b\.?|\b\d)", episode_title, maxsplit=1, flags=re.IGNORECASE
    )[0].strip()
    if 2 <= len(name) <= 40:
        return name
    for tag, _ in summary.get("characters") or []:
        if match := re.search(r"\(([^()]+)\)$", tag):
            return match[1].replace("_", " ")
    return ""


def publish_kit(candidate: ShortCandidate, episode: Episode | None, hook_text: str = "") -> dict:
    """Título, descripción y hashtags sugeridos a partir del análisis local."""
    from app.analysis.prompts import get_category

    summary = candidate.category_summary_json or {}
    characters = _characters(summary)
    labels = [
        category.label_es
        for name, _ in (summary.get("categories") or [])[:2]
        if (category := get_category(name)) is not None
    ]
    series = episode.title if episode else ""
    automatic = re.match(r"^Candidato \d+:", candidate.title or "")
    headline = hook_text.strip() or ("" if automatic else (candidate.title or "").strip())
    if not headline:
        moment = labels[0] if labels else "Momento destacado"
        headline = f"{characters[0]}: {moment}" if characters else moment
    # Pocos hashtags y concretos: serie, personaje y género, dentro del título.
    names = [_series_name(summary, series), *characters[:1], "anime", "shorts"]
    hashtags = [tag for tag in dict.fromkeys(_hashtag(name) for name in names) if len(tag) > 1]
    title = headline[:95].rstrip()
    for tag in hashtags[:3]:
        if len(title) + len(tag) + 1 <= 100:
            title += f" {tag}"
    lines = [headline]
    if series:
        lines.append(f"Episodio: {series}")
    if characters:
        lines.append(f"Personajes: {', '.join(characters)}")
    return {
        "title": title,
        "description": "\n".join([*lines, "", " ".join(hashtags)]),
        "hashtags": hashtags,
    }
