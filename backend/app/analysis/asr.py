"""Transcripción local con faster-whisper (MIT, CTranslate2 CPU int8).

Configuración probada y documentada para reducir alucinaciones:
- ``vad_filter=True``: no se transcriben silencios (nada inventado en música
  instrumental extensa como OP/ED; los cortes de música quedan fuera).
- ``condition_on_previous_text=False``: evita la deriva entre segmentos.
- ``beam_size=1`` + ``temperature=0.0``: greedy, más rápido y estable.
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
        from faster_whisper import WhisperModel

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
            segments, info = self.model.transcribe(
                str(audio_path),
                language=None if (language is None or language == "auto") else language,
                beam_size=1,
                temperature=0.0,
                vad_filter=True,
                vad_parameters={"min_silence_duration_ms": 500},
                condition_on_previous_text=False,
                word_timestamps=True,  # subtítulos palabra a palabra
            )
            detected_language = getattr(info, "language", None)
            language_probability = getattr(info, "language_probability", None)
            for segment in segments:
                collected.append(
                    {
                        "start": round(float(segment.start), 3),
                        "end": round(float(segment.end), 3),
                        "text": segment.text.strip(),
                        "words": [
                            [round(float(word.start), 3), round(float(word.end), 3), word.word.strip()]
                            for word in segment.words or []
                        ],
                        "avg_logprob": round(float(segment.avg_logprob), 4),
                        "no_speech_prob": round(float(segment.no_speech_prob), 4),
                        "is_low_confidence": (
                            float(segment.avg_logprob) < _LOW_CONF_LOGPROB
                            or float(segment.no_speech_prob) > _LOW_CONF_NOSPEECH
                        ),
                    }
                )
                if progress_callback and len(collected) % 10 == 0:
                    progress_callback(int(segment.end), None)
        except Exception:
            logger.exception("Fallo de transcripción en %s", audio_path)
            raise
        return {
            "language": detected_language,
            "language_probability": round(float(language_probability), 4) if language_probability else None,
            "segments": collected,
        }
