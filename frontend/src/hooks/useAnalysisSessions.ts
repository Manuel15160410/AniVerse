import { useCallback, useEffect, useState } from "react";
import { api, toApiError, type ApiError } from "../api/client";
import type { AnalysisSession } from "../api/types";
import { useApiBase } from "./useApiBase";

const POLL_INTERVAL_MS = 3000;

interface SessionsState {
  sessions: AnalysisSession[];
  total: number;
  loading: boolean;
  error: ApiError | null;
}

function isActive(session: AnalysisSession | undefined | null): boolean {
  return !!session && (session.status === "queued" || session.status === "running");
}

/**
 * Historial de sesiones de análisis de un episodio.
 * Sondea cada 3 s mientras la sesión más reciente esté en cola o en ejecución.
 */
export function useAnalysisSessions(episodeId: string | null, limit = 20) {
  const { apiBase } = useApiBase();
  const [state, setState] = useState<SessionsState>({
    sessions: [],
    total: 0,
    loading: true,
    error: null,
  });
  const [nonce, setNonce] = useState(0);

  const fetchSessions = useCallback(async () => {
    if (!episodeId) {
      setState({ sessions: [], total: 0, loading: false, error: null });
      return;
    }
    try {
      const page = await api.listAnalysisSessions(episodeId, limit);
      setState({ sessions: page.items, total: page.total, loading: false, error: null });
    } catch (err) {
      setState((prev) => ({ ...prev, loading: false, error: toApiError(err) }));
    }
  }, [episodeId, limit]);

  // Carga (y recarga manual) cuando cambia el episodio.
  useEffect(() => {
    const controller = new AbortController();
    setState((prev) => ({ ...prev, loading: true, error: null }));
    void fetchSessions();
    return () => controller.abort();
  }, [apiBase, episodeId, nonce, fetchSessions]);

  // Sondeo de 3 s mientras la última sesión esté activa.
  useEffect(() => {
    const latest = state.sessions[0];
    if (!isActive(latest)) return;
    const timer = window.setInterval(() => void fetchSessions(), POLL_INTERVAL_MS);
    return () => window.clearInterval(timer);
  }, [state.sessions, fetchSessions]);

  const reload = useCallback(() => setNonce((n) => n + 1), []);

  const latest = state.sessions[0] ?? null;
  return {
    sessions: state.sessions,
    total: state.total,
    loading: state.loading,
    error: state.error,
    latest,
    analyzing: isActive(latest),
    reload,
  };
}
