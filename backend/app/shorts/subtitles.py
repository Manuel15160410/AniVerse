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

import difflib
import re
import textwrap
from dataclasses import dataclass, field

MAX_LINES = 2
DEFAULT_CHARS_PER_LINE = 34

_FONT_PATTERN = re.compile(r"[\w .\-]{1,60}")
_COLOUR_PATTERN = re.compile(r"&H[0-9A-Fa-f]{8}")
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
    #: "words" = pocas palabras a la vez, resaltando la que suena.
    animation: str = "none"
    words_per_group: int = 3
    uppercase: bool = False
    highlight_colour: str = "&H0000FFFF"  # amarillo

    @classmethod
    def for_shorts(cls) -> "SubtitleStyle":
        """Estilo inicial de los Shorts nuevos."""
        return cls(
            font_name="Poppins", font_size=116, bold=True, outline=6.0, shadow=3.0,
            margin_v=658, animation="words", uppercase=True,
        )

    def validate(self) -> None:
        if not _FONT_PATTERN.fullmatch(str(self.font_name)):
            raise ValueError("nombre de fuente no válido.")
        for colour in (self.primary_colour, self.outline_colour, self.shadow_colour, self.back_colour, self.highlight_colour):
            if not _COLOUR_PATTERN.fullmatch(str(colour)):
                raise ValueError(f"color ASS inválido: {colour}")
        if not 1 <= int(self.alignment) <= 9:
            raise ValueError("alignment ASS inválido (1-9).")
        if self.animation not in ("none", "words"):
            raise ValueError("animation debe ser none o words.")
        if not 1 <= int(self.words_per_group) <= 6:
            raise ValueError("words_per_group debe estar entre 1 y 6.")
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
        # Un roce con el borde sobra; una frase breve entera («¡No!») se queda.
        if overlap_end - overlap_start < min(0.2, 0.9 * (end - start)) or overlap_end <= overlap_start:
            continue
        total = max(0.05, end - start)
        fraction = (overlap_end - overlap_start) / total
        words = (row.get("words") if isinstance(row, dict) else getattr(row, "words_json", None)) or []
        if fraction >= 0.999:
            shown = text
        elif words:  # solo lo que de verdad se oye dentro del clip
            shown = " ".join(
                word for a, b, word in words if clip_start - 0.1 <= a and (a + b) / 2 <= clip_end
            )
        else:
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
    sentences = re.split(r"(?<=[.!?…。！？])\s+", text)
    buffer = ""
    for sentence in sentences:
        if buffer and len(sentence) > max_chars * max_lines:
            pieces.append(buffer)  # antes que los trozos de la frase siguiente
            buffer = ""
        while len(sentence) > max_chars * max_lines:
            head = sentence[: max_chars * max_lines]
            comma = head.rfind(",")
            space = head.rfind(" ")
            cut = comma + 1 if comma > max_chars else space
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

    return _resolve_overlaps(_paginate(merged, max_chars))


def rewrap_cues(cues: list[SubtitleCue], *, max_chars: int) -> list[SubtitleCue]:
    """Reparte de nuevo las líneas (cambio de ancho) sin fusionar carteles."""
    for cue in cues:
        cue.text = " ".join(cue.text.split())
    return _resolve_overlaps(_paginate(cues, max_chars))


def _paginate(cues: list[SubtitleCue], max_chars: int) -> list[SubtitleCue]:
    """Reparte cada cartel en páginas de ``MAX_LINES`` líneas sin perder texto."""
    final: list[SubtitleCue] = []
    for cue in cues:
        manual = cue.text.split("\n")
        if 1 < len(manual) <= MAX_LINES and all(len(line) <= max_chars for line in manual):
            final.append(cue)  # saltos de línea puestos a mano: se respetan
            continue
        pages: list[str] = []
        for piece in _split_text(cue.text, max_chars, MAX_LINES):
            lines = _balanced_wrap(piece, max_chars)
            pages += ["\n".join(lines[i : i + MAX_LINES]) for i in range(0, len(lines), MAX_LINES)]
        total_chars = sum(len(page) for page in pages) or 1
        span = cue.end - cue.start
        shown = 0
        for page in pages:
            start = cue.start + span * shown / total_chars
            shown += len(page)
            final.append(
                SubtitleCue(
                    start=round(start, 3),
                    end=round(cue.start + span * shown / total_chars, 3),
                    text=page,
                    low_confidence=cue.low_confidence,
                    fragments=list(cue.fragments),
                )
            )
    return final


def _balanced_wrap(text: str, max_chars: int) -> list[str]:
    """Como ``_wrap`` pero sin dejar una palabra suelta en la última línea."""
    lines = _wrap(text, max_chars)
    if len(lines) < 2:
        return lines
    for width in range(max(10, len(text) // len(lines)), max_chars):
        narrower = _wrap(text, width)
        if len(narrower) == len(lines):
            return narrower
    return lines


def _wrap(text: str, max_chars: int) -> list[str]:
    # El japonés/chino no separa palabras: solo ahí se parte por caracteres.
    has_cjk = bool(re.search(r"[\u3040-\u30ff\u4e00-\u9fff]", text))
    return textwrap.wrap(text, max_chars, break_long_words=has_cjk, break_on_hyphens=False)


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


TimedWord = tuple[float, float, str]


def _normalize_word(word: str) -> str:
    return re.sub(r"[^\w]", "", word).lower()


def time_cue_words(
    cues: list[SubtitleCue], timed_words: list[TimedWord] | None
) -> list[list[TimedWord]]:
    """Asigna a cada palabra de los carteles su instante real.

    El texto manda (puede estar editado a mano): se alinea con las palabras de
    la transcripción y las que no coinciden se reparten según su longitud.
    """
    words = [(position, word) for position, cue in enumerate(cues) for word in cue.text.split()]
    spoken = timed_words or []
    matcher = difflib.SequenceMatcher(
        None,
        [_normalize_word(word) for _, word in words],
        [_normalize_word(word) for _, _, word in spoken],
        autojunk=False,
    )
    known: dict[int, tuple[float, float]] = {}
    for block in matcher.get_matching_blocks():
        for offset in range(block.size):
            cue = cues[words[block.a + offset][0]]
            start, end, _ = spoken[block.b + offset]
            # Si el usuario movió el cartel, sus tiempos mandan.
            if cue.start - 0.5 <= start <= cue.end:
                known[block.a + offset] = (start, end)

    result: list[list[TimedWord]] = [[] for _ in cues]
    index = 0
    cursor = 0.0
    for position, cue in enumerate(cues):
        texts = cue.text.split()
        total = sum(len(text) + 1 for text in texts) or 1
        elapsed = 0
        cursor = max(cursor, cue.start)
        for text in texts:
            estimated = cue.start + (cue.end - cue.start) * elapsed / total
            elapsed += len(text) + 1
            estimated_end = cue.start + (cue.end - cue.start) * elapsed / total
            start, end = known.get(index, (estimated, estimated_end))
            start = max(cursor, start)
            end = max(start + 0.05, end)
            result[position].append((start, end, text))
            cursor = start + 0.08  # ninguna palabra se queda sin mostrarse
            index += 1
    return result


#: Palabras que piden otra detrás: un grupo no debería acabar en ellas.
_WEAK_WORDS = frozenset(
    "a al ante con de del desde el en entre es la las lo los mi mis me muy ni no o para pero por "
    "porque que se si sin su sus te tan tu tus un una unas unos y ya cada como cuando donde "
    "the an of to in on at and or but my your his her is are for with that".split()
)
_SENTENCE_END = (".", "!", "?", "…")


def _shown_word(word: str) -> str:
    """Como en los Shorts: sin puntos ni comas finales, que solo ensucian."""
    if word.endswith(("...", "…")):
        return word
    return word.rstrip(".,;:") or word


def _group_words(words: list[TimedWord], size: int, max_chars: int) -> list[list[TimedWord]]:
    """Reparte una frase en grupos que se leen de un vistazo.

    Prueba todos los repartos y evita palabras sueltas, grupos que acaban en
    artículo o preposición y partir después de una coma.
    """
    count = len(words)
    best: list[tuple[float, int]] = [(0.0, 0)] + [(float("inf"), 0)] * count
    for end in range(1, count + 1):
        for start in range(max(0, end - size), end):
            group = [_shown_word(word) for _, _, word in words[start:end]]
            length = sum(len(word) for word in group) + len(group) - 1
            if len(group) > 1 and length > max_chars:
                continue
            cost = best[start][0] + 1.0
            if len(group) == 1 and count > 1:
                cost += 0.6 if length >= 9 else 2.0
            if end < count and _normalize_word(group[-1]) in _WEAK_WORDS:
                cost += 1.8
            if any(word.endswith((",", ";", ":")) for _, _, word in words[start : end - 1]):
                cost += 0.8
            if cost < best[end][0]:
                best[end] = (cost, start)
    groups: list[list[TimedWord]] = []
    end = count
    while end:
        start = best[end][1]
        groups.append(words[start:end])
        end = start
    return groups[::-1]


def _word_events(
    cues: list[SubtitleCue], style: SubtitleStyle, timed_words: list[TimedWord] | None
) -> list[str]:
    """Un evento por palabra: el grupo visible con la palabra actual en color."""
    # Una frase puede ocupar varios carteles: se agrupa entera.
    sentences: list[list[TimedWord]] = []
    for word in (word for words in time_cue_words(cues, timed_words) for word in words):
        previous = sentences[-1][-1] if sentences else None
        if (
            previous is None
            or word[0] - previous[1] > 0.6
            or previous[2].rstrip("\"»”)").endswith(_SENTENCE_END)
        ):
            sentences.append([])
        sentences[-1].append(word)
    # Ancho útil en mayúsculas de Poppins (≈ 0,36 veces el tamaño por letra).
    usable = 1080 - 2 * int(style.margin_h)
    max_chars = max(8, int(usable / (0.42 * int(style.font_size))))
    groups = [
        group for words in sentences for group in _group_words(words, style.words_per_group, max_chars)
    ]

    colour = f"&H{style.highlight_colour[-6:]}&"
    base = f"&H{style.primary_colour[-6:]}&"
    events: list[str] = []
    for number, group in enumerate(groups):
        limit = groups[number + 1][0][0] if number + 1 < len(groups) else float("inf")
        texts = [
            _ass_text(word.upper() if style.uppercase else word)
            # La coma interior se queda: «¡Oh, es imposible…».
            for word in [*(word for _, _, word in group[:-1]), _shown_word(group[-1][2])]
        ]
        for position, (start, end, _) in enumerate(group):
            # Sin parpadeo entre palabras; el grupo desaparece al callar.
            until = min(group[position + 1][0] if position + 1 < len(group) else end + 0.25, limit)
            if until - start < 0.01:
                continue
            shown = " ".join(
                f"{{\\c{colour}}}{text}{{\\c{base}}}" if other == position else text
                for other, text in enumerate(texts)
            )
            # Cada grupo entra con un golpe breve de tamaño.
            pop = "{\\fscx86\\fscy86\\t(0,90,\\fscx100\\fscy100)}" if position == 0 else ""
            events.append(
                f"Dialogue: 0,{_ass_time(start)},{_ass_time(until)},AniVerse,,0,0,0,,{pop}{shown}"
            )
    return events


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
    "Style: Hook,Barlow Condensed,{hook_size},&H00FFFFFF,&H000000FF,&H00000000,&H60000000,-1,0,0,0,"
    "100,100,0,0,1,{hook_outline},0,{hook_alignment},50,50,{hook_margin},1\n"
    "\n"
    "[Events]\n"
    "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
)


def _ass_text(text: str) -> str:
    """Texto literal: neutraliza las etiquetas y escapes propios de ASS."""
    clean = text.replace("\\", "/").replace("{", "(").replace("}", ")")
    return clean.replace("\r", "").replace("\n", "\\N")


def render_ass(
    cues: list[SubtitleCue],
    style: SubtitleStyle | None = None,
    *,
    hook_text: str = "",
    hook_seconds: float = 3.0,
    hook_until: float | None = None,
    framed: bool = False,
    timed_words: list[TimedWord] | None = None,
) -> str:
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
        # Con marco, el título se apoya en el borde superior de la imagen y crece
        # hacia arriba, sobre la barra negra; sin marco va sobre la imagen.
        hook_size=89 if framed else 110,
        hook_outline=0 if framed else 6,
        hook_alignment=2 if framed else 8,
        hook_margin=1626 if framed else 260,
    )
    lines: list[str] = []
    if style.animation == "words":
        lines += _word_events(cues, style, timed_words)
        cues = []
    for cue in cues:
        text = _ass_text(cue.text.upper() if style.uppercase else cue.text)
        if cue.low_confidence:
            text = f"{{\\i1}}{text}{{\\i0}}"
        lines.append(
            f"Dialogue: 0,{_ass_time(cue.start)},{_ass_time(cue.end)},AniVerse,,0,0,0,,{text}"
        )
    if hook_text.strip():
        fade = "" if hook_until else "{\\fad(150,250)}"
        lines.append(
            f"Dialogue: 1,{_ass_time(0)},{_ass_time(hook_until or hook_seconds)},Hook,,0,0,0,,"
            f"{fade}{_ass_text(hook_text.strip().upper())}"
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
