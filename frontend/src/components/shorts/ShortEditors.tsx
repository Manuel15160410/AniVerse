import { useEffect, useState } from "react";
import type { ShortDetail, ShortUpdatePayload } from "../../api/types";
import { api } from "../../api/client";

export interface SubtitleStyleState {
  font_name: string;
  font_size: number;
  bold: boolean;
  primary_colour: string;
  outline_colour: string;
  back_colour: string;
  outline: number;
  shadow: number;
  border_style: number;
  alignment: number;
  margin_v: number;
  max_chars_per_line: number;
  animation: string;
  words_per_group: number;
  uppercase: boolean;
  highlight_colour: string;
}

const ALIGNMENT_OPTIONS: ReadonlyArray<{ value: number; label: string }> = [
  { value: 8, label: "Arriba centro" },
  { value: 2, label: "Abajo centro" },
  { value: 5, label: "Centro" },
];

const PHRASES = { animation: "none", uppercase: false, bold: true, border_style: 1, margin_v: 340 };

const STYLE_PRESETS: ReadonlyArray<{ label: string; style: Partial<SubtitleStyleState> }> = [
  {
    label: "Palabra a palabra",
    style: {
      font_name: "Poppins", font_size: 116, bold: true, primary_colour: "&H00FFFFFF",
      outline_colour: "&H00000000", highlight_colour: "&H0000FFFF", outline: 6, shadow: 3,
      border_style: 1, alignment: 2, margin_v: 658, animation: "words", words_per_group: 3, uppercase: true,
    },
  },
  {
    label: "Frases clásicas",
    style: { ...PHRASES, font_name: "Arial", font_size: 58, primary_colour: "&H00FFFFFF", outline_colour: "&H00000000", outline: 3, shadow: 1 },
  },
  {
    label: "Frases en amarillo",
    style: { ...PHRASES, font_name: "Trebuchet MS", font_size: 68, primary_colour: "&H0000E5FF", outline_colour: "&H00000000", outline: 5, shadow: 1 },
  },
];

/**
 * Edición de subtítulos: tamaño, tipografía, colores, contorno, sombra,
 * fondo (BorderStyle 3), posición y división de frases. Guarda en el
 * backend, que regenera SRT/ASS/VTT localmente (sin traducción).
 */
export function SubtitleStyleEditor({
  detail,
  onSaved,
}: {
  detail: ShortDetail;
  onSaved: (detail: ShortDetail) => void;
}) {
  const subtitle = detail.subtitles;
  const style = (subtitle?.style ?? {}) as Partial<SubtitleStyleState>;
  const [state, setState] = useState<SubtitleStyleState>({
    font_name: (style.font_name as string) ?? "Arial",
    font_size: Number(style.font_size ?? 58),
    bold: Boolean(style.bold ?? true),
    primary_colour: (style.primary_colour as string) ?? "&H00FFFFFF",
    outline_colour: (style.outline_colour as string) ?? "&H00000000",
    back_colour: (style.back_colour as string) ?? "&H60000000",
    outline: Number(style.outline ?? 3),
    shadow: Number(style.shadow ?? 1),
    border_style: Number(style.border_style ?? 1),
    alignment: Number(style.alignment ?? 2),
    margin_v: Number(style.margin_v ?? 340),
    max_chars_per_line: Number(style.max_chars_per_line ?? 34),
    animation: style.animation ?? "none",
    words_per_group: Number(style.words_per_group ?? 3),
    uppercase: Boolean(style.uppercase ?? false),
    highlight_colour: style.highlight_colour ?? "&H0000FFFF",
  });
  const [enabled, setEnabled] = useState(subtitle?.enabled ?? true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!subtitle) {
    return <p className="muted">Este candidato aún no tiene información de subtítulos.</p>;
  }

  if (!subtitle.available) {
    return (
      <div className="subtitle-editor subtitle-editor--empty">
        <p className="muted">{subtitle.note ?? "Sin transcripción: los subtítulos no están disponibles."}</p>
      </div>
    );
  }

  const update = (patch: Partial<SubtitleStyleState>) =>
    setState((previous) => ({ ...previous, ...patch }));

  const save = async () => {
    setSaving(true);
    setError(null);
    try {
      await api.updateShort(detail.candidate.id, {
        subtitle_enabled: enabled,
        subtitle_style: { ...state },
      });
      const refreshed = await api.getShort(detail.candidate.id);
      onSaved(refreshed);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="subtitle-editor">
      <p className="muted subtitle-editor__note">
        {subtitle.language ? subtitle.note : "Subtítulos escritos a mano."}{" "}
        {subtitle.low_confidence_count > 0
          ? `${subtitle.low_confidence_count} fragmento(s) de baja confianza marcados con (?) — no se presentan como confirmados.`
          : null}
      </p>
      <h4>Estilo</h4>
      <div className="actions-row">
        {STYLE_PRESETS.map((preset) => (
          <button key={preset.label} type="button" className="btn btn--ghost btn--sm" onClick={() => update(preset.style)}>
            {preset.label}
          </button>
        ))}
      </div>
      <div className="form-grid">
        <label className="checkbox">
          <input type="checkbox" checked={enabled} onChange={(event) => setEnabled(event.target.checked)} />
          Mostrar subtítulos en el vídeo
        </label>
        <label>
          Tipografía
          <select
            value={state.font_name}
            onChange={(event) => update({ font_name: event.target.value })}
          >
            <option value="Arial">Arial</option>
            <option value="Poppins">Poppins</option>
            <option value="Verdana">Verdana</option>
            <option value="Trebuchet MS">Trebuchet MS</option>
            <option value="Impact">Impact</option>
          </select>
        </label>
        <label>
          Tamaño ({state.font_size})
          <input
            type="range"
            min={24}
            max={120}
            value={state.font_size}
            onChange={(event) => update({ font_size: Number(event.target.value) })}
          />
        </label>
        <label>
          Posición
          <select
            value={state.alignment}
            onChange={(event) => update({ alignment: Number(event.target.value) })}
          >
            {ALIGNMENT_OPTIONS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </label>
        <label>
          Margen inferior ({state.margin_v})
          <input
            type="range"
            min={60}
            max={1500}
            step={10}
            value={state.margin_v}
            onChange={(event) => update({ margin_v: Number(event.target.value) })}
          />
        </label>
        <label>
          Contorno ({state.outline})
          <input
            type="range"
            min={0}
            max={8}
            value={state.outline}
            onChange={(event) => update({ outline: Number(event.target.value) })}
          />
        </label>
        <label>
          Sombra ({state.shadow})
          <input
            type="range"
            min={0}
            max={6}
            value={state.shadow}
            onChange={(event) => update({ shadow: Number(event.target.value) })}
          />
        </label>
        <label className="checkbox">
          <input
            type="checkbox"
            checked={state.animation === "words"}
            onChange={(event) => update({ animation: event.target.checked ? "words" : "none" })}
          />
          Resaltar la palabra que suena
        </label>
        <label className="checkbox">
          <input
            type="checkbox"
            checked={state.uppercase}
            onChange={(event) => update({ uppercase: event.target.checked })}
          />
          Mayúsculas
        </label>
        <label>
          Palabras a la vez ({state.words_per_group})
          <input
            type="range"
            min={1}
            max={6}
            disabled={state.animation !== "words"}
            value={state.words_per_group}
            onChange={(event) => update({ words_per_group: Number(event.target.value) })}
          />
        </label>
        <label>
          Caracteres por línea ({state.max_chars_per_line})
          <input
            type="range"
            min={16}
            max={48}
            value={state.max_chars_per_line}
            onChange={(event) => update({ max_chars_per_line: Number(event.target.value) })}
          />
        </label>
        <label className="checkbox">
          <input
            type="checkbox"
            checked={state.border_style === 3}
            onChange={(event) => update({ border_style: event.target.checked ? 3 : 1 })}
          />
          Fondo semitransparente (caja)
        </label>
        <label className="checkbox">
          <input
            type="checkbox"
            checked={state.bold}
            onChange={(event) => update({ bold: event.target.checked })}
          />
          Negrita
        </label>
      </div>
      <div className="colour-row">
        <label>
          Texto
          <input
            type="color"
            value={assColourToHex(state.primary_colour)}
            onChange={(event) => update({ primary_colour: hexToAssColour(event.target.value, state.primary_colour) })}
          />
        </label>
        <label>
          Palabra actual
          <input
            type="color"
            value={assColourToHex(state.highlight_colour)}
            onChange={(event) => update({ highlight_colour: hexToAssColour(event.target.value, state.highlight_colour) })}
          />
        </label>
        <label>
          Contorno
          <input
            type="color"
            value={assColourToHex(state.outline_colour)}
            onChange={(event) => update({ outline_colour: hexToAssColour(event.target.value, state.outline_colour) })}
          />
        </label>
        <label>
          Fondo
          <input
            type="color"
            value={assColourToHex(state.back_colour)}
            onChange={(event) => update({ back_colour: hexToAssColour(event.target.value, state.back_colour, 0x60) })}
          />
        </label>
      </div>
      {error ? <p className="error-text">{error}</p> : null}
      <div className="actions-row">
        <button type="button" className="btn btn--primary" onClick={save} disabled={saving}>
          {saving ? "Guardando…" : "Guardar estilo y regenerar archivos"}
        </button>
        <a className="btn btn--ghost" href={api.getShortSubtitlesUrl(detail.candidate.id, "srt")} target="_blank" rel="noreferrer">
          Ver SRT
        </a>
        <a className="btn btn--ghost" href={api.getShortSubtitlesUrl(detail.candidate.id, "ass")} target="_blank" rel="noreferrer">
          Ver ASS
        </a>
      </div>
    </div>
  );
}

/** Convierte &HAABBGGRR de ASS a #RRGGBB para <input type="color">. */
function assColourToHex(ass: string): string {
  const match = /&H([0-9A-Fa-f]{8})/.exec(ass ?? "");
  if (!match) return "#ffffff";
  const value = match[1];
  const blue = value.slice(2, 4);
  const green = value.slice(4, 6);
  const red = value.slice(6, 8);
  return `#${red}${green}${blue}`.toLowerCase();
}

/** Convierte #RRGGBB a &HAABBGGRR conservando la alfa original (o la dada). */
function hexToAssColour(hex: string, previous: string, defaultAlpha = 0x00): string {
  const match = /^#?([0-9A-Fa-f]{6})$/.exec(hex ?? "");
  if (!match) return previous;
  const value = match[1];
  const red = value.slice(0, 2);
  const green = value.slice(2, 4);
  const blue = value.slice(4, 6);
  const previousMatch = /&H([0-9A-Fa-f]{8})/.exec(previous ?? "");
  const alpha = previousMatch ? previousMatch[1].slice(0, 2) : defaultAlpha.toString(16).padStart(2, "0");
  return `&H${alpha}${blue}${green}${red}`.toUpperCase();
}

/**
 * Editor del reencuadre vertical: modo, offsets y vista previa REAL del
 * encuadre (JPEG renderizado por FFmpeg con la misma cadena de filtros).
 */
export function ReframeEditor({
  detail,
  onSaved,
}: {
  detail: ShortDetail;
  onSaved: (detail: ShortDetail) => void;
}) {
  const reframe = detail.reframe;
  const [mode, setMode] = useState(reframe?.mode ?? "center");
  const [xOffset, setXOffset] = useState(reframe?.x_offset ?? 0);
  const [yOffset, setYOffset] = useState(reframe?.y_offset ?? 0);
  const duration = detail.candidate.duration_seconds;
  const [at, setAt] = useState(Math.round((duration / 2) * 10) / 10);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Cada fotograma lo renderiza FFmpeg: se espera a que paren los controles.
  const buildFrameUrl = () =>
    api.getShortFramePreviewUrl(detail.candidate.id, {
      mode,
      x_offset: xOffset,
      y_offset: yOffset,
      at,
      v: `${detail.candidate.start_seconds}-${detail.edit.color}-${detail.edit.remaster}`,
    });
  const [frameUrl, setFrameUrl] = useState(buildFrameUrl);
  const nextFrameUrl = buildFrameUrl();
  useEffect(() => {
    const timer = window.setTimeout(() => setFrameUrl(nextFrameUrl), 300);
    return () => window.clearTimeout(timer);
  }, [nextFrameUrl]);

  if (!reframe) {
    return <p className="muted">Este candidato aún no tiene configuración de reencuadre.</p>;
  }


  const save = async () => {
    setSaving(true);
    setError(null);
    try {
      await api.updateShort(detail.candidate.id, {
        reframe_mode: mode as ShortUpdatePayload["reframe_mode"],
        x_offset: xOffset,
        y_offset: yOffset,
      });
      const refreshed = await api.getShort(detail.candidate.id);
      onSaved(refreshed);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="reframe-editor">
      <div className="reframe-editor__preview">
        <img src={frameUrl} alt="Vista previa del encuadre vertical" className="reframe-editor__frame" />
        <span className="muted">1080 × 1920 (9:16) · fotograma real renderizado con FFmpeg</span>
      </div>
      <div className="reframe-editor__controls">
        <label>
          Modo
          <select value={mode} onChange={(event) => setMode(event.target.value)}>
            <option value="framed">Marco con barras negras (sigue la acción)</option>
            <option value="center">Centrado (recorte)</option>
            <option value="smart">Pantalla completa (sigue la acción)</option>
            <option value="blur">Fondo desenfocado (sin recorte)</option>
            <option value="manual">Manual (con offsets)</option>
          </select>
        </label>
        <label>
          Momento del clip ({at.toFixed(1)} s)
          <input
            type="range"
            min={0}
            max={duration}
            step={0.1}
            value={at}
            onChange={(event) => setAt(Number(event.target.value))}
          />
        </label>
        <label>
          Posición horizontal ({Math.round(xOffset)}%)
          <input
            type="range"
            min={-100}
            max={100}
            value={xOffset}
            onChange={(event) => setXOffset(Number(event.target.value))}
          />
        </label>
        <label>
          Posición vertical ({Math.round(yOffset)}%)
          <input
            type="range"
            min={-100}
            max={100}
            value={yOffset}
            onChange={(event) => setYOffset(Number(event.target.value))}
          />
        </label>
        {error ? <p className="error-text">{error}</p> : null}
        <button type="button" className="btn btn--primary" onClick={save} disabled={saving}>
          {saving ? "Guardando…" : "Guardar reencuadre"}
        </button>
      </div>
    </div>
  );
}
