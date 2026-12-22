import type { ShortCandidate } from "../../api/types";
import { api } from "../../api/client";
import { formatSecondsShort } from "../../lib/format";

const STATUS_LABELS: Record<string, { label: string; className: string }> = {
  candidate: { label: "Candidato", className: "badge--neutral" },
  preview_pending: { label: "Vista previa pendiente", className: "badge--warn" },
  preview_ready: { label: "Vista previa generada", className: "badge--info" },
  ready_to_export: { label: "Exportado", className: "badge--ok" },
  error: { label: "Error de procesamiento", className: "badge--error" },
};

export function shortStatusLabel(status: string): { label: string; className: string } {
  return STATUS_LABELS[status] ?? { label: status, className: "badge--neutral" };
}

export function ShortCandidateCard({
  candidate,
  selected,
  onSelect,
}: {
  candidate: ShortCandidate;
  selected: boolean;
  onSelect: (candidate: ShortCandidate) => void;
}) {
  const status = shortStatusLabel(candidate.status);
  const categories = (candidate.category_summary?.categories ?? [])
    .slice(0, 3)
    .map(([name]) => name);
  const llmRank = candidate.llm_review?.status === "ok" ? candidate.llm_review.rank : null;

  return (
    <article
      className={`short-card ${selected ? "short-card--selected" : ""}`}
      onClick={() => onSelect(candidate)}
      role="button"
      tabIndex={0}
      onKeyDown={(event) => {
        if (event.code === "Enter" || event.code === "Space") {
          event.preventDefault();
          onSelect(candidate);
        }
      }}
    >
      <div className="short-card__thumb">
        {candidate.thumbnail_url ? (
          <img src={api.mediaUrl(candidate.thumbnail_url) ?? undefined} alt={`Miniatura de ${candidate.title}`} loading="lazy" />
        ) : (
          <div className="short-card__thumb-placeholder" aria-hidden="true">
            🎬
          </div>
        )}
        <span className={`badge ${status.className}`}>{status.label}</span>
        {candidate.favorite ? <span className="short-card__fav" title="Favorito">★</span> : null}
      </div>
      <div className="short-card__body">
        <h4 className="short-card__title" title={candidate.title}>
          {candidate.title}
        </h4>
        <div className="short-card__meta">
          <span title="Duración del clip">⏱ {formatSecondsShort(candidate.duration_seconds)}</span>
          <span title="Tiempo de inicio en el episodio">
            ▶ {formatSecondsShort(candidate.start_seconds)}–{formatSecondsShort(candidate.end_seconds)}
          </span>
          <span title="Escenas agrupadas">🎞 {candidate.scene_count}</span>
          <span title="Reencuadre">📱 {candidate.reframe_mode ?? "—"}</span>
        </div>
        {categories.length > 0 ? (
          <div className="short-card__tags">
            {categories.map((name) => (
              <span key={name} className="chip">
                {name}
              </span>
            ))}
          </div>
        ) : null}
        <div className="short-card__score">
          <div className="scorebar">
            <div className="scorebar__fill" style={{ width: `${Math.round(candidate.score)}%` }} />
          </div>
          <span className="short-card__score-value">{Math.round(candidate.score)}</span>
          {llmRank ? (
            <span className="chip chip--llm" title={`Revisado por ${candidate.llm_review?.model}`}>
              LLM #{llmRank}
            </span>
          ) : null}
        </div>
      </div>
    </article>
  );
}
