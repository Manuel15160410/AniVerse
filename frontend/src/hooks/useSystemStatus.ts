import { useCallback, useEffect, useState } from "react";
import { api, toApiError, type ApiError } from "../api/client";
import type { SystemStatus } from "../api/types";
import { useApiBase } from "./useApiBase";

interface SystemStatusState {
  status: SystemStatus | null;
  loading: boolean;
  error: ApiError | null;
}

export function useSystemStatus() {
  const { apiBase } = useApiBase();
  const [state, setState] = useState<SystemStatusState>({
    status: null,
    loading: true,
    error: null,
  });

  const load = useCallback(async () => {
    setState((prev) => ({ ...prev, loading: true, error: null }));
    try {
      const status = await api.getSystemStatus();
      setState({ status, loading: false, error: null });
    } catch (err) {
      setState({ status: null, loading: false, error: toApiError(err) });
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load, apiBase]);

  return { ...state, reload: load };
}
