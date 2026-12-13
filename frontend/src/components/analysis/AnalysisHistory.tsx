import type { AnalysisSession } from "../../api/types";
import type { BadgeVariant } from "../Badge";
import { Badge } from "../Badge";
import { EmptyState } from "../EmptyState";
import {
  ANALYSIS_STATUS_LABEL,
  formatDateTime,
  formatMemoryMb,
  formatSecondsShort,
} from "../../lib/format";
import { ANALYSIS_STATUS_VARIANT } from "../../lib/status";

function sessionVariant(status: string): BadgeVariant {
  return (ANALYSIS_STATUS_VARIANT as Record<string, BadgeVariant>)[status] ?? "muted";
}

function sessionLabel(status: string): string {
  return (ANALYSIS_STATUS_LABEL as Record<string, string>)[status] ?? status;
}

interface AnalysisHistoryProps {
  sessions: AnalysisSession[];
  loading: boolean;
  onRetry?: () => void;
}

/** Historial de sesiones de análisis (estado, etapa, duración, VRAM/RAM, avisos). */
export function AnalysisHistory({ sessions, loading, onRetry }: AnalysisHistoryProps) {
  if (loading) {
    return (
      <div className="history-skeletons">
        <div className="skeleton skeleton--text" />
        <div className="skeleton skeleton--text skeleton--short" />
      </div>
    );
  }
  if (sessions.length === 0) {
    return (
      <EmptyState
        icon="🕘"
        title="Sin historial todavía"
        description="Lanza un análisis para ver aquí las sesiones con su duración y avisos."
        action={
          onRetry ? (
            <button type="button" className="btn btn--ghost" onClick={onRetry}>
              Reintentar
            </button>
          ) : undefined
        }
      />
    );
  }

  return (
    <ul className="history-list">
      {sessions.map((session) => {
        const warnings = session.timings_json?.warnings ?? [];
        return (
          <li key={session.id} className="card history-item">
            <div className="history-item__top">
              <Badge variant={sessionVariant(session.status)}>{sessionLabel(session.status)}</Badge>
              {session.stage && <span className="history-item__stage">{session.stage}</span>}
              <span className="history-item__date">{formatDateTime(session.created_at)}</span>
            </div>
            {session.error && <p className="history-item__error">{session.error}</p>}
            {session.message && !session.error && (
              <p className="history-item__message">{session.message}</p>
            )}
            <dl className="history-item__meta">
              <div>
                <dt>Duración</dt>
                <dd>{formatSecondsShort(session.analysis_seconds)}</dd>
              </div>
              <div>
                <dt>Escenas</dt>
                <dd>{session.scene_count ?? "—"}</dd>
              </div>
              <div>
                <dt>VRAM pico</dt>
                <dd>{formatMemoryMb(session.vram_peak_mb)}</dd>
              </div>
              <div>
                <dt>RAM pico</dt>
                <dd>{formatMemoryMb(session.ram_peak_mb)}</dd>
              </div>
            </dl>
            {warnings.length > 0 && (
              <ul className="history-warnings">
                {warnings.map((warning, index) => (
                  <li key={index} className="history-warning">
                    ⚠ {warning}
                  </li>
                ))}
              </ul>
            )}
          </li>
        );
      })}
    </ul>
  );
}
