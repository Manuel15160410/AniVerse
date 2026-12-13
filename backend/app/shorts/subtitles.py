"""Subtítulos a partir de la transcripción local (faster-whisper, Fase 4).

Reglas del proyecto:
- NADA de traducción (ni local ni online): se usan los segmentos originales de
  la transcripción. Si el idioma no es español, la interfaz lo indica con
  claridad («idioma original, sin traducción local fiable»).
- Los fragmentos de baja confianza conservan su marca (nunca se presentan
  como confirmados).
- Legibilidad móvil: máx 2 líneas × ~34 caracteres, duración máxima ~5 s,
  fusión de micro-fragmentos y división en pausas de puntuación.
- Salidas: SRT, ASS (estilo configurable) y VTT (pista configurable del
  reproductor).
"""

from __future__ import annotations

from dataclasses import dataclass, field

MAX_LINES = 2
DEFAULT_CHARS_PER_LINE = 34
MAX_CUE_SECONDS = 5.0
MIN_CUE_SECONDS = 0.9


@dataclass
class SubtitleStyle:
    """Estilo de subtítulos (unidades ASS con PlayRes 1080×1920)."""

    font_name: str = "Arial"
    font_size: int = 58
    bold: bool = True
    primary_colour: str = "&H00FFFFFF"  # ASS &HAABBGGRR (blanco)
    outline_colour: str = "&H00000000"
    shadow_colour: str = "&H80000000"
    back_colour: str = "&H60000000"
    outline: float = 3.0
    shadow: float = 1.0
    border_style: int = 1  # 1=contorno+sombra, 3=caja opaca
    alignment: int = 2  # numpad ASS: 2 = abajo-centro
    margin_v: int = 340  # sobre la zona de UI de Shorts/TikTok
    margin_h: int = 60
    max_chars_per_line: int = DEFAULT_CHARS_PER_LINE
    max_lines: int = MAX_LINES

    def validate(self) -> None:
        if not 1 <= int(self.alignment) <= 9:
            raise ValueError("alignment ASS inválido (1-9).")
        if self.border_style not in (1, 3):
            raise ValueError("border_style debe ser 1 (contorno) o 3 (fondo).")
        if not 1 <= self.max_lines <= 3:
            raise ValueError("max_lines debe estar entre 1 y 3.")
        if self.max_chars_per_line < 10 or self.max_chars_per_line > 60:
            raise ValueError("max_chars_per_line fuera de rango (10-60).")
        if int(self.font_size) < 16 or int(self.font_size) > 140:
            raise ValueError("font_size fuera de rango (16-140).")


@dataclass
class SubtitleCue:
    """Cartel de subtítulo relativo al INICIO del clip (segundos)."""

    start: float
    end: float
    text: str
    low_confidence: bool = False
    fragments: list[dict] = field(default_factory=list)


def collect_cues_for_window(
    transcript_rows,
    clip_start: float,
    clip_end: float,
    *,
    language: str | None = None,
) -> list[SubtitleCue]:
    """Convierte segmentos absolutos del episodio en cues relativos al clip.

    ``transcript_rows``: objetos con start_seconds/end_seconds/text/
    is_low_confidence (TranscriptSegment o dicts equivalentes).
    """
    cues: list[SubtitleCue] = []
    for row in transcript_rows:
        start = float(row["start_seconds"] if not hasattr(row, "start_seconds") else row.start_seconds)
        end = float(row["end_seconds"] if not hasattr(row, "end_seconds") else row.end_seconds)
        text = str(row["text"] if not hasattr(row, "text") else row.text).strip()
        low = bool(row["is_low_confidence"] if not hasattr(row, "is_low_confidence") else row.is_low_confidence)
        if not text:
            continue
        overlap_start = max(start, clip_start)
        overlap_end = min(end, clip_end)
        if overlap_end - overlap_start < 0.2:
            continue
        total = max(0.05, end - start)
        fraction = (overlap_end - overlap_start) / total
        shown = text if fraction >= 0.85 else _trim_to_fraction(text, fraction)
        if not shown:
            continue
        cues.append(
            SubtitleCue(
                start=round(overlap_start - clip_start, 3),
                end=round(overlap_end - clip_start, 3),
                text=shown,
                low_confidence=low,
                fragments=[{"start": start, "end": end, "text": text}],
            )
        )
    return cues


def _trim_to_fraction(text: str, fraction: float) -> str:
    """Recorta el texto conservando palabras completas (~fracción visible)."""
    target = max(1, int(len(text) * fraction))
    if target >= len(text):
        return text
    cut = text[:target]
    if " " in cut[len(cut) // 2 :]:
        cut = cut.rsplit(" ", 1)[0]
    return cut.strip()


def _split_text(text: str, max_chars: int, max_lines: int) -> list[str]:
    """Divide texto largo en líneas/páginas respetando puntuación y palabras."""
    text = " ".join(text.split())
    if len(text) <= max_chars * max_lines:
        return [text]
    pieces: list[str] = []
    import re

    sentences = re.split(r"(?<=[.!?…。！？])\s+", text)
    buffer = ""
    for sentence in sentences:
        while len(sentence) > max_chars * max_lines:
            head = sentence[: max_chars * max_lines]
            comma = head.rfind(",")
            space = head.rfind(" ")
            cut = comma if comma > max_chars else space
            cut = cut if cut > 10 else max_chars * max_lines
            pieces.append(sentence[:cut].strip())
            sentence = sentence[cut:].strip()
        candidate = f"{buffer} {sentence}".strip() if buffer else sentence
        if len(candidate) <= max_chars * max_lines:
            buffer = candidate
        else:
            if buffer:
                pieces.append(buffer)
            buffer = sentence
    if buffer:
        pieces.append(buffer)
    return pieces


def normalize_cues(cues: list[SubtitleCue], *, max_chars: int = DEFAULT_CHARS_PER_LINE) -> list[SubtitleCue]:
    """Fusiona micro-fragmentos, divide frases largas y limita duraciones.

    Devuelve cues ordenados, sin solapes y con texto ya particionado en
    ``max_lines`` líneas de ``max_chars`` (el salto se marca con \\n y cada
    generador lo convierte a su formato).
    """
    merged: list[SubtitleCue] = []
    for cue in sorted(cues, key=lambda item: (item.start, item.end)):
        if merged:
            previous = merged[-1]
            gap = cue.start - previous.end
            combined_len = len(previous.text) + len(cue.text) + 1
            if (
                0 <= gap <= 0.35
                and combined_len <= max_chars * 2
                and (cue.end - previous.start) <= MAX_CUE_SECONDS
                and previous.low_confidence == cue.low_confidence
            ):
                previous.text = f"{previous.text} {cue.text}".strip()
                previous.end = max(previous.end, cue.end)
                previous.fragments.extend(cue.fragments)
                continue
        merged.append(
            SubtitleCue(
                start=cue.start,
                end=cue.end,
                text=cue.text,
                low_confidence=cue.low_confidence,
                fragments=list(cue.fragments),
            )
        )

    final: list[SubtitleCue] = []
    for cue in merged:
        pages = _split_text(cue.text, max_chars, MAX_LINES)
        if len(pages) <= 1:
            final.append(_wrap_lines(cue, max_chars))
            continue
        total_chars = sum(len(page) for page in pages) or 1
        cursor = cue.start
        span = cue.end - cue.start
        for order, page in enumerate(pages):
            share = max(0.4, span * (len(page) / total_chars))
            start = cursor
            end = cue.end if order == len(pages) - 1 else min(cue.end, cursor + share)
            final.append(
                SubtitleCue(
                    start=round(start, 3),
                    end=round(end, 3),
                    text=page,
                    low_confidence=cue.low_confidence,
                    fragments=list(cue.fragments),
                )
            )
            cursor = end
    return _resolve_overlaps(final)


def _wrap_lines(cue: SubtitleCue, max_chars: int) -> SubtitleCue:
    lines: list[str] = []
    # Respeta saltos de línea ya presentes (p. ej. pistas generadas a mano).
    for paragraph in cue.text.split("\n"):
        current = ""
        for word in paragraph.split():
            candidate = f"{current} {word}".strip()
            if len(candidate) <= max_chars or not current:
                current = candidate
            else:
                lines.append(current)
                current = word
        if current:
            lines.append(current)
    if len(lines) > MAX_LINES:
        text = " ".join(lines)
        lines = [text[: max_chars], text[max_chars:]]
        lines[1] = " ".join(lines[1].split()[: max(1, len(lines[1].split()) - 1)])
    cue.text = "\n".join(lines)
    return cue


def _resolve_overlaps(cues: list[SubtitleCue]) -> list[SubtitleCue]:
    cues.sort(key=lambda item: (item.start, item.end))
    for previous, current in zip(cues, cues[1:]):
        if current.start < previous.end:
            previous.end = max(previous.start + 0.2, current.start - 0.02)
    return [cue for cue in cues if cue.end > cue.start]


# ------------------------------------------------------------------ formatos


def _srt_time(seconds: float) -> str:
    seconds = max(0.0, seconds)
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    secs = int(seconds % 60)
    millis = int(round((seconds - int(seconds)) * 1000))
    if millis == 1000:
        millis = 999
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def _ass_time(seconds: float) -> str:
    seconds = max(0.0, seconds)
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    secs = seconds % 60
    return f"{hours}:{minutes:02d}:{secs:05.2f}"


def _vtt_time(seconds: float) -> str:
    base = _srt_time(seconds)
    return base.replace(",", ".")


def render_srt(cues: list[SubtitleCue]) -> str:
    """SRT estándar (UTF-8, sin BOM)."""
    blocks: list[str] = []
    for index, cue in enumerate(cues, start=1):
        text = cue.text.replace("\n", "\n")
        if cue.low_confidence:
            text = f"{text} (?)"
        blocks.append(f"{index}\n{_srt_time(cue.start)} --> {_srt_time(cue.end)}\n{text}\n")
    return "\n".join(blocks).rstrip() + "\n"


def render_vtt(cues: list[SubtitleCue]) -> str:
    blocks = ["WEBVTT", ""]
    for index, cue in enumerate(cues, start=1):
        blocks.append(f"{index}")
        blocks.append(f"{_vtt_time(cue.start)} --> {_vtt_time(cue.end)}")
        blocks.append(cue.text.replace("\n", "\n"))
        blocks.append("")
    return "\n".join(blocks).rstrip() + "\n"


_ASS_HEADER = (
    "[Script Info]\n"
    "; AniVerse Shorts Generator — subtítulos locales (sin traducción automática)\n"
    "ScriptType: v4.00+\n"
    "PlayResX: 1080\n"
    "PlayResY: 1920\n"
    "WrapStyle: 0\n"
    "ScaledBorderAndShadow: yes\n"
    "\n"
    "[V4+ Styles]\n"
    "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
    "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
    "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
    "Style: AniVerse,{font},{size},{primary},&H000000FF,{outline_c},{back_c},{bold},0,0,0,"
    "100,100,0,0,{border_style},{outline},{shadow},{alignment},{margin_h},{margin_h},{margin_v},1\n"
    "\n"
    "[Events]\n"
    "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
)


def render_ass(cues: list[SubtitleCue], style: SubtitleStyle | None = None) -> str:
    """ASS con estilo configurable (PlayRes 1080×1920)."""
    style = style or SubtitleStyle()
    style.validate()
    header = _ASS_HEADER.format(
        font=style.font_name,
        size=int(style.font_size),
        primary=style.primary_colour,
        outline_c=style.outline_colour,
        back_c=style.back_colour,
        bold=-1 if style.bold else 0,
        border_style=int(style.border_style),
        outline=float(style.outline),
        shadow=float(style.shadow),
        alignment=int(style.alignment),
        margin_h=int(style.margin_h),
        margin_v=int(style.margin_v),
    )
    lines: list[str] = []
    for cue in cues:
        text = cue.text.replace("\n", "\\N")
        if cue.low_confidence:
            text = f"{{\\i1}}{text}{{\\i0}}"
        lines.append(
            f"Dialogue: 0,{_ass_time(cue.start)},{_ass_time(cue.end)},AniVerse,,0,0,0,,{text}"
        )
    return header + "\n".join(lines) + "\n"


def describe_language(language: str | None, language_probability: float | None) -> dict:
    """Estado honesto del idioma para la interfaz."""
    if not language:
        return {
            "available": False,
            "language": None,
            "is_spanish": False,
            "note": "Sin transcripción para este episodio: los subtítulos no están disponibles.",
        }
    is_spanish = language.lower().startswith("es")
    note = (
        "Español (idioma original detectado)."
        if is_spanish
        else f"Idioma original detectado: {language}. AniVerse no traduce: solo se generan subtítulos del audio original."
    )
    return {
        "available": True,
        "language": language,
        "is_spanish": is_spanish,
        "language_probability": language_probability,
        "note": note,
    }
