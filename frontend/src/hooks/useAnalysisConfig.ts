import { useCallback, useEffect, useState } from "react";
import { api, toApiError, type ApiError } from "../api/client";
import type { AnalysisConfig } from "../api/types";
import { useApiBase } from "./useApiBase";

interface ConfigState {
  config: AnalysisConfig | null;
  loading: boolean;
  error: ApiError | null;
}

/** Configuración por defecto del análisis (GET/PUT /api/analysis/config). */
export function useAnalysisConfig(enabled = true) {
  const { apiBase } = useApiBase();
  const [state, setState] = useState<ConfigState>({
    config: null,
    loading: true,
    error: null,
  });
  const [nonce, setNonce] = useState(0);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!enabled) {
      setState({ config: null, loading: false, error: null });
      return;
    }
    const controller = new AbortController();
    setState((prev) => ({ ...prev, loading: true, error: null }));
    api
      .getAnalysisConfig(controller.signal)
      .then((config) => {
        if (controller.signal.aborted) return;
        setState({ config, loading: false, error: null });
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        setState({ config: null, loading: false, error: toApiError(err) });
      });
    return () => controller.abort();
  }, [apiBase, enabled, nonce]);

  const save = useCallback(
    async (body: {
      weights?: Record<string, number>;
      thresholds?: Record<string, number>;
    }): Promise<AnalysisConfig> => {
      setSaving(true);
      try {
        const config = await api.updateAnalysisConfig(body);
        setState({ config, loading: false, error: null });
        return config;
      } finally {
        setSaving(false);
      }
    },
    [],
  );

  const reload = useCallback(() => setNonce((n) => n + 1), []);

  return { config: state.config, loading: state.loading, error: state.error, saving, save, reload };
}
