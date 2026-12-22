import { useState } from "react";
import { api, hasDesktopBridge, pickVideoPath, toApiError } from "../api/client";
import type { Episode, Project } from "../api/types";
import { Modal } from "./Modal";

interface ImportDialogProps {
  open: boolean;
  projects: Project[];
  onClose: () => void;
  onImported: (episode: Episode) => void;
}

const DUPLICATE_MESSAGE = "Este archivo ya está en la biblioteca.";

export function ImportDialog({ open, projects, onClose, onImported }: ImportDialogProps) {
  const desktop = hasDesktopBridge();
  const [path, setPath] = useState("");
  const [title, setTitle] = useState("");
  const [projectId, setProjectId] = useState("");
  const [autoShorts, setAutoShorts] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!open) return null;

  const handlePick = async () => {
    setError(null);
    try {
      const picked = await pickVideoPath();
      if (picked) setPath(picked);
    } catch (err) {
      setError(toApiError(err).message);
    }
  };

  const handleSubmit = async () => {
    const trimmedPath = path.trim();
    if (!trimmedPath) {
      setError(
        desktop
          ? "Selecciona un archivo de vídeo."
          : "Pega la ruta absoluta del archivo de vídeo.",
      );
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      const result = await api.importEpisode({
        path: trimmedPath,
        project_id: projectId || null,
        title: title.trim() || null,
      });
      // La cola es secuencial: empezará cuando termine la importación.
      if (autoShorts) await api.autoShorts(result.episode.id);
      setPath("");
      setTitle("");
      setProjectId("");
      onImported(result.episode);
    } catch (err) {
      const apiError = toApiError(err);
      setError(
        apiError.code === "duplicate_episode" ? DUPLICATE_MESSAGE : apiError.message,
      );
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Modal title="Importar episodio" onClose={onClose} width={560}>
      <div className="form-field">
        <label htmlFor="import-path">Archivo de vídeo</label>
        {desktop ? (
          <div className="import-picker">
            <button
              type="button"
              className="btn btn--ghost"
              onClick={() => void handlePick()}
              disabled={submitting}
            >
              Elegir archivo…
            </button>
            <span className="import-picker__path" title={path}>
              {path || "Ningún archivo seleccionado"}
            </span>
          </div>
        ) : (
          <>
            <input
              id="import-path"
              type="text"
              value={path}
              onChange={(event) => {
                setPath(event.target.value);
                setError(null);
              }}
              placeholder="C:\vídeos\episodio.mkv"
              spellCheck={false}
              disabled={submitting}
            />
            <p className="form-hint">
              Usa la app de escritorio para el selector nativo de archivos.
            </p>
          </>
        )}
      </div>
      <div className="form-field">
        <label htmlFor="import-title">Título (opcional)</label>
        <input
          id="import-title"
          type="text"
          value={title}
          onChange={(event) => setTitle(event.target.value)}
          placeholder="Título del episodio"
          disabled={submitting}
        />
      </div>
      <div className="form-field">
        <label htmlFor="import-project">Proyecto (opcional)</label>
        <select
          id="import-project"
          value={projectId}
          onChange={(event) => setProjectId(event.target.value)}
          disabled={submitting}
        >
          <option value="">Sin proyecto</option>
          {projects.map((project) => (
            <option key={project.id} value={project.id}>
              {project.name}
            </option>
          ))}
        </select>
      </div>
      <label className="checkbox">
        <input
          type="checkbox"
          checked={autoShorts}
          onChange={(event) => setAutoShorts(event.target.checked)}
          disabled={submitting}
        />
        Al terminar, crear 3 Shorts automáticamente con los mejores momentos
      </label>
      {error && (
        <p className="form-error" role="alert">
          {error}
        </p>
      )}
      <div className="modal-actions">
        <button type="button" className="btn btn--ghost" onClick={onClose} disabled={submitting}>
          Cancelar
        </button>
        <button
          type="button"
          className="btn btn--primary"
          onClick={() => void handleSubmit()}
          disabled={submitting}
        >
          {submitting ? "Importando…" : "Importar"}
        </button>
      </div>
    </Modal>
  );
}
