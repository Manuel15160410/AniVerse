import { useCallback, useEffect, useState } from "react";
import { api, toApiError, type ApiError } from "../api/client";
import type { Task } from "../api/types";
import { useApiBase } from "./useApiBase";

const POLL_INTERVAL_MS = 2000;
const SSE_RETRY_MS = 20000;

interface TasksState {
  tasks: Task[];
  total: number;
  loading: boolean;
  refreshing: boolean;
  error: ApiError | null;
  /** true cuando la conexión en vivo por SSE está activa. */
  live: boolean;
}

/**
 * Lista de tareas en vivo: SSE (GET /api/tasks/stream) con "hello" al conectar y
 * evento "task" en cada cambio. Si el EventSource falla, cae a sondeo cada 2 s y
 * reintenta SSE cada 20 s.
 */
export function useTasks(limit = 50) {
  const { apiBase } = useApiBase();
  const [state, setState] = useState<TasksState>({
    tasks: [],
    total: 0,
    loading: true,
    refreshing: false,
    error: null,
    live: false,
  });

  const upsert = useCallback(
    (task: Task) => {
      setState((prev) => {
        const index = prev.tasks.findIndex((t) => t.id === task.id);
        const tasks =
          index === -1
            ? [task, ...prev.tasks].slice(0, limit)
            : prev.tasks.map((t) => (t.id === task.id ? task : t));
        return {
          ...prev,
          tasks,
          total: index === -1 ? Math.max(prev.total, tasks.length) : prev.total,
        };
      });
    },
    [limit],
  );

  const fetchList = useCallback(async () => {
    try {
      const page = await api.listTasks(null, limit, 0);
      setState((prev) => ({ ...prev, tasks: page.items, total: page.total, error: null }));
    } catch (err) {
      setState((prev) => ({ ...prev, error: toApiError(err) }));
    }
  }, [limit]);

  const refresh = useCallback(async () => {
    setState((prev) => ({ ...prev, refreshing: true }));
    await fetchList();
    setState((prev) => ({ ...prev, refreshing: false }));
  }, [fetchList]);

  useEffect(() => {
    let cancelled = false;
    let source: EventSource | null = null;
    let pollTimer: number | null = null;
    let retryTimer: number | null = null;

    const clearTimers = () => {
      if (pollTimer !== null) {
        window.clearInterval(pollTimer);
        pollTimer = null;
      }
      if (retryTimer !== null) {
        window.clearInterval(retryTimer);
        retryTimer = null;
      }
    };

    const startPolling = () => {
      if (cancelled || pollTimer !== null) return;
      setState((prev) => ({ ...prev, live: false }));
      pollTimer = window.setInterval(() => {
        void fetchList();
      }, POLL_INTERVAL_MS);
      retryTimer = window.setInterval(() => {
        clearTimers();
        connect();
      }, SSE_RETRY_MS);
    };

    const connect = () => {
      if (cancelled) return;
      try {
        source = new EventSource(`${apiBase}/api/tasks/stream`);
      } catch {
        source = null;
        startPolling();
        return;
      }

      source.addEventListener("hello", () => {
        if (cancelled) return;
        clearTimers();
        setState((prev) => ({ ...prev, live: true }));
        void fetchList();
      });

      source.addEventListener("task", (event: MessageEvent) => {
        if (cancelled) return;
        try {
          const task = JSON.parse(String(event.data)) as Task;
          if (task && typeof task.id === "string") upsert(task);
        } catch {
          // Evento malformado: se ignora.
        }
      });

      source.onerror = () => {
        if (cancelled) return;
        source?.close();
        source = null;
        startPolling();
      };
    };

    setState((prev) => ({ ...prev, loading: true }));
    void fetchList().finally(() => {
      if (!cancelled) setState((prev) => ({ ...prev, loading: false }));
    });
    connect();

    return () => {
      cancelled = true;
      clearTimers();
      source?.close();
      source = null;
    };
  }, [apiBase, fetchList, upsert]);

  return { ...state, refresh };
}
