import { useState } from "react";
import { api, toApiError } from "../api/client";
import type { Project } from "../api/types";
import { ConfirmDialog } from "../components/ConfirmDialog";
import { EmptyState } from "../components/EmptyState";
import { ErrorBanner } from "../components/ErrorBanner";
import { Modal } from "../components/Modal";
import { Spinner } from "../components/Spinner";
import { useProjects } from "../hooks/useProjects";
import { formatDate } from "../lib/format";

interface ProjectFormState {
  /** null → crear; string → editar. */
  id: string | null;
  name: string;
  description: string;
}

export function Projects() {
  const { projects, total, loading, error, reload } = useProjects();
  const [form, setForm] = useState<ProjectFormState | null>(null);
  const [busy, setBusy] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<Project | null>(null);
  const [deleteBusy, setDeleteBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  const openCreate = () => {
    setFormError(null);
    setForm({ id: null, name: "", description: "" });
  };

  const openEdit = (project: Project) => {
    setFormError(null);
    setForm({
      id: project.id,
      name: project.name,
      description: project.description ?? "",
    });
  };

  const handleSave = async () => {
    if (!form) return;
    const name = form.name.trim();
    if (!name) {
      setFormError("El nombre del proyecto es obligatorio.");
      return;
    }
    setBusy(true);
    setFormError(null);
    const body = { name, description: form.description.trim() || null };
    try {
      if (form.id === null) {
        await api.createProject(body);
      } else {
        await api.updateProject(form.id, body);
      }
      setForm(null);
      reload();
    } catch (err) {
      setFormError(toApiError(err).message);
    } finally {
      setBusy(false);
    }
  };

  const handleDelete = async () => {
    if (!deleting) return;
    setDeleteBusy(true);
    try {
      await api.deleteProject(deleting.id);
      setDeleting(null);
      reload();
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
          <h1>Proyectos</h1>
          <p className="view__subtitle">{total} proyecto(s) en la biblioteca.</p>
        </div>
        <button type="button" className="btn btn--primary" onClick={openCreate}>
          + Nuevo proyecto
        </button>
      </header>

      {error && <ErrorBanner error={error} onRetry={reload} />}
      {actionError && <ErrorBanner error={actionError} />}

      {loading ? (
        <div className="panel__loading">
          <Spinner size={28} />
        </div>
      ) : projects.length === 0 ? (
        <EmptyState
          icon="📁"
          title="Sin proyectos todavía"
          description="Crea un proyecto para agrupar tus episodios por temporada, serie o cliente."
          action={
            <button type="button" className="btn btn--primary" onClick={openCreate}>
              + Nuevo proyecto
            </button>
          }
        />
      ) : (
        <ul className="project-list">
          {projects.map((project) => (
            <li key={project.id} className="card project-item">
              <div className="project-item__info">
                <h3>{project.name}</h3>
                {project.description && (
                  <p className="project-item__description">{project.description}</p>
                )}
                <p className="project-item__meta">
                  <span>{project.episode_count} episodio(s)</span>
                  <span>Creado el {formatDate(project.created_at)}</span>
                </p>
              </div>
              <div className="project-item__actions">
                <button
                  type="button"
                  className="btn btn--ghost btn--sm"
                  onClick={() => openEdit(project)}
                >
                  Editar
                </button>
                <button
                  type="button"
                  className="btn btn--danger-ghost btn--sm"
                  onClick={() => {
                    setActionError(null);
                    setDeleting(project);
                  }}
                >
                  Eliminar
                </button>
              </div>
            </li>
          ))}
        </ul>
      )}

      {form && (
        <Modal
          title={form.id === null ? "Nuevo proyecto" : "Editar proyecto"}
          onClose={() => setForm(null)}
          width={480}
        >
          <div className="form-field">
            <label htmlFor="project-name">Nombre</label>
            <input
              id="project-name"
              type="text"
              value={form.name}
              onChange={(event) => setForm({ ...form, name: event.target.value })}
              placeholder="Temporada 2026"
              disabled={busy}
            />
          </div>
          <div className="form-field">
            <label htmlFor="project-description">Descripción (opcional)</label>
            <textarea
              id="project-description"
              rows={3}
              value={form.description}
              onChange={(event) => setForm({ ...form, description: event.target.value })}
              disabled={busy}
            />
          </div>
          {formError && (
            <p className="form-error" role="alert">
              {formError}
            </p>
          )}
          <div className="modal-actions">
            <button
              type="button"
              className="btn btn--ghost"
              onClick={() => setForm(null)}
              disabled={busy}
            >
              Cancelar
            </button>
            <button
              type="button"
              className="btn btn--primary"
              onClick={() => void handleSave()}
              disabled={busy}
            >
              {busy ? "Guardando…" : "Guardar"}
            </button>
          </div>
        </Modal>
      )}

      <ConfirmDialog
        open={deleting !== null}
        title="Eliminar proyecto"
        message={
          deleting ? (
            <>
              ¿Quieres eliminar el proyecto <strong>{deleting.name}</strong>? Los episodios se
              conservarán en la biblioteca.
            </>
          ) : (
            ""
          )
        }
        confirmLabel="Eliminar proyecto"
        danger
        busy={deleteBusy}
        onConfirm={() => void handleDelete()}
        onCancel={() => setDeleting(null)}
      />
    </section>
  );
}
