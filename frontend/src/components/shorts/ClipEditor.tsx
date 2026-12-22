import { useMemo, useState } from "react";
import { api, toApiError } from "../../api/client";
import type { ShortCue, ShortDetail, ShortEdit, ShortUpdatePayload } from "../../api/types";

const MIN_CLIP_SECONDS = 3;
const MAX_CLIP_SECONDS = 180;
const CONTEXT_SECONDS = 20;
const FILMSTRIP_FRAMES = 12;

interface EditorProps {
  detail: ShortDetail;
  onSaved: (detail: ShortDetail) => void;
}

function timecode(seconds: number): string {
  const minutes = Math.floor(seconds / 60);
  return `${minutes}:${(seconds - minutes * 60).toFixed(1).padStart(4, "0")}`;
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

/** Guarda en el backend y devuelve el detalle actualizado a la vista. */
function useSave({ detail, onSaved }: EditorProps) {
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const save = async (payload: ShortUpdatePayload) => {
    setSaving(true);
    setError(null);
    try {
      await api.updateShort(detail.candidate.id, payload);
      onSaved(await api.getShort(detail.candidate.id));
    } catch (err) {
      setError(toApiError(err).message);
    } finally {
      setSaving(false);
    }
  };
  return { save, saving, error };
}

/** Montaje: entrada/salida sobre fotogramas reales, gancho, velocidad, audio y color. */
export function MontageEditor(props: EditorProps) {
  const { detail } = props;
  const { candidate } = detail;
  const { save, saving, error } = useSave(props);
  const limit = detail.episode_duration ?? candidate.end_seconds;

  const [start, setStart] = useState(candidate.start_seconds);
  const [end, setEnd] = useState(candidate.end_seconds);
  const [title, setTitle] = useState(candidate.title);
  const [edit, setEdit] = useState<ShortEdit>(detail.edit);
  const [fps, setFps] = useState(detail.config?.fps ? String(detail.config.fps) : "");
  const [frameTimes, setFrameTimes] = useState({ start, end });

  // Ventana visible de la línea de tiempo: el clip guardado y su contexto.
  const windowStart = Math.max(0, candidate.start_seconds - CONTEXT_SECONDS);
  const windowEnd = Math.min(limit, candidate.end_seconds + CONTEXT_SECONDS);
  const span = Math.max(0.1, windowEnd - windowStart);
  const filmstrip = useMemo(
    () =>
      Array.from(
        { length: FILMSTRIP_FRAMES },
        (_, index) => windowStart + (span * (index + 0.5)) / FILMSTRIP_FRAMES,
      ),
    [windowStart, span],
  );

  const patch = (changes: Partial<ShortEdit>) => setEdit((previous) => ({ ...previous, ...changes }));
  const moveStart = (value: number) =>
    setStart(clamp(value, Math.max(0, end - MAX_CLIP_SECONDS), end - MIN_CLIP_SECONDS));
  const moveEnd = (value: number) =>
    setEnd(clamp(value, start + MIN_CLIP_SECONDS, Math.min(limit, start + MAX_CLIP_SECONDS)));
  // Los fotogramas se piden al soltar, no en cada píxel del arrastre.
  const commitFrames = () => setFrameTimes({ start, end });
  const nudge = (edge: "start" | "end", delta: number) => {
    const next = {
      start: edge === "start" ? clamp(start + delta, Math.max(0, end - MAX_CLIP_SECONDS), end - MIN_CLIP_SECONDS) : start,
      end: edge === "end" ? clamp(end + delta, start + MIN_CLIP_SECONDS, Math.min(limit, start + MAX_CLIP_SECONDS)) : end,
    };
    setStart(next.start);
    setEnd(next.end);
    setFrameTimes(next);
  };

  const pickMusic = async () => {
    const picked = await window.aniverse?.pickAudio?.();
    if (picked) patch({ music_path: picked });
  };

  const percent = (seconds: number) => `${clamp(((seconds - windowStart) / span) * 100, 0, 100)}%`;
  const finalSeconds = (end - start) / edit.speed;

  return (
    <div className="montage">
      {detail.source_available ? (
        <>
          <div className="timeline">
            <div className="timeline__strip" aria-hidden="true">
              {filmstrip.map((time) => (
                <img key={time} src={api.getEpisodeFrameUrl(candidate.episode_id, time)} alt="" />
              ))}
              <div className="timeline__shade" style={{ left: 0, width: percent(start) }} />
              <div className="timeline__shade" style={{ left: percent(end), right: 0 }} />
            </div>
            <input
              type="range"
              className="timeline__range"
              aria-label="Inicio del clip"
              min={windowStart}
              max={windowEnd}
              step={0.1}
              value={start}
              onChange={(event) => moveStart(Number(event.target.value))}
              onPointerUp={commitFrames}
              onKeyUp={commitFrames}
            />
            <input
              type="range"
              className="timeline__range"
              aria-label="Final del clip"
              min={windowStart}
              max={windowEnd}
              step={0.1}
              value={end}
              onChange={(event) => moveEnd(Number(event.target.value))}
              onPointerUp={commitFrames}
              onKeyUp={commitFrames}
            />
          </div>
          <div className="trim-frames">
            {(["start", "end"] as const).map((edge) => (
              <figure key={edge}>
                <img
                  src={api.getEpisodeFrameUrl(candidate.episode_id, edge === "end" ? frameTimes.end - 0.1 : frameTimes.start)}
                  alt={edge === "start" ? "Primer fotograma" : "Último fotograma"}
                />
                <figcaption>
                  <strong>
                    {edge === "start" ? "Inicio" : "Final"} {timecode(edge === "start" ? start : end)}
                  </strong>
                  <span>
                    {[-1, -0.1, 0.1, 1].map((delta) => (
                      <button
                        key={delta}
                        type="button"
                        className="btn btn--ghost btn--sm"
                        onClick={() => nudge(edge, delta)}
                      >
                        {delta > 0 ? `+${delta}` : `−${-delta}`} s
                      </button>
                    ))}
                  </span>
                </figcaption>
              </figure>
            ))}
          </div>
          <p className="muted">Duración final: {finalSeconds.toFixed(1)} s (YouTube Shorts admite hasta 180 s)</p>
        </>
      ) : (
        <p className="muted">El episodio original no está disponible: el corte no se puede cambiar.</p>
      )}

      <div className="form-grid">
        <label>
          Nombre del Short
          <input type="text" maxLength={200} value={title} onChange={(event) => setTitle(event.target.value)} />
        </label>
        <label>
          Título en pantalla
          <input
            type="text"
            maxLength={120}
            placeholder="Ej.: Nadie esperaba este final"
            value={edit.hook_text}
            onChange={(event) => patch({ hook_text: event.target.value })}
          />
        </label>
        <label>
          Título visible ({edit.hook_always ? "todo el clip" : `${edit.hook_seconds} s`})
          <input
            disabled={edit.hook_always}
            type="range" min={1} max={10} step={0.5} value={edit.hook_seconds}
            onChange={(event) => patch({ hook_seconds: Number(event.target.value) })}
          />
        </label>
        <label className="checkbox">
          <input
            type="checkbox"
            checked={edit.hook_always}
            onChange={(event) => patch({ hook_always: event.target.checked })}
          />
          Título fijo todo el clip
        </label>
        <label>
          Velocidad ({edit.speed}×)
          <input
            type="range" min={0.5} max={2} step={0.05} value={edit.speed}
            onChange={(event) => patch({ speed: Number(event.target.value) })}
          />
        </label>
        <label>
          Volumen ({Math.round(edit.volume * 100)}%)
          <input
            type="range" min={0} max={2} step={0.05} value={edit.volume}
            onChange={(event) => patch({ volume: Number(event.target.value) })}
          />
        </label>
        <label>
          Fundido de entrada y salida ({edit.fade_seconds} s)
          <input
            type="range" min={0} max={2} step={0.1} value={edit.fade_seconds}
            onChange={(event) => patch({ fade_seconds: Number(event.target.value) })}
          />
        </label>
        <label>
          Color
          <select value={edit.color} onChange={(event) => patch({ color: event.target.value as ShortEdit["color"] })}>
            <option value="none">Original</option>
            <option value="vivid">Vivo</option>
            <option value="cinematic">Cinematográfico</option>
          </select>
        </label>
        <label>
          Fotogramas por segundo
          <select value={fps} onChange={(event) => setFps(event.target.value)}>
            {detail.config?.fps ? null : <option value="">Como el original</option>}
            <option value="24">24</option>
            <option value="30">30</option>
            <option value="60">60</option>
          </select>
        </label>
        <label className="checkbox">
          <input
            type="checkbox"
            checked={edit.normalize_audio}
            onChange={(event) => patch({ normalize_audio: event.target.checked })}
          />
          Igualar el volumen para YouTube
        </label>
        <label className="checkbox">
          <input
            type="checkbox"
            checked={edit.remaster}
            onChange={(event) => patch({ remaster: event.target.checked })}
          />
          Remasterizar (menos ruido, líneas más nítidas)
        </label>
      </div>
      <div className="music-row">
        <label>
          Música de fondo
          <input
            type="text"
            value={edit.music_path}
            placeholder="Sin música"
            readOnly={Boolean(window.aniverse?.pickAudio)}
            onChange={(event) => patch({ music_path: event.target.value })}
          />
        </label>
        {window.aniverse?.pickAudio ? (
          <button type="button" className="btn" onClick={() => void pickMusic()}>
            Elegir…
          </button>
        ) : null}
        {edit.music_path ? (
          <>
            <button type="button" className="btn btn--ghost" onClick={() => patch({ music_path: "" })}>
              Quitar
            </button>
            <label>
              Volumen de la música ({Math.round(edit.music_volume * 100)}%)
              <input
                type="range" min={0} max={1} step={0.05} value={edit.music_volume}
                onChange={(event) => patch({ music_volume: Number(event.target.value) })}
              />
            </label>
          </>
        ) : null}
      </div>
      <p className="muted">La música baja sola cuando hay diálogo. Usa pistas libres de derechos.</p>
      {error ? <p className="error-text" role="alert">{error}</p> : null}
      <button
        type="button"
        className="btn btn--primary"
        disabled={saving || !title.trim()}
        onClick={() =>
          void save({
            ...edit,
            title: title.trim(),
            ...(fps ? { fps: Number(fps) } : {}),
            ...(detail.source_available ? { start_seconds: start, end_seconds: end } : {}),
          })
        }
      >
        {saving ? "Guardando…" : "Guardar montaje"}
      </button>
    </div>
  );
}

/** Texto y tiempos de cada subtítulo (segundos desde el inicio del clip). */
export function CueEditor(props: EditorProps) {
  const { detail } = props;
  const { save, saving, error } = useSave(props);
  const duration = detail.candidate.duration_seconds;
  const [cues, setCues] = useState<ShortCue[]>(detail.subtitles?.cues ?? []);

  if (!detail.subtitles) return null;

  const change = (index: number, changes: Partial<ShortCue>) =>
    setCues((previous) => previous.map((cue, i) => (i === index ? { ...cue, ...changes } : cue)));
  const add = () => {
    const last = cues[cues.length - 1];
    const start = Math.min(last ? last.end : 0, Math.max(0, duration - 0.5));
    setCues([...cues, { start, end: Math.min(duration, start + 2), text: "", low_confidence: false }]);
  };

  return (
    <div className="cue-editor">
      <h4>Texto de los subtítulos</h4>
      {cues.length === 0 ? <p className="muted">Sin subtítulos: puedes escribirlos a mano.</p> : null}
      <ul>
        {cues.map((cue, index) => (
          <li key={index}>
            <input
              type="number" step={0.1} min={0} max={duration} value={cue.start}
              aria-label={`Inicio del subtítulo ${index + 1}`}
              onChange={(event) => change(index, { start: Number(event.target.value) })}
            />
            <input
              type="number" step={0.1} min={0} max={duration} value={cue.end}
              aria-label={`Final del subtítulo ${index + 1}`}
              onChange={(event) => change(index, { end: Number(event.target.value) })}
            />
            <textarea
              rows={2} maxLength={300} value={cue.text}
              aria-label={`Texto del subtítulo ${index + 1}`}
              title={cue.low_confidence ? "Transcripción dudosa: revísala" : undefined}
              className={cue.low_confidence ? "cue-editor__doubtful" : undefined}
              onChange={(event) => change(index, { text: event.target.value })}
            />
            <button
              type="button" className="btn btn--ghost btn--sm"
              aria-label={`Quitar el subtítulo ${index + 1}`}
              onClick={() => setCues(cues.filter((_, i) => i !== index))}
            >
              ✕
            </button>
          </li>
        ))}
      </ul>
      {error ? <p className="error-text" role="alert">{error}</p> : null}
      <div className="actions-row">
        <button type="button" className="btn btn--ghost" onClick={add}>
          Añadir subtítulo
        </button>
        <button
          type="button" className="btn btn--primary" disabled={saving}
          onClick={() => void save({ cues: cues.map(({ start, end, text }) => ({ start, end, text })) })}
        >
          {saving ? "Guardando…" : "Guardar subtítulos"}
        </button>
      </div>
    </div>
  );
}

/** Ficha sugerida para subir el Short a YouTube. */
export function PublishPanel({ detail }: { detail: ShortDetail }) {
  const [copied, setCopied] = useState<string | null>(null);
  const kit = detail.publish;
  if (!kit) return null;

  const copy = async (label: string, text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(label);
    } catch {
      setCopied(null);
    }
  };

  return (
    <div className="publish-panel">
      <label>
        Título
        <input type="text" readOnly value={kit.title} />
      </label>
      <label>
        Descripción y hashtags
        <textarea readOnly rows={7} value={kit.description} />
      </label>
      <div className="actions-row">
        <button type="button" className="btn" onClick={() => void copy("título", kit.title)}>
          Copiar título
        </button>
        <button type="button" className="btn" onClick={() => void copy("descripción", kit.description)}>
          Copiar descripción
        </button>
        {detail.candidate.has_export_video ? (
          <a className="btn btn--primary" href={api.getShortDownloadUrl(detail.candidate.id)}>
            Guardar MP4
          </a>
        ) : null}
        <span className="muted" role="status">{copied ? `Copiado: ${copied}` : ""}</span>
      </div>
      <p className="muted">
        Las escenas de anime tienen derechos de autor: YouTube puede bloquear el vídeo, desviar sus
        ingresos o sancionar el canal. Añade comentario, crítica o análisis propio y usa material para el
        que tengas permiso.
      </p>
    </div>
  );
}
