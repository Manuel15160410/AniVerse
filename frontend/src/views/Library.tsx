import { useEffect, useMemo, useState } from "react";
import { api, thumbnailUrl, toApiError } from "../api/client";
import type { Episode, EpisodeStatus } from "../api/types";
import { Badge } from "../components/Badge";
import { ConfirmDialog } from "../components/ConfirmDialog";
import { EmptyState } from "../components/EmptyState";
import { ErrorBanner } from "../components/ErrorBanner";
import { ImportDialog } from "../components/ImportDialog";
import { Modal } from "../components/Modal";
import { useEpisodes } from "../hooks/useEpisodes";
import { useProjects } from "../hooks/useProjects";
import {
  EPISODE_STATUS_LABEL,
  formatBytes,
  formatDateTime,
  formatDuration,
  formatFps,
  formatResolution,
} from "../lib/format";
import { EPISODE_STATUS_VARIANT } from "../lib/status";

const PAGE_SIZE = 60;

const STATUS_FILTERS: ReadonlyArray<{ value: EpisodeStatus | ""; label: string }> = [
  { value: "", label: "Todos los estados" },
  { value: "pending", label: EPISODE_STATUS_LABEL.pending },
  { value: "probing", label: EPISODE_STATUS_LABEL.probing },
  { value: "ready", label: EPISODE_STATUS_LABEL.ready },
  { value: "error", label: EPISODE_STATUS_LABEL.error },
];

interface EditDialogState {
  episode: Episode;
  title: string;
  projectId: string;
}

interface EpisodeCardProps {
  episode: Episode;
  projectName: string | null;
  onEdit: (episode: Episode) => void;
  onDelete: (episode: Episode) => void;
}

function EpisodeCard({ episode, projectName, onEdit, onDelete }: EpisodeCardProps) {
  const [thumbFailed, setThumbFailed] = useState(false);
  const showThumb = episode.has_thumbnail && !thumbFailed;

  return (
    <article className="card episode-card">
      <div className="episode-card__thumb">
        {showThumb ? (
          <img
            src={thumbnailUrl(episode.id)}
            alt={`Miniatura de ${episode.title}`}
            loading="lazy"
            onError={() => setThumbFailed(true)}
          />
        ) : (
          <div className="thumb-placeholder" aria-hidden="true">
            <svg
              viewBox="0 0 24 24"
              width="42"
              height="42"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.6"
            >
              <rect x="2.5" y="4.5" width="19" height="15" rx="2.5" />
              <path d="M10 9.5v5l4.5-2.5z" fill="currentColor" stroke="none" />
            </svg>
          </div>
        )}
        <Badge variant={EPISODE_STATUS_VARIANT[episode.status]}>
          {EPISODE_STATUS_LABEL[episode.status]}
        </Badge>
      </div>
      <div className="episode-card__body">
        <h3 className="episode-card__title" title={episode.title}>
          {episode.title}
        </h3>
        <dl className="episode-card__meta">
          <div>
            <dt>Duración</dt>
            <dd>{formatDuration(episode.duration_seconds)}</dd>
          </div>
          <div>
            <dt>Resolución</dt>
            <dd>{formatResolution(episode.width, episode.height)}</dd>
          </div>
          <div>
            <dt>FPS</dt>
            <dd>{formatFps(episode.fps)}</dd>
          </div>
          <div>
            <dt>Códecs</dt>
            <dd>
              {[episode.video_codec, episode.audio_codec].filter(Boolean).join(" / ") || "—"}
            </dd>
          </div>
          <div>
            <dt>Tamaño</dt>
            <dd>{formatBytes(episode.size_bytes)}</dd>
          </div>
          <div>
            <dt>Proyecto</dt>
            <dd>{projectName ?? "Sin proyecto"}</dd>
          </div>
        </dl>
        <p className="episode-card__file" title={episode.original_path}>
          {episode.file_name}
        </p>
        <p className="episode-card__date">Importado el {formatDateTime(episode.created_at)}</p>
        <div className="episode-card__actions">
          <button
            type="button"
            className="btn btn--ghost btn--sm"
            onClick={() => onEdit(episode)}
          >
            Renombrar
          </button>
          <button
            type="button"
            className="btn btn--danger-ghost btn--sm"
            onClick={() => onDelete(episode)}
          >
            Eliminar
          </button>
        </div>
      </div>
    </article>
  );
}

export function Library() {
  const projects = useProjects();
  const [projectFilter, setProjectFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState<EpisodeStatus | "">("");
  const [search, setSearch] = useState("");
  const [q, setQ] = useState("");
  const [limit, setLimit] = useState(PAGE_SIZE);

  // Búsqueda con debounce de 300 ms.
  useEffect(() => {
    const timer = window.setTimeout(() => setQ(search.trim()), 300);
    return () => window.clearTimeout(timer);
  }, [search]);

  const episodes = useEpisodes({
    projectId: projectFilter || null,
    status: statusFilter || null,
    q,
    limit,
    offset: 0,
  });

  const [importOpen, setImportOpen] = useState(false);
  const [editing, setEditing] = useState<EditDialogState | null>(null);
  const [editBusy, setEditBusy] = useState(false);
  const [editError, setEditError] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<Episode | null>(null);
  const [deleteBusy, setDeleteBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  const projectNameById = useMemo(() => {
    const map = new Map<string, string>();
    for (const project of projects.projects) map.set(project.id, project.name);
    return map;
  }, [projects.projects]);

  const hasFilters = Boolean(projectFilter || statusFilter || q);

  const clearFilters = () => {
    setProjectFilter("");
    setStatusFilter("");
    setSearch("");
  };

  const openEdit = (episode: Episode) => {
    setEditError(null);
    setEditing({ episode, title: episode.title, projectId: episode.project_id ?? "" });
  };

  const openDelete = (episode: Episode) => {
    setActionError(null);
    setDeleting(episode);
  };

  const handleSaveEdit = async () => {
    if (!editing) return;
    const newTitle = editing.title.trim();
    if (!newTitle) {
      setEditError("El título no puede estar vacío.");
      return;
    }
    setEditBusy(true);
    setEditError(null);
    const original = editing.episode;
    const body: { title?: string; project_id?: string | null; remove_project?: boolean } = {};
    if (newTitle !== original.title) body.title = newTitle;
    if (editing.projectId === "") {
      if (original.project_id) body.remove_project = true;
    } else if (editing.projectId !== original.project_id) {
      body.project_id = editing.projectId;
    }
    try {
      if (Object.keys(body).length > 0) {
        await api.updateEpisode(original.id, body);
      }
      setEditing(null);
      episodes.reload();
    } catch (err) {
      setEditError(toApiError(err).message);
    } finally {
      setEditBusy(false);
    }
  };

  const handleConfirmDelete = async () => {
    if (!deleting) return;
    setDeleteBusy(true);
    try {
      await api.deleteEpisode(deleting.id);
      setDeleting(null);
      episodes.reload();
    } catch (err) {
      setActionError(toApiError(err).message);
      setDeleting(null);
    } finally {
      setDeleteBusy(false);
    }
  };

  return (
    <section className="view">
      <header className="view__header">
        <div>
          <h1>Biblioteca</h1>
          <p className="view__subtitle">
            {episodes.total} episodio(s) coinciden con los filtros actuales.
          </p>
        </div>
        <button
          type="button"
          className="btn btn--primary"
          onClick={() => setImportOpen(true)}
        >
          + Importar episodio
        </button>
      </header>

      <div className="card filters">
        <div className="form-field form-field--compact">
          <label htmlFor="filter-project">Proyecto</label>
          <select
            id="filter-project"
            value={projectFilter}
            onChange={(event) => setProjectFilter(event.target.value)}
          >
            <option value="">Todos los proyectos</option>
            {projects.projects.map((project) => (
              <option key={project.id} value={project.id}>
                {project.name}
              </option>
            ))}
          </select>
        </div>
        <div className="form-field form-field--compact">
          <label htmlFor="filter-status">Estado</label>
          <select
            id="filter-status"
            value={statusFilter}
            onChange={(event) => setStatusFilter(event.target.value as EpisodeStatus | "")}
          >
            {STATUS_FILTERS.map((item) => (
              <option key={item.value} value={item.value}>
                {item.label}
              </option>
            ))}
          </select>
        </div>
        <div className="form-field form-field--compact form-field--grow">
          <label htmlFor="filter-search">Buscar</label>
          <input
            id="filter-search"
            type="search"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            placeholder="Buscar por título o nombre de archivo…"
          />
        </div>
        {hasFilters && (
          <button type="button" className="btn btn--ghost" onClick={clearFilters}>
            Limpiar filtros
          </button>
        )}
      </div>

      {episodes.error && <ErrorBanner error={episodes.error} onRetry={episodes.reload} />}
      {actionError && <ErrorBanner error={actionError} />}

      {episodes.loading ? (
        <div className="library-grid">
          {Array.from({ length: 8 }, (_, index) => (
            <div key={index} className="card episode-card episode-card--skeleton">
              <div className="skeleton skeleton--thumb" />
              <div className="episode-card__body">
                <div className="skeleton skeleton--text" />
                <div className="skeleton skeleton--text skeleton--short" />
              </div>
            </div>
          ))}
        </div>
      ) : episodes.error ? null : episodes.episodes.length === 0 ? (
        <EmptyState
          icon="🎬"
          title={hasFilters ? "Sin resultados" : "Aún no hay episodios"}
          description={
            hasFilters
              ? "Ningún episodio coincide con los filtros aplicados."
              : "Importa tu primer vídeo para empezar a generar shorts."
          }
          action={
            hasFilters ? (
              <button type="button" className="btn btn--ghost" onClick={clearFilters}>
                Limpiar filtros
              </button>
            ) : (
              <button
                type="button"
                className="btn btn--primary"
                onClick={() => setImportOpen(true)}
              >
                + Importar episodio
              </button>
            )
          }
        />
      ) : (
        <>
          <div className="library-grid">
            {episodes.episodes.map((episode) => (
              <EpisodeCard
                key={episode.id}
                episode={episode}
                projectName={
                  episode.project_id ? projectNameById.get(episode.project_id) ?? null : null
                }
                onEdit={openEdit}
                onDelete={openDelete}
              />
            ))}
          </div>
          {episodes.episodes.length < episodes.total && (
            <div className="load-more">
              <button
                type="button"
                className="btn btn--ghost"
                onClick={() => setLimit((n) => n + PAGE_SIZE)}
              >
                Mostrar más ({episodes.total - episodes.episodes.length} restantes)
              </button>
            </div>
          )}
        </>
      )}

      <ImportDialog
        open={importOpen}
        projects={projects.projects}
        onClose={() => setImportOpen(false)}
        onImported={() => {
          setImportOpen(false);
          episodes.reload();
        }}
      />

      {editing && (
        <Modal title="Editar episodio" onClose={() => setEditing(null)} width={520}>
          <div className="form-field">
            <label htmlFor="edit-title">Título</label>
            <input
              id="edit-title"
              type="text"
              value={editing.title}
              onChange={(event) => setEditing({ ...editing, title: event.target.value })}
              disabled={editBusy}
            />
          </div>
          <div className="form-field">
            <label htmlFor="edit-project">Proyecto</label>
            <select
              id="edit-project"
              value={editing.projectId}
              onChange={(event) => setEditing({ ...editing, projectId: event.target.value })}
              disabled={editBusy}
            >
              <option value="">Sin proyecto</option>
              {projects.projects.map((project) => (
                <option key={project.id} value={project.id}>
                  {project.name}
                </option>
              ))}
            </select>
          </div>
          {editError && (
            <p className="form-error" role="alert">
              {editError}
            </p>
          )}
          <div className="modal-actions">
            <button
              type="button"
              className="btn btn--ghost"
              onClick={() => setEditing(null)}
              disabled={editBusy}
            >
              Cancelar
            </button>
            <button
              type="button"
              className="btn btn--primary"
              onClick={() => void handleSaveEdit()}
              disabled={editBusy}
            >
              {editBusy ? "Guardando…" : "Guardar cambios"}
            </button>
          </div>
        </Modal>
      )}

      <ConfirmDialog
        open={deleting !== null}
        title="Eliminar episodio"
        message={
          deleting ? (
            <>
              ¿Quieres eliminar <strong>{deleting.title}</strong> de la biblioteca? El archivo
              original no se borra.
            </>
          ) : (
            ""
          )
        }
        confirmLabel="Eliminar"
        danger
        busy={deleteBusy}
        onConfirm={() => void handleConfirmDelete()}
        onCancel={() => setDeleting(null)}
      />
    </section>
  );
}
