import { useCallback, useEffect, useState } from "react";
import { api, toApiError, type ApiError } from "../api/client";
import type { Project } from "../api/types";
import { useApiBase } from "./useApiBase";

interface ProjectsState {
  projects: Project[];
  total: number;
  loading: boolean;
  error: ApiError | null;
}

export function useProjects(limit = 200) {
  const { apiBase } = useApiBase();
  const [state, setState] = useState<ProjectsState>({
    projects: [],
    total: 0,
    loading: true,
    error: null,
  });
  const [nonce, setNonce] = useState(0);

  useEffect(() => {
    let cancelled = false;
    setState((prev) => ({ ...prev, loading: true, error: null }));
    api
      .listProjects(limit)
      .then((page) => {
        if (cancelled) return;
        setState({ projects: page.items, total: page.total, loading: false, error: null });
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setState({ projects: [], total: 0, loading: false, error: toApiError(err) });
      });
    return () => {
      cancelled = true;
    };
  }, [apiBase, limit, nonce]);

  const reload = useCallback(() => setNonce((n) => n + 1), []);

  return { ...state, reload };
}
