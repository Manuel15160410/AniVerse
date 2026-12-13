import { useState } from "react";
import { api, toApiError } from "../api/client";
import type { Task } from "../api/types";
import { Badge } from "../components/Badge";
import { EmptyState } from "../components/EmptyState";
import { ErrorBanner } from "../components/ErrorBanner";
import { ProgressBar } from "../components/ProgressBar";
import { Spinner } from "../components/Spinner";
import { useTasks } from "../hooks/useTasks";
import { TASK_STATUS_LABEL, formatDateTime, humanizeTaskType } from "../lib/format";
import { TASK_STATUS_VARIANT } from "../lib/status";

export function Tasks() {
  const { tasks, loading, refreshing, error, live, refresh } = useTasks(50);
  const [cancelingId, setCancelingId] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const handleCancel = async (task: Task) => {
    setCancelingId(task.id);
    setActionError(null);
    try {
      await api.cancelTask(task.id);
      await refresh();
    } catch (err) {
      setActionError(toApiError(err).message);
    } finally {
      setCancelingId(null);
    }
  };

  return (
    <section className="view">
      <header className="view__header">
        <div>
          <h1>Tareas</h1>
          <p className="view__subtitle">
            {live
              ? "Conexión en vivo por SSE: los cambios llegan en tiempo real."
              : "Sondeo cada 2 segundos (SSE no disponible en este momento)."}
          </p>
        </div>
        <div className="view__header-actions">
          <span className={`live-pill ${live ? "live-pill--on" : "live-pill--off"}`}>
            {live ? "● En vivo" : "○ Sondeo"}
          </span>
          <button
            type="button"
            className="btn btn--ghost"
            onClick={() => void refresh()}
            disabled={refreshing}
          >
            {refreshing ? "Actualizando…" : "Actualizar"}
          </button>
        </div>
      </header>

      {error && <ErrorBanner error={error} onRetry={() => void refresh()} />}
      {actionError && <ErrorBanner error={actionError} />}

      {loading ? (
        <div className="panel__loading">
          <Spinner size={28} />
        </div>
      ) : tasks.length === 0 ? (
        <EmptyState
          icon="🧾"
          title="No hay tareas"
          description="Cuando importes o proceses episodios, el progreso aparecerá aquí en tiempo real."
        />
      ) : (
        <ul className="task-list">
          {tasks.map((task) => (
            <li key={task.id} className={`card task-item task-item--${task.status}`}>
              <div className="task-item__main">
                <div className="task-item__top">
                  <span className="task-item__type">{humanizeTaskType(task.type)}</span>
                  <Badge variant={TASK_STATUS_VARIANT[task.status]}>
                    {TASK_STATUS_LABEL[task.status]}
                  </Badge>
                </div>
                {task.status !== "failed" && task.status !== "canceled" && (
                  <ProgressBar
                    value={task.status === "completed" ? 100 : task.progress}
                  />
                )}
                {task.message && <p className="task-item__message">{task.message}</p>}
                {task.error && (
                  <p className="task-item__error" role="alert">
                    Error: {task.error}
                  </p>
                )}
                <p className="task-item__meta">
                  <span>Creada: {formatDateTime(task.created_at)}</span>
                  {task.started_at && <span>Inicio: {formatDateTime(task.started_at)}</span>}
                  {task.finished_at && <span>Fin: {formatDateTime(task.finished_at)}</span>}
                  {task.episode_id && (
                    <span title={task.episode_id}>
                      Episodio: {task.episode_id.slice(0, 8)}
                    </span>
                  )}
                </p>
              </div>
              <div className="task-item__actions">
                {(task.status === "queued" || task.status === "running") && (
                  <button
                    type="button"
                    className="btn btn--danger-ghost btn--sm"
                    onClick={() => void handleCancel(task)}
                    disabled={cancelingId === task.id}
                  >
                    {cancelingId === task.id ? "Cancelando…" : "Cancelar"}
                  </button>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
