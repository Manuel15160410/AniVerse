import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, toApiError, type ApiError } from "../api/client";
import type { ModelInfo, Task } from "../api/types";
import { useApiBase } from "./useApiBase";
import { useTasks } from "./useTasks";

const DOWNLOAD_JOB_TYPE = "download_model";

function isTaskActive(task: Task | undefined | null): boolean {
  return !!task && (task.status === "queued" || task.status === "running");
}

function isTaskTerminal(task: Task | undefined | null): boolean {
  return (
    !!task &&
    (task.status === "completed" || task.status === "failed" || task.status === "canceled")
  );
}

/** Extrae el nombre de modelo del payload de una tarea de descarga. */
function taskModelName(task: Task): string | null {
  const name = (task.payload as Record<string, unknown> | null)?.name;
  return typeof name === "string" && name ? name : null;
}

interface ModelsState {
  models: ModelInfo[];
  loading: boolean;
  error: ApiError | null;
}

/**
 * Catálogo de modelos + descargas en curso.
 * El progreso de cada descarga llega por el SSE de tareas existente
 * (useTasks), con sondeo de respaldo si el EventSource cae.
 */
export function useModels() {
  const { apiBase } = useApiBase();
  const tasks = useTasks(50);
  const [state, setState] = useState<ModelsState>({
    models: [],
    loading: true,
    error: null,
  });
  const [nonce, setNonce] = useState(0);
  const [starting, setStarting] = useState<string | null>(null);
  const [actionError, setActionError] = useState<ApiError | null>(null);
  /** Ids de tareas de descarga que estaban activas en la observación anterior. */
  const previousActiveIds = useRef<Set<string>>(new Set());

  useEffect(() => {
    const controller = new AbortController();
    setState((prev) => ({ ...prev, loading: true, error: null }));
    api
      .listModels(controller.signal)
      .then((models) => {
        if (controller.signal.aborted) return;
        setState({ models, loading: false, error: null });
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        setState((prev) => ({ ...prev, loading: false, error: toApiError(err) }));
      });
    return () => controller.abort();
  }, [apiBase, nonce]);

  const downloadTasksByName = useMemo(() => {
    const map = new Map<string, Task>();
    for (const task of tasks.tasks) {
      if (task.type !== DOWNLOAD_JOB_TYPE) continue;
      const name = taskModelName(task);
      if (!name) continue;
      const existing = map.get(name);
      if (
        !existing ||
        (isTaskActive(task) && !isTaskActive(existing)) ||
        (!isTaskActive(existing) &&
          !isTaskActive(task) &&
          task.created_at > existing.created_at)
      ) {
        map.set(name, task);
      }
    }
    return map;
  }, [tasks.tasks]);

  // Al terminar una descarga observada, refresca el catálogo (tamaños/estado).
  useEffect(() => {
    const activeIds = new Set<string>();
    for (const task of downloadTasksByName.values()) {
      if (isTaskActive(task)) activeIds.add(task.id);
    }
    let changed = false;
    for (const id of previousActiveIds.current) {
      if (activeIds.has(id)) continue;
      const task = tasks.tasks.find((item) => item.id === id);
      if (isTaskTerminal(task)) changed = true;
    }
    previousActiveIds.current = activeIds;
    if (changed) setNonce((n) => n + 1);
  }, [downloadTasksByName, tasks.tasks]);

  const startDownload = useCallback(async (model: ModelInfo): Promise<boolean> => {
    setActionError(null);
    setStarting(model.name);
    try {
      await api.downloadModel(model.name);
      return true;
    } catch (err) {
      setActionError(toApiError(err));
      return false;
    } finally {
      setStarting(null);
    }
  }, []);

  const reload = useCallback(() => setNonce((n) => n + 1), []);

  return {
    models: state.models,
    loading: state.loading,
    error: state.error,
    actionError,
    starting,
    downloadTasksByName,
    tasksLive: tasks.live,
    reload,
    startDownload,
  };
}
