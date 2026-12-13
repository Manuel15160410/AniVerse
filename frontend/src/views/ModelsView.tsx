import type { ModelInfo, Task } from "../api/types";
import { Badge } from "../components/Badge";
import { EmptyState } from "../components/EmptyState";
import { ErrorBanner } from "../components/ErrorBanner";
import { ProgressBar } from "../components/ProgressBar";
import { useModels } from "../hooks/useModels";
import { formatBytes, formatMemoryMb } from "../lib/format";

interface ModelCardProps {
  model: ModelInfo;
  downloadTask: Task | null;
  starting: boolean;
  onStart: (model: ModelInfo) => void;
}

function isTaskActive(task: Task | null | undefined): boolean {
  return !!task && (task.status === "queued" || task.status === "running");
}

function ModelCard({ model, downloadTask, starting, onStart }: ModelCardProps) {
  const downloading = isTaskActive(downloadTask);
  const failed = model.status === "error" || downloadTask?.status === "failed";

  const stateBadge = downloading ? (
    <Badge variant="blue">Descargando</Badge>
  ) : model.installed ? (
    <Badge variant="success">Instalado</Badge>
  ) : model.status === "error" ? (
    <Badge variant="error">Error</Badge>
  ) : (
    <Badge variant="muted">Faltante</Badge>
  );

  const sizeLabel = model.installed
    ? formatBytes(model.size_on_disk_bytes)
    : formatBytes(model.expected_size_bytes);

  return (
    <article className="card model-card">
      <div className="model-card__head">
        <h3 className="model-card__name" title={model.name}>
          {model.name}
        </h3>
        {stateBadge}
      </div>
      <p className="model-card__purpose">{model.purpose}</p>

      <dl className="model-card__meta">
        <div>
          <dt>Tamaño</dt>
          <dd>
            {sizeLabel}
            {!model.installed && model.size_on_disk_bytes > 0 && (
              <span className="model-card__meta-hint">
                {" "}
                (en disco: {formatBytes(model.size_on_disk_bytes)})
              </span>
            )}
          </dd>
        </div>
        <div>
          <dt>Memoria requerida</dt>
          <dd>{formatMemoryMb(model.memory_requirement_mb)}</dd>
        </div>
        <div>
          <dt>Runtime</dt>
          <dd>{model.runtime}</dd>
        </div>
        <div>
          <dt>Licencia</dt>
          <dd title={model.license_notes}>{model.license}</dd>
        </div>
        {model.version && (
          <div>
            <dt>Versión</dt>
            <dd>{model.version}</dd>
          </div>
        )}
        {model.sha256 && (
          <div>
            <dt>SHA-256</dt>
            <dd className="model-card__mono" title={model.sha256}>
              {model.sha256.slice(0, 16)}…
            </dd>
          </div>
        )}
      </dl>

      <p className="model-card__notes" title={model.license_notes}>
        {model.license_notes}
      </p>

      {model.error && <p className="model-card__error">{model.error}</p>}

      {downloading && downloadTask && (
        <div className="model-card__progress">
          <ProgressBar value={downloadTask.progress} />
          {downloadTask.message && <p className="model-card__progress-msg">{downloadTask.message}</p>}
        </div>
      )}

      {failed && downloadTask?.status === "failed" && downloadTask.error && (
        <p className="model-card__error">Última descarga fallida: {downloadTask.error}</p>
      )}

      <div className="model-card__footer">
        {model.source_url ? (
          <a
            className="model-card__source"
            href={model.source_url}
            target="_blank"
            rel="noreferrer"
            title={model.source_url}
          >
            Fuente ↗
          </a>
        ) : (
          <span />
        )}
        <button
          type="button"
          className="btn btn--primary btn--sm"
          disabled={model.installed || downloading || starting}
          onClick={() => onStart(model)}
        >
          {downloading ? "Descargando…" : starting ? "Iniciando…" : model.installed ? "Instalado" : "Descargar"}
        </button>
      </div>

      {model.local_path && (
        <p className="model-card__path" title={model.local_path}>
          {model.local_path}
        </p>
      )}
    </article>
  );
}

export function ModelsView() {
  const {
    models,
    loading,
    error,
    actionError,
    starting,
    downloadTasksByName,
    tasksLive,
    reload,
    startDownload,
  } = useModels();

  const handleStart = (model: ModelInfo) => {
    void startDownload(model);
  };

  return (
    <section className="view">
      <header className="view__header">
        <div>
          <h1>Modelos</h1>
          <p className="view__subtitle">
            Catálogo local del motor de análisis. Las descargas se verifican por tamaño y SHA-256 y
            funcionan 100% offline.
          </p>
        </div>
        <button type="button" className="btn btn--ghost" onClick={reload} disabled={loading}>
          Actualizar
        </button>
      </header>

      {error && <ErrorBanner error={error} onRetry={reload} />}
      {actionError && <ErrorBanner error={actionError} />}

      {loading ? (
        <div className="models-grid">
          {Array.from({ length: 4 }, (_, index) => (
            <div key={index} className="card model-card model-card--skeleton">
              <div className="skeleton skeleton--text" />
              <div className="skeleton skeleton--text skeleton--short" />
              <div className="skeleton skeleton--text" />
            </div>
          ))}
        </div>
      ) : models.length === 0 ? (
        <EmptyState
          icon="🧩"
          title="Sin modelos en el catálogo"
          description="El backend no devolvió ningún modelo. Comprueba que esté en ejecución y actualiza."
        />
      ) : (
        <>
          <p className="panel-hint models-live-hint">
            {tasksLive ? "Progreso de descargas en vivo (SSE)" : "Progreso por sondeo cada 2 s"}
          </p>
          <div className="models-grid">
            {models.map((model) => (
              <ModelCard
                key={model.name}
                model={model}
                downloadTask={downloadTasksByName.get(model.name) ?? null}
                starting={starting === model.name}
                onStart={handleStart}
              />
            ))}
          </div>
        </>
      )}
    </section>
  );
}
