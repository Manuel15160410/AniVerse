import { useState } from "react";
import { api, sceneFrameUrl, toApiError } from "../../api/client";
import type { Scene } from "../../api/types";
import { Badge } from "../Badge";
import { Modal } from "../Modal";
import {
  categoryLabel,
  detectorLabel,
  SIGNAL_ORDER,
  signalLabel,
} from "../../lib/categories";
import { ScoreBar } from "./ScoreBar";
import {
  formatClock,
  formatClockRange,
  formatNumberEs,
  formatProbability,
  formatSecondsShort,
} from "../../lib/format";

const RELATIVE_INTEREST_NOTE =
  "Interés relativo dentro del episodio; no es probabilidad de viralidad.";

interface SceneCardProps {
  scene: Scene;
  /** Se llama tras marcar/desmarcar o guardar nota con la escena actualizada. */
  onUpdated: (scene: Scene) => void;
}

function TagChips({ title, tags, variant }: { title: string; tags: string[]; variant: "blue" | "purple" | "muted" }) {
  if (tags.length === 0) return null;
  return (
    <div className="scene-chips">
      <span className="scene-chips__title">{title}</span>
      <div className="scene-chips__list">
        {tags.map((tag) => (
          <span key={tag} className={`chip chip--${variant}`} title={title}>
            {tag}
          </span>
        ))}
      </div>
    </div>
  );
}

/** Tarjeta de escena con miniatura, métricas, marcado y desglose explicable. */
export function SceneCard({ scene, onUpdated }: SceneCardProps) {
  const [expanded, setExpanded] = useState(false);
  const [frameFailed, setFrameFailed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [noteOpen, setNoteOpen] = useState(false);
  const [noteDraft, setNoteDraft] = useState(scene.user_note ?? "");
  const [noteBusy, setNoteBusy] = useState(false);
  const [noteError, setNoteError] = useState<string | null>(null);

  const frameUrl = sceneFrameUrl(scene);
  const hasDialogue = !((scene.voice_ratio ?? 0) < 0.05 && (scene.speech_chars ?? 0) === 0);

  const categories = Object.entries(scene.categories?.categories ?? {})
    .sort(([, a], [, b]) => (b.mean ?? 0) - (a.mean ?? 0))
    .slice(0, 3);
  const generalTags = (scene.tags?.general ?? []).slice(0, 6).map((hit) => hit.tag);
  const characterTags = (scene.tags?.character ?? []).slice(0, 4).map((hit) => hit.tag);
  const signals = scene.score_breakdown?.signals ?? {};
  const raw = scene.score_breakdown?.raw ?? null;
  const fragments = scene.transcript?.fragments ?? [];

  const applyMark = async (marked: boolean, note?: string | null) => {
    setBusy(true);
    setError(null);
    try {
      const body: { marked: boolean; note?: string | null } = { marked };
      if (note !== undefined) body.note = note;
      const updated = await api.markScene(scene.id, body);
      onUpdated(updated);
    } catch (err) {
      setError(toApiError(err).message);
    } finally {
      setBusy(false);
    }
  };

  const handleToggleMark = () => {
    if (scene.user_marked) {
      void applyMark(false);
    } else {
      // Al marcar sin nota abierta, se conserva la nota existente.
      void applyMark(true);
    }
  };

  const openNote = () => {
    setNoteDraft(scene.user_note ?? "");
    setNoteError(null);
    setNoteOpen(true);
  };

  const saveNote = async () => {
    setNoteBusy(true);
    setNoteError(null);
    try {
      const updated = await api.markScene(scene.id, {
        marked: true,
        note: noteDraft.trim() || null,
      });
      onUpdated(updated);
      setNoteOpen(false);
    } catch (err) {
      setNoteError(toApiError(err).message);
    } finally {
      setNoteBusy(false);
    }
  };

  return (
    <article className={`card scene-card ${scene.user_marked ? "scene-card--marked" : ""}`}>
      <div className="scene-card__thumb">
        {frameUrl && !frameFailed ? (
          <img
            src={frameUrl}
            alt={`Fotograma de la escena en ${formatClock(scene.start_seconds)}`}
            loading="lazy"
            onError={() => setFrameFailed(true)}
          />
        ) : (
          <div className="thumb-placeholder" aria-hidden="true">
            <svg viewBox="0 0 24 24" width="36" height="36" fill="none" stroke="currentColor" strokeWidth="1.6">
              <rect x="2.5" y="4.5" width="19" height="15" rx="2.5" />
              <path d="M10 9.5v5l4.5-2.5z" fill="currentColor" stroke="none" />
            </svg>
          </div>
        )}
        <span className="scene-card__time">
          {formatClockRange(scene.start_seconds, scene.end_seconds)}
        </span>
        {!hasDialogue && (
          <span className="scene-card__no-dialogue" title="voice_ratio < 0.05 y 0 caracteres de diálogo">
            Sin diálogo
          </span>
        )}
      </div>

      <div className="scene-card__body">
        <div className="scene-card__top">
          <span className="scene-card__duration" title="Duración de la escena">
            {formatSecondsShort(scene.duration_seconds)}
          </span>
          <span className="scene-card__detector" title="Detector de cortes">
            {detectorLabel(scene.detector)}
          </span>
          <div className="scene-card__actions">
            <button
              type="button"
              className={`btn btn--sm scene-card__star ${scene.user_marked ? "scene-card__star--on" : ""}`}
              title={scene.user_marked ? "Desmarcar escena" : "Marcar escena como interesante"}
              onClick={handleToggleMark}
              disabled={busy}
              aria-pressed={scene.user_marked}
            >
              {scene.user_marked ? "★" : "☆"}
            </button>
            <button
              type="button"
              className={`btn btn--sm ${scene.user_note ? "scene-card__note--set" : "btn--ghost"}`}
              title="Nota opcional de la escena"
              onClick={openNote}
            >
              Nota
            </button>
          </div>
        </div>

        <div className="scene-card__score">
          <ScoreBar value={scene.combined_score} />
        </div>

        {scene.user_note && <p className="scene-card__note">{scene.user_note}</p>}
        {error && (
          <p className="form-error" role="alert">
            {error}
          </p>
        )}

        {(categories.length > 0 || generalTags.length > 0 || characterTags.length > 0) && (
          <div className="scene-card__chips">
            {categories.length > 0 && (
              <TagChips
                title="Categorías"
                variant="purple"
                tags={categories.map(([id]) => categoryLabel(id))}
              />
            )}
            <TagChips title="Etiquetas WD14" variant="blue" tags={generalTags} />
            <TagChips title="Personajes" variant="muted" tags={characterTags} />
          </div>
        )}

        <button
          type="button"
          className="scene-card__why-toggle"
          onClick={() => setExpanded((value) => !value)}
          aria-expanded={expanded}
        >
          {expanded ? "Ocultar desglose" : "¿Por qué esta puntuación?"}
        </button>

        {expanded && (
          <div className="scene-card__why">
            <table className="why-table">
              <thead>
                <tr>
                  <th scope="col">Señal</th>
                  <th scope="col">Normalizada</th>
                  <th scope="col">Peso</th>
                  <th scope="col">Contribución</th>
                </tr>
              </thead>
              <tbody>
                {SIGNAL_ORDER.map((id) => {
                  const signal = signals[id];
                  if (!signal) return null;
                  return (
                    <tr key={id}>
                      <td>{signalLabel(id, signal.label_es)}</td>
                      <td className="why-table__num">{formatNumberEs(signal.normalized)}</td>
                      <td className="why-table__num">{formatNumberEs(signal.weight)}</td>
                      <td className="why-table__num">{formatNumberEs(signal.contribution)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>

            {raw && (
              <dl className="scene-raw">
                <div>
                  <dt>Movimiento (medio/pico)</dt>
                  <dd>
                    {formatNumberEs(raw.motion?.mean)} / {formatNumberEs(raw.motion?.peak)}
                  </dd>
                </div>
                <div>
                  <dt>Audio RMS (medio/pico)</dt>
                  <dd>
                    {formatNumberEs(raw.audio?.rms_mean)} / {formatNumberEs(raw.audio?.rms_peak)}
                  </dd>
                </div>
                <div>
                  <dt>Proporción de voz</dt>
                  <dd>{formatProbability(raw.voice_ratio)}</dd>
                </div>
                <div>
                  <dt>Caracteres de diálogo</dt>
                  <dd>{formatNumberEs(raw.speech_chars)}</dd>
                </div>
                {raw.wd14_action_raw !== null && raw.wd14_action_raw !== undefined && (
                  <div>
                    <dt>Acción WD14 (cruda)</dt>
                    <dd>{formatNumberEs(raw.wd14_action_raw)}</dd>
                  </div>
                )}
                {raw.semantic_raw !== null && raw.semantic_raw !== undefined && (
                  <div>
                    <dt>Semántica SigLIP (cruda)</dt>
                    <dd>{formatNumberEs(raw.semantic_raw)}</dd>
                  </div>
                )}
              </dl>
            )}

            {fragments.length > 0 && (
              <div className="scene-fragments">
                <h4>Fragmentos de transcripción</h4>
                <ul>
                  {fragments.map((fragment, index) => (
                    <li
                      key={`${index}-${fragment.start}`}
                      className={fragment.is_low_confidence ? "fragment--low" : undefined}
                      title={
                        fragment.is_low_confidence
                          ? "Segmento con baja confianza del ASR"
                          : undefined
                      }
                    >
                      <span className="fragment__time">
                        {formatClock(fragment.start)} - {formatClock(fragment.end)}
                      </span>
                      <span className="fragment__text">{fragment.text}</span>
                      {fragment.is_low_confidence && <Badge variant="warn">Baja confianza</Badge>}
                    </li>
                  ))}
                </ul>
              </div>
            )}

            <p className="scene-why-note">
              {scene.score_breakdown?.note?.trim() || RELATIVE_INTEREST_NOTE}
            </p>
          </div>
        )}
      </div>

      {noteOpen && (
        <Modal title={`Nota de la escena (${formatClock(scene.start_seconds)})`} onClose={() => setNoteOpen(false)} width={480}>
          <div className="form-field">
            <label htmlFor={`scene-note-${scene.id}`}>Nota opcional (máx. 2000 caracteres)</label>
            <textarea
              id={`scene-note-${scene.id}`}
              value={noteDraft}
              maxLength={2000}
              rows={4}
              onChange={(event) => setNoteDraft(event.target.value)}
              placeholder="Ej.: buena transición, recortar el final…"
              disabled={noteBusy}
            />
          </div>
          <p className="form-hint">
            Guardar la nota marca la escena como interesante (borde morado).
          </p>
          {noteError && (
            <p className="form-error" role="alert">
              {noteError}
            </p>
          )}
          <div className="modal-actions">
            <button
              type="button"
              className="btn btn--ghost"
              onClick={() => setNoteOpen(false)}
              disabled={noteBusy}
            >
              Cancelar
            </button>
            <button
              type="button"
              className="btn btn--primary"
              onClick={() => void saveNote()}
              disabled={noteBusy}
            >
              {noteBusy ? "Guardando…" : "Guardar nota"}
            </button>
          </div>
        </Modal>
      )}
    </article>
  );
}
