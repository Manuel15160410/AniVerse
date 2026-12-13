import { useCallback, useEffect, useState } from "react";
import { api, toApiError, type ApiError } from "../../api/client";
import type { Scene } from "../../api/types";
import { ErrorBanner } from "../ErrorBanner";
import { Spinner } from "../Spinner";
import { SceneCard } from "./SceneCard";
import { useApiBase } from "../../hooks/useApiBase";

interface CandidatesPanelProps {
  episodeId: string | null;
  enabled?: boolean;
  top?: number;
}

/** Top N escenas por puntuación (candidatas a clip). */
export function CandidatesPanel({ episodeId, enabled = true, top = 10 }: CandidatesPanelProps) {
  const { apiBase } = useApiBase();
  const [candidates, setCandidates] = useState<Scene[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<ApiError | null>(null);
  const [nonce, setNonce] = useState(0);

  useEffect(() => {
    if (!episodeId || !enabled) {
      setCandidates([]);
      setTotal(0);
      setLoading(false);
      setError(null);
      return;
    }
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    api
      .listCandidates(episodeId, top, controller.signal)
      .then((page) => {
        if (controller.signal.aborted) return;
        setCandidates(page.items);
        setTotal(page.total);
        setLoading(false);
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        setLoading(false);
        setError(toApiError(err));
      });
    return () => controller.abort();
  }, [apiBase, episodeId, enabled, top, nonce]);

  const replaceScene = useCallback((scene: Scene) => {
    setCandidates((prev) => prev.map((item) => (item.id === scene.id ? scene : item)));
  }, []);

  if (!episodeId || !enabled) {
    return (
      <p className="panel-hint">
        Analiza el episodio para calcular los candidatos a clip (top {top} por puntuación).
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
    return <ErrorBanner error={error} onRetry={() => setNonce((value) => value + 1)} />;
  }
  if (candidates.length === 0) {
    return (
      <div className="empty-state empty-state--compact">
        <div className="empty-state__icon" aria-hidden="true">
          🏆
        </div>
        <h3>Sin candidatos</h3>
        <p>El análisis no generó escenas suficientes para calcular un top {top}.</p>
      </div>
    );
  }

  return (
    <>
      <p className="scenes-count">
        Top {candidates.length} de {total} escena(s) por puntuación
        <button
          type="button"
          className="btn btn--ghost btn--sm candidates-refresh"
          onClick={() => setNonce((value) => value + 1)}
        >
          Actualizar
        </button>
      </p>
      <div className="scenes-grid">
        {candidates.map((scene) => (
          <SceneCard key={scene.id} scene={scene} onUpdated={replaceScene} />
        ))}
      </div>
    </>
  );
}
