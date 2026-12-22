"""Nombres propios de la serie, para que Whisper los escriba bien.

El modelo no conoce «Tsufurujin» ni «Kaio-sama» y los escribe de oído. Se le
dan como contexto dos fuentes locales: un glosario del doblaje para series
conocidas y los nombres que aparecen en los subtítulos incluidos en el vídeo.
Esos subtítulos no se copian: suelen traducir el japonés, no el doblaje.
"""

from __future__ import annotations

import difflib
import json
import logging
import re
import subprocess
import sys
import unicodedata
from collections import Counter
from pathlib import Path

from app.config import Settings

logger = logging.getLogger(__name__)

_CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0

#: Whisper solo admite ~220 tokens de contexto.
MAX_NAMES = 45
MAX_CHARACTERS = 420
_TEXT_CODECS = {"subrip", "ass", "ssa", "mov_text", "webvtt", "text"}
_LANGUAGES = {
    "spa": "es", "es": "es", "jpn": "ja", "ja": "ja", "eng": "en", "en": "en",
    "por": "pt", "pt": "pt", "fra": "fr", "fre": "fr", "fr": "fr", "ita": "it", "it": "it",
    "deu": "de", "ger": "de", "de": "de", "cat": "ca", "ca": "ca",
}

#: Grafías del doblaje latino, por palabras que aparecen en el título.
_SERIES_NAMES: dict[str, tuple[str, ...]] = {
    "dragon ball": (
        "Goku", "Gohan", "Piccolo", "Vegeta", "Krilin", "Bulma", "Milk", "Kakaroto", "Raditz",
        "Nappa", "Saiyajin", "Tsufurujin", "Kaio-sama", "Kami-sama", "Kaio-ken", "Shen Long",
        "Ten Shin Han", "Chaoz", "Yamcha", "Maestro Roshi", "Oolong", "Puar", "Bubbles", "Gregory",
        "Yajirobe", "Karin", "Freezer", "Trunks", "Cell", "Majin Boo", "Genkidama", "Kame Hame Ha",
        "Namekusei",
    ),
}

#: Cómo suenan (y por tanto cómo los escribe Whisper) algunos nombres.
_ALIASES = {
    "picoro": "Piccolo", "pikoro": "Piccolo", "tikoro": "Piccolo", "tictoro": "Piccolo", "picolo": "Piccolo",
    "sufrujin": "Tsufurujin", "sufrujins": "Tsufurujin", "saiyayin": "Saiyajin", "saiyan": "Saiyajin",
    "kaijusama": "Kaio-sama", "kaiyosama": "Kaio-sama", "kayosama": "Kaio-sama", "kaiyusama": "Kaio-sama",
    "kaijuken": "Kaio-ken", "kaiyoken": "Kaio-ken", "kaiyuken": "Kaio-ken",
    "ulong": "Oolong", "krillin": "Krilin", "yancha": "Yamcha", "tenshinhan": "Ten Shin Han",
}

_WORD = r"[A-ZÁÉÍÓÚÑÜ][\wáéíóúñü']+(?:-[\wáéíóúñü']+)*"
_NAME = re.compile(rf"{_WORD}(?: {_WORD})*")


def plain(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(char for char in text if not unicodedata.combining(char))
    return " ".join(re.sub(r"[^\w']+", " ", text).split())


def names_from_subtitles(text: str) -> list[str]:
    """Nombres propios: van en mayúscula en mitad de frase, y se repiten."""
    counts: Counter[str] = Counter()
    lowercase = Counter(re.findall(r"\b[a-záéíóúñü][\wáéíóúñü]+", text))
    for line in re.split(r"\n\s*\n", text):
        line = re.sub(r"<[^>]*>|\{[^}]*\}|^\d+\s*$|^.*-->.*$", " ", line, flags=re.MULTILINE)
        if line.upper() == line:
            continue  # todo en mayúsculas: no distingue nombres
        for match in _NAME.finditer(line):
            before = line[: match.start()].rstrip(" \n\"'«“")
            # Al empezar una frase cualquier palabra lleva mayúscula.
            if not before or before[-1] in ".!?…¡¿-—:":
                continue
            counts[match.group()] += 1
    return [
        name
        for name, count in counts.most_common()
        if count >= 2 and len(name) >= 3 and not lowercase[name.lower()]
    ]


def _parts(name: str) -> set[str]:
    return {part for part in re.split(r"\W+", plain(name)) if len(part) > 3}


def build_glossary(title: str, subtitles: str = "") -> list[str]:
    """Nombres de la serie; primero los que salen en este episodio."""
    names: list[str] = []
    for series, known in _SERIES_NAMES.items():
        if series in plain(title):
            names += known
    for name in names_from_subtitles(subtitles):
        # «Tsufrujin» frente a «Tsufurujin»: manda la grafía ya conocida.
        taken = [plain(known) for known in names]
        if _parts(name) & {part for known in taken for part in _parts(known)}:
            continue  # «Son Goku», «Gohan-chan»: honoríficos y variantes de otro
        if not difflib.get_close_matches(plain(name), taken, 1, 0.8):
            names.append(name)
    present = _parts(subtitles)
    names.sort(key=lambda name: not _parts(name) & present)
    chosen: list[str] = []
    for name in names[:MAX_NAMES]:
        if sum(len(item) + 2 for item in chosen) + len(name) > MAX_CHARACTERS:
            break
        chosen.append(name)
    return chosen


def correct_names(words: list[list], names: list[str]) -> list[list]:
    """Sustituye un nombre mal oído («Kaiju-sama») por el del glosario.

    Solo toca palabras con mayúscula y muy parecidas, y conserva sus signos.
    """
    known = {plain(name).replace(" ", ""): name for name in names}
    result: list[list] = []
    for start, end, word in words:
        match = re.fullmatch(r"(\W*)(.*?)(\W*)", word, re.DOTALL)
        before, core, after = match.groups() if match else ("", word, "")
        key = re.sub(r"\W", "", plain(core))
        replacement = _ALIASES.get(key)
        if replacement not in names:
            replacement = None
        if replacement is None and core[:1].isupper() and len(key) >= 6:
            close = difflib.get_close_matches(key, known, 1, 0.8)
            # El plural es correcto: «los Saiyajins».
            if close and key not in (close[0] + "s", close[0] + "es"):
                replacement = known[close[0]]
        result.append([start, end, f"{before}{replacement}{after}" if replacement else word])
    return result


def read_media_hints(settings: Settings, source: Path) -> tuple[str | None, str]:
    """Idioma declarado de la primera pista de audio y subtítulos incluidos."""
    from app.shorts.render import resolve_binary

    def run(binary: str, *arguments: str) -> str:
        return subprocess.run(
            [resolve_binary(settings, binary), "-v", "error", *arguments],
            capture_output=True, timeout=180, creationflags=_CREATE_NO_WINDOW,
        ).stdout.decode("utf-8", errors="replace")

    try:
        streams = json.loads(
            run(settings.ffprobe_path, "-show_streams", "-of", "json", str(source)) or "{}"
        ).get("streams", [])
        declared = [
            (stream, _LANGUAGES.get(str((stream.get("tags") or {}).get("language", "")).lower()))
            for stream in streams
        ]
        language = next((code for s, code in declared if s.get("codec_type") == "audio"), None)
        tracks = [
            (code != language, stream["index"])
            for stream, code in declared
            if stream.get("codec_type") == "subtitle" and stream.get("codec_name") in _TEXT_CODECS
        ]
        if not tracks:
            return language, ""
        text = run(
            settings.ffmpeg_path, "-nostdin", "-i", str(source),
            "-map", f"0:{min(tracks)[1]}", "-f", "srt", "-",
        )
        return language, text.replace("\r", "")
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        logger.warning("No se pudieron leer las pistas del vídeo: %s", exc)
        return None, ""
