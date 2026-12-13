import type { ShortScoreBreakdown as BreakdownType } from "../../api/types";

/** Desglose explicable de la puntuación del candidato (señal → contribución). */
export function ShortScoreBreakdown({ breakdown }: { breakdown: BreakdownType | null }) {
  if (!breakdown?.signals) {
    return <p className="muted">Sin desglose disponible para este candidato.</p>;
  }
  const signals = Object.entries(breakdown.signals);
  return (
    <div className="score-breakdown">
      <ul className="score-breakdown__list">
        {signals.map(([key, signal]) => (
          <li key={key} className="score-breakdown__row">
            <span className="score-breakdown__label">{signal.label_es ?? key}</span>
            <div className="score-breakdown__bar">
              <div
                className="score-breakdown__fill"
                style={{ width: `${Math.round((signal.normalized ?? 0) * 100)}%` }}
              />
            </div>
            <span className="score-breakdown__value">
              {((signal.normalized ?? 0) * 100).toFixed(0)}
              <small> ×{signal.weight?.toFixed(2)}</small>
            </span>
          </li>
        ))}
      </ul>
      {breakdown.start_cut ? (
        <div className="cut-notes">
          <p>
            <strong>Inicio:</strong> {breakdown.start_cut.seconds.toFixed(2)} s ·{" "}
            {breakdown.start_cut.reason}
          </p>
          {breakdown.end_cut ? (
            <p>
              <strong>Fin:</strong> {breakdown.end_cut.seconds.toFixed(2)} s ·{" "}
              {breakdown.end_cut.reason}
            </p>
          ) : null}
        </div>
      ) : null}
      {breakdown.note ? <p className="muted score-breakdown__note">{breakdown.note}</p> : null}
    </div>
  );
}
