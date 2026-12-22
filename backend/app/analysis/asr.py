"""Transcripción local con faster-whisper (MIT, CTranslate2 CPU int8).

Configuración probada y documentada para reducir alucinaciones:
- Por lotes de VOZ (Silero): solo se transcriben tramos hablados. Recorrer el
  audio completo hacía que la música provocara bucles («no, no, no…» durante un
  minuto) y que se perdieran frases enteras.
- Los nombres de la serie van como contexto, dentro de frases bien puntuadas
  para que el modelo imite también la puntuación.
- Los bucles se recortan después (``drop_loops``). ``no_repeat_ngram_size``
  prohibía repetir sílabas y deformaba palabras («la luna lena», «gravedada»).
- Confianza conservada por segmento (avg_logprob, no_speech_prob) y marcado
  de baja confianza (avg_logprob < -1.0 o no_speech_prob > 0.6) — revisable,
  no eliminado.
- Fase 3 transcribe el idioma original: NO hay traducción.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

from app.analysis.glossary import correct_names, plain

logger = logging.getLogger(__name__)

_LOW_CONF_LOGPROB = -1.0
_LOW_CONF_NOSPEECH = 0.6


def split_phrases(words: list[list], *, max_word: float = 1.2, pause: float = 0.8) -> list[list[list]]:
    """Separa el segmento en frases según la puntuación y las pausas reales.

    Whisper estira hasta varios segundos la palabra contigua a un silencio: la
    primera de una frase suena al final de su intervalo y las demás al inicio.
    """
    fixed: list[list] = []
    for index, (start, end, word) in enumerate(words):
        if end - start > max_word:
            if index == 0 or start - fixed[-1][1] > pause:
                start = round(end - 0.6, 3)
            else:
                end = round(start + 0.6, 3)
        fixed.append([start, end, word])
    # A veces la primera palabra de una frase queda anclada al final de la
    # anterior, muchos segundos antes: se devuelve junto a la siguiente.
    for index in range(len(fixed) - 1):
        start, end, word = fixed[index]
        following = fixed[index + 1][0]
        opens = index == 0 or fixed[index - 1][2].endswith((".", "!", "?", "…"))
        if opens and following - end > 1.5 and not word.endswith((".", "!", "?", "…", ",")):
            length = min(0.3, end - start)
            fixed[index] = [round(following - length, 3), following, word]
    phrases: list[list[list]] = []
    for word in fixed:
        if (
            phrases
            and word[0] - phrases[-1][-1][1] <= pause
            and not phrases[-1][-1][2].endswith((".", "!", "?", "…"))
        ):
            phrases[-1].append(word)
        else:
            phrases.append([word])
    return phrases


_PROMPT_STYLES = {
    "es": ("¡{a}! ¿Dónde está {b}? Aquí estoy.", "Personajes y lugares"),
    "en": ("{a}! Where is {b}? I'm right here.", "Characters and places"),
}


def build_prompt(names: list[str], language: str | None) -> str | None:
    names = names[:20]  # con demasiados, el modelo deja de hacerles caso
    if not names:
        return None
    style = _PROMPT_STYLES.get(language or "")
    if style is None:
        return ", ".join(names) + "."
    example, label = style
    return f"{example.format(a=names[0], b=names[min(1, len(names) - 1)])} {label}: {', '.join(names)}."


def join_pieces(pieces: list[tuple[float, float, str]]) -> list[list]:
    """Une los trozos de una misma palabra: « Kaio» + «-sama», « 12» + «.909»."""
    words: list[list] = []
    for start, end, text in pieces:
        if not text.strip():
            continue
        if words and re.match(r"[-.,]\w", text):
            words[-1][1] = round(end, 3)
            words[-1][2] += text.strip()
        else:
            words.append([round(start, 3), round(end, 3), text.strip()])
    return words


def drop_loops(words: list[list], *, keep: int = 3, max_length: int = 6) -> list[list]:
    """Recorta «no, no, no, no…»: una secuencia repetida se deja ``keep`` veces."""
    result: list[list] = []
    keys: list[str] = []
    for word in words:
        result.append(word)
        keys.append(plain(word[2]))
        for length in range(1, max_length + 1):
            span = length * (keep + 1)
            if len(keys) >= span and keys[-span:] == keys[-length:] * (keep + 1):
                del result[-length:], keys[-length:]
                break
    return result


def is_prompt_echo(text: str, prompt: str | None) -> bool:
    """Con gritos o música, Whisper a veces devuelve el propio contexto."""
    spoken = plain(text)
    return bool(prompt) and len(spoken.split()) >= 4 and spoken in plain(prompt or "")


class WhisperASR:
    """Wrapper de faster-whisper con modelo local (sin descargas en runtime)."""

    def __init__(
        self,
        model_dir: Path,
        *,
        device: str = "cpu",
        compute_type: str = "int8",
        cpu_threads: int = 8,
    ) -> None:
        from faster_whisper import BatchedInferencePipeline, WhisperModel

        if not model_dir.is_dir():
            raise FileNotFoundError(f"Modelo Whisper no encontrado: {model_dir}")
        self.model = WhisperModel(
            str(model_dir),
            device=device,
            compute_type=compute_type,
            cpu_threads=cpu_threads,
            num_workers=1,
            local_files_only=True,
        )
        self.pipeline = BatchedInferencePipeline(self.model)
        self.device = device
        logger.info("faster-whisper cargado [%s/%s] desde %s", device, compute_type, model_dir)

    def transcribe(
        self,
        audio_path: Path,
        *,
        language: str | None = None,
        names: list[str] | None = None,
        progress_callback=None,  # noqa: ANN001
    ) -> dict:
        """Transcribe el audio (idioma original). ``language=None`` = auto.

        ``language`` acepta 'auto', 'es', 'ja', etc. ('auto' → None).
        """
        detected_language = None
        language_probability = None
        collected: list[dict] = []
        try:
            from faster_whisper.audio import decode_audio

            audio = decode_audio(str(audio_path))
            if language is None or language == "auto":
                # El principio suele ser el opening, a menudo en japonés.
                middle = audio[len(audio) // 4 :] if len(audio) > 600 * 16000 else audio
                language, language_probability, _ = self.model.detect_language(
                    middle, vad_filter=True, language_detection_segments=4
                )
            prompt = build_prompt(names or [], language)
            segments, info = self.pipeline.transcribe(
                audio,
                language=language,
                initial_prompt=prompt,
                batch_size=4,
                beam_size=5,
                vad_parameters={"min_silence_duration_ms": 400, "max_speech_duration_s": 20},
                condition_on_previous_text=False,
                word_timestamps=True,  # subtítulos palabra a palabra
            )
            detected_language = getattr(info, "language", None)
            if language_probability is None:
                language_probability = getattr(info, "language_probability", None)
            for segment in segments:
                words = join_pieces(
                    [(float(word.start), float(word.end), word.word) for word in segment.words or []]
                )
                words = drop_loops(correct_names(words, names or []))
                confidence = {
                    "avg_logprob": round(float(segment.avg_logprob), 4),
                    "no_speech_prob": round(float(segment.no_speech_prob), 4),
                    "is_low_confidence": (
                        float(segment.avg_logprob) < _LOW_CONF_LOGPROB
                        or float(segment.no_speech_prob) > _LOW_CONF_NOSPEECH
                    ),
                }
                if not words and segment.text.strip():
                    collected.append(
                        {
                            "start": round(float(segment.start), 3),
                            "end": round(float(segment.end), 3),
                            "text": segment.text.strip(),
                            "words": [],
                            **confidence,
                        }
                    )
                for phrase in split_phrases(words):
                    if is_prompt_echo(" ".join(word for _, _, word in phrase), prompt):
                        continue
                    collected.append(
                        {
                            "start": phrase[0][0],
                            "end": phrase[-1][1],
                            "text": " ".join(word for _, _, word in phrase),
                            "words": phrase,
                            **confidence,
                        }
                    )
                if progress_callback:
                    progress_callback(int(segment.end), None)
        except Exception:
            logger.exception("Fallo de transcripción en %s", audio_path)
            raise
        return {
            "language": detected_language,
            "language_probability": round(float(language_probability), 4) if language_probability else None,
            "segments": collected,
        }
