import { useEffect, useState } from "react";
import { api, toApiError, type ApiError } from "../api/client";
import type { TranscriptData } from "../api/types";
import { useApiBase } from "./useApiBase";

interface TranscriptState {
  data: TranscriptData | null;
  loading: boolean;
  error: ApiError | null;
}

/** Transcripción completa del episodio (de la sesión más reciente). */
export function useTranscript(episodeId: string | null, enabled = true) {
  const { apiBase } = useApiBase();
  const [state, setState] = useState<TranscriptState>({
    data: null,
    loading: true,
    error: null,
  });
  const [nonce, setNonce] = useState(0);

  useEffect(() => {
    if (!episodeId || !enabled) {
      setState({ data: null, loading: false, error: null });
      return;
    }
    const controller = new AbortController();
    setState((prev) => ({ ...prev, loading: true, error: null }));
    api
      .getTranscript(episodeId, controller.signal)
      .then((data) => {
        if (controller.signal.aborted) return;
        setState({ data, loading: false, error: null });
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        setState({ data: null, loading: false, error: toApiError(err) });
      });
    return () => controller.abort();
  }, [apiBase, episodeId, enabled, nonce]);

  const reload = () => setNonce((n) => n + 1);

  return { transcript: state.data, loading: state.loading, error: state.error, reload };
}
