import { useState } from "react";
import { Badge } from "../components/Badge";
import { EmptyState } from "../components/EmptyState";
import { ErrorBanner } from "../components/ErrorBanner";
import { ImportDialog } from "../components/ImportDialog";
import { ProgressBar } from "../components/ProgressBar";
import { Spinner } from "../components/Spinner";
import { useProjects } from "../hooks/useProjects";
import { useSystemStatus } from "../hooks/useSystemStatus";
import { useTasks } from "../hooks/useTasks";
import {
  TASK_STATUS_LABEL,
  formatDateTime,
  humanizeTaskType,
} from "../lib/format";
import { TASK_STATUS_VARIANT } from "../lib/status";

export function Dashboard() {
  const system = useSystemStatus();
  const projects = useProjects();
  const tasks = useTasks(8);
  const [importOpen, setImportOpen] = useState(false);

  const status = system.status;
  const loading = system.loading;

  return (
    <section className="view">
      <header className="view__header">
        <div>
          <h1>Dashboard</h1>
          <p className="view__subtitle">Resumen del estado de AniVerse Shorts Generator.</p>
        </div>
        <button
          type="button"
          className="btn btn--primary btn--lg"
          onClick={() => setImportOpen(true)}
        >
          + Importar episodio
        </button>
      </header>

      {system.error && <ErrorBanner error={system.error} onRetry={system.reload} />}

      <div className="stat-grid">
        <article className="card stat-card">
          <h2 className="stat-card__title">Backend</h2>
          {loading || !status ? (
            <div className="skeleton skeleton--text" />
          ) : (
            <>
              <p className="stat-card__value">{status.app.name}</p>
              <p className="stat-card__meta">Versión {status.app.version}</p>
              <p className="stat-card__hint" title={status.app.data_dir}>
                {status.app.data_dir}
              </p>
            </>
          )}
        </article>

        <article className="card stat-card">
          <h2 className="stat-card__title">FFmpeg</h2>
          {loading || !status ? (
            <div className="skeleton skeleton--text" />
          ) : status.ffmpeg.found ? (
            <>
              <p className="stat-card__value stat-card__value--ok">Detectado</p>
              <p className="stat-card__meta">{status.ffmpeg.version ?? "Versión desconocida"}</p>
              <p className="stat-card__hint">
                ffprobe: {status.ffmpeg.ffprobe_version ?? "no disponible"}
              </p>
            </>
          ) : (
            <>
              <p className="stat-card__value stat-card__value--error">No detectado</p>
              <p className="stat-card__hint">FFmpeg no detectado — instálalo y reinicia</p>
            </>
          )}
        </article>

        <article className="card stat-card">
          <h2 className="stat-card__title">Episodios</h2>
          {loading || !status ? (
            <div className="skeleton skeleton--text" />
          ) : (
            <>
              <p className="stat-card__value">
                {status.storage.episode_ready_count}
                <span className="stat-card__suffix">
                  / {status.storage.episode_count} listos
                </span>
              </p>
              <p className="stat-card__hint">Analizados y disponibles para generar shorts</p>
            </>
          )}
        </article>

        <article className="card stat-card">
          <h2 className="stat-card__title">Proyectos</h2>
          {projects.loading ? (
            <div className="skeleton skeleton--text" />
          ) : (
            <>
              <p className="stat-card__value">
                {status?.storage.project_count ?? projects.total}
              </p>
              <p className="stat-card__hint">Grupos para organizar tu biblioteca</p>
            </>
          )}
        </article>
      </div>

      <section className="card panel">
        <header className="panel__header">
          <h2>Tareas recientes</h2>
          <span className="panel__hint">
            {tasks.live ? "En vivo (SSE)" : tasks.loading ? "Cargando…" : "Sondeo cada 2 s"}
          </span>
        </header>
        {tasks.error ? (
          <ErrorBanner error={tasks.error} onRetry={tasks.refresh} />
        ) : tasks.loading ? (
          <div className="panel__loading">
            <Spinner />
          </div>
        ) : tasks.tasks.length === 0 ? (
          <EmptyState
            icon="🧾"
            title="Sin tareas todavía"
            description="Las tareas de importación y procesado de episodios aparecerán aquí."
          />
        ) : (
          <ul className="task-mini-list">
            {tasks.tasks.map((task) => (
              <li key={task.id} className="task-mini">
                <div className="task-mini__top">
                  <span className="task-mini__type">{humanizeTaskType(task.type)}</span>
                  <Badge variant={TASK_STATUS_VARIANT[task.status]}>
                    {TASK_STATUS_LABEL[task.status]}
                  </Badge>
                </div>
                {(task.status === "running" || task.status === "queued") && (
                  <ProgressBar value={task.progress} />
                )}
                {task.message && <p className="task-mini__message">{task.message}</p>}
                <p className="task-mini__time">{formatDateTime(task.created_at)}</p>
              </li>
            ))}
          </ul>
        )}
      </section>

      <ImportDialog
        open={importOpen}
        projects={projects.projects}
        onClose={() => setImportOpen(false)}
        onImported={() => {
          setImportOpen(false);
          projects.reload();
        }}
      />
    </section>
  );
}
