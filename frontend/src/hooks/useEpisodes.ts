import { useCallback, useEffect, useState } from "react";
import { api, toApiError, type ApiError } from "../api/client";
import type { Episode, EpisodeStatus, Page } from "../api/types";
import { useApiBase } from "./useApiBase";

export interface EpisodeQuery {
  projectId: string | null;
  status: EpisodeStatus | null;
  q: string;
  limit: number;
  offset: number;
}

interface EpisodesState {
  page: Page<Episode> | null;
  loading: boolean;
  error: ApiError | null;
}

export function useEpisodes(query: EpisodeQuery) {
  const { apiBase } = useApiBase();
  const [state, setState] = useState<EpisodesState>({ page: null, loading: true, error: null });
  const [nonce, setNonce] = useState(0);
  const { projectId, status, q, limit, offset } = query;

  useEffect(() => {
    const controller = new AbortController();
    setState((prev) => ({ ...prev, loading: true, error: null }));
    api
      .listEpisodes(
        { project_id: projectId, status, q: q || null, limit, offset },
        controller.signal,
      )
      .then((page) => {
        if (controller.signal.aborted) return;
        setState({ page, loading: false, error: null });
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        setState({ page: null, loading: false, error: toApiError(err) });
      });
    return () => controller.abort();
  }, [apiBase, projectId, status, q, limit, offset, nonce]);

  const reload = useCallback(() => setNonce((n) => n + 1), []);

  return {
    episodes: state.page?.items ?? [],
    total: state.page?.total ?? 0,
    loading: state.loading,
    error: state.error,
    reload,
  };
}
