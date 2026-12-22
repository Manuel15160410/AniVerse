"""Transcripción local con faster-whisper (MIT, CTranslate2 CPU int8).

Configuración probada y documentada para reducir alucinaciones:
- Por lotes de VOZ (Silero): solo se transcriben tramos hablados. Recorrer el
  audio completo hacía que la música provocara bucles («no, no, no…» durante un
  minuto) y que se perdieran frases enteras.
- ``no_repeat_ngram_size`` y sin contexto previo: evita repeticiones y deriva.
- Confianza conservada por segmento (avg_logprob, no_speech_prob) y marcado
  de baja confianza (avg_logprob < -1.0 o no_speech_prob > 0.6) — revisable,
  no eliminado.
- Fase 3 transcribe el idioma original: NO hay traducción.
"""

from __future__ import annotations

import logging
from pathlib import Path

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
        progress_callback=None,  # noqa: ANN001
    ) -> dict:
        """Transcribe el audio (idioma original). ``language=None`` = auto.

        ``language`` acepta 'auto', 'es', 'ja', etc. ('auto' → None).
        """
        detected_language = None
        language_probability = None
        collected: list[dict] = []
        try:
            segments, info = self.pipeline.transcribe(
                str(audio_path),
                language=None if (language is None or language == "auto") else language,
                batch_size=4,
                beam_size=5,
                no_repeat_ngram_size=4,
                vad_parameters={"min_silence_duration_ms": 400, "max_speech_duration_s": 20},
                condition_on_previous_text=False,
                word_timestamps=True,  # subtítulos palabra a palabra
            )
            detected_language = getattr(info, "language", None)
            language_probability = getattr(info, "language_probability", None)
            for segment in segments:
                words = [
                    [round(float(word.start), 3), round(float(word.end), 3), word.word.strip()]
                    for word in segment.words or []
                    if word.word.strip()
                ]
                confidence = {
                    "avg_logprob": round(float(segment.avg_logprob), 4),
                    "no_speech_prob": round(float(segment.no_speech_prob), 4),
                    "is_low_confidence": (
                        float(segment.avg_logprob) < _LOW_CONF_LOGPROB
                        or float(segment.no_speech_prob) > _LOW_CONF_NOSPEECH
                    ),
                }
                if not words:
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
