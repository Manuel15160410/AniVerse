import { useTranscript } from "../../hooks/useTranscript";
import { ErrorBanner } from "../ErrorBanner";
import { Spinner } from "../Spinner";
import { formatClock, formatProbability } from "../../lib/format";

interface TranscriptPanelProps {
  episodeId: string | null;
  enabled?: boolean;
}

/** Transcripción completa con marcas de tiempo e idioma detectado. */
export function TranscriptPanel({ episodeId, enabled = true }: TranscriptPanelProps) {
  const { transcript, loading, error, reload } = useTranscript(episodeId, enabled);

  if (!episodeId || !enabled) {
    return (
      <p className="panel-hint">
        Selecciona un episodio con análisis completado para ver su transcripción.
      </p>
    );
  }
  if (loading) {
    return (
      <div className="panel__loading">
        <Spinner />
      </div>
    );
  }
  if (error) {
    return <ErrorBanner error={error} onRetry={reload} />;
  }
  if (!transcript || transcript.items.length === 0) {
    return (
      <div className="empty-state empty-state--compact">
        <div className="empty-state__icon" aria-hidden="true">
          🗣️
        </div>
        <h3>Sin transcripción</h3>
        <p>
          Este análisis no generó segmentos de diálogo (el modelo Whisper puede no estar
          descargado o el episodio no tiene habla).
        </p>
      </div>
    );
  }

  return (
    <div className="transcript">
      <p className="transcript__meta">
        Idioma detectado:{" "}
        <strong>{transcript.language ?? "desconocido"}</strong>
        {transcript.language_probability !== null && (
          <> ({formatProbability(transcript.language_probability)} de confianza)</>
        )}
        {" · "}
        {transcript.total} segmento(s)
      </p>
      <ol className="transcript__list">
        {transcript.items.map((segment, index) => (
          <li
            key={`${index}-${segment.start_seconds}`}
            className={`transcript__item ${segment.is_low_confidence ? "transcript__item--low" : ""}`}
            title={
              segment.is_low_confidence
                ? `Baja confianza · avg_logprob: ${segment.avg_logprob ?? "—"} · no_speech_prob: ${
                    segment.no_speech_prob ?? "—"
                  }`
                : undefined
            }
          >
            <span className="transcript__time">
              {formatClock(segment.start_seconds)} - {formatClock(segment.end_seconds)}
            </span>
            <span className="transcript__text">
              {segment.text}
              {segment.is_low_confidence && <span className="transcript__low-tag">Baja confianza</span>}
            </span>
          </li>
        ))}
      </ol>
    </div>
  );
}
