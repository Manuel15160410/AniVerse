import { useState } from "react";
import { DEFAULT_API_BASE, getApiBase, normalizeBase, setApiBase } from "../api/client";
import { MobileAccess } from "./MobileAccess";
import { Modal } from "./Modal";

interface SettingsModalProps {
  onClose: () => void;
}

export function SettingsModal({ onClose }: SettingsModalProps) {
  const [value, setValue] = useState<string>(() => getApiBase());
  const [error, setError] = useState<string | null>(null);

  const handleSave = () => {
    const trimmed = value.trim();
    if (!trimmed) {
      setError("La URL no puede estar vacía.");
      return;
    }
    if (/\s/.test(trimmed)) {
      setError("La URL no puede contener espacios.");
      return;
    }
    try {
      // eslint-disable-next-line no-new
      new URL(normalizeBase(trimmed));
    } catch {
      setError("Introduce una URL válida, por ejemplo http://127.0.0.1:8791");
      return;
    }
    setApiBase(trimmed);
    onClose();
  };

  return (
    <Modal title="Ajustes" onClose={onClose} width={540}>
      <div className="form-field">
        <label htmlFor="api-base">URL del backend</label>
        <input
          id="api-base"
          type="text"
          value={value}
          onChange={(event) => {
            setValue(event.target.value);
            setError(null);
          }}
          placeholder={DEFAULT_API_BASE}
          spellCheck={false}
        />
        <p className="form-hint">
          Base URL de la API local (por defecto <code>{DEFAULT_API_BASE}</code>). Se guarda en
          este equipo con la clave <code>aniverse.apiBase</code>.
        </p>
        {error && (
          <p className="form-error" role="alert">
            {error}
          </p>
        )}
      </div>
      <MobileAccess />
      <div className="form-field">
        <p className="form-hint">
          Plataforma:{" "}
          {window.aniverse?.platform
            ? window.aniverse.platform
            : "navegador (sin puente de escritorio)"}
        </p>
      </div>
      <div className="modal-actions">
        <button
          type="button"
          className="btn btn--ghost"
          onClick={() => {
            setValue(DEFAULT_API_BASE);
            setError(null);
          }}
        >
          Usar valor por defecto
        </button>
        <div className="modal-actions__spacer" />
        <button type="button" className="btn btn--ghost" onClick={onClose}>
          Cancelar
        </button>
        <button type="button" className="btn btn--primary" onClick={handleSave}>
          Guardar
        </button>
      </div>
    </Modal>
  );
}
