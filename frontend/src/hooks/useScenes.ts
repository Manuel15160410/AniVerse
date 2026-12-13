import { useCallback, useEffect, useState } from "react";
import { api, toApiError, type ApiError } from "../api/client";
import type { Scene, SceneQuery } from "../api/types";
import { useApiBase } from "./useApiBase";

interface ScenesState {
  items: Scene[];
  total: number;
  loading: boolean;
  error: ApiError | null;
}

/** Lista de escenas del episodio con filtros/orden del backend. */
export function useScenes(episodeId: string | null, params: SceneQuery, enabled = true) {
  const { apiBase } = useApiBase();
  const [state, setState] = useState<ScenesState>({
    items: [],
    total: 0,
    loading: true,
    error: null,
  });
  const [nonce, setNonce] = useState(0);
  const { order, category, tag, min_score, limit, offset, session_id } = params;

  useEffect(() => {
    if (!episodeId || !enabled) {
      setState({ items: [], total: 0, loading: false, error: null });
      return;
    }
    const controller = new AbortController();
    setState((prev) => ({ ...prev, loading: true, error: null }));
    api
      .listScenes(
        episodeId,
        {
          order: order ?? "score_desc",
          category: category || null,
          tag: tag?.trim() || null,
          min_score: min_score ?? null,
          limit: limit ?? 100,
          offset: offset ?? 0,
          session_id: session_id ?? null,
        },
        controller.signal,
      )
      .then((page) => {
        if (controller.signal.aborted) return;
        setState({ items: page.items, total: page.total, loading: false, error: null });
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        setState((prev) => ({ ...prev, loading: false, error: toApiError(err) }));
      });
    return () => controller.abort();
  }, [
    apiBase,
    episodeId,
    enabled,
    order,
    category,
    tag,
    min_score,
    limit,
    offset,
    session_id,
    nonce,
  ]);

  /** Sustituye una escena en la lista (tras marcar/desmarcar). */
  const replaceScene = useCallback((scene: Scene) => {
    setState((prev) => ({
      ...prev,
      items: prev.items.map((item) => (item.id === scene.id ? scene : item)),
    }));
  }, []);

  const reload = useCallback(() => setNonce((n) => n + 1), []);

  return { scenes: state.items, total: state.total, loading: state.loading, error: state.error, replaceScene, reload };
}
