import { useEffect, useMemo, useState } from "react";
import { toApiError } from "../../api/client";
import { useAnalysisConfig } from "../../hooks/useAnalysisConfig";
import { ErrorBanner } from "../ErrorBanner";
import { Spinner } from "../Spinner";

interface NumericField {
  key: string;
  label: string;
  hint?: string;
  step: string;
  min?: string;
}

const WEIGHT_FIELDS: ReadonlyArray<NumericField> = [
  { key: "motion", label: "Movimiento", step: "0.01", min: "0" },
  { key: "wd14_action", label: "Acción (WD14)", step: "0.01", min: "0" },
  { key: "semantic", label: "Semántica (SigLIP)", step: "0.01", min: "0" },
  { key: "audio", label: "Audio", step: "0.01", min: "0" },
  { key: "dialog", label: "Diálogo", step: "0.01", min: "0" },
  { key: "duration", label: "Duración", step: "0.01", min: "0" },
];

const THRESHOLD_FIELDS: ReadonlyArray<NumericField> = [
  { key: "wd14_threshold", label: "Umbral WD14", step: "0.01", min: "0" },
  { key: "min_scene_seconds", label: "Escena mínima (s)", step: "0.1", min: "0" },
  { key: "max_scene_seconds", label: "Escena máxima (s)", step: "0.1", min: "0" },
  { key: "scene_sample_fps", label: "FPS de muestreo", step: "0.1", min: "0" },
  { key: "frames_per_scene", label: "Fotogramas por escena", step: "1", min: "0" },
  { key: "vram_limit_mb", label: "Presupuesto VRAM (MB)", step: "100", min: "0" },
];

interface AnalysisConfigEditorProps {
  open: boolean;
  onToggle: () => void;
}

/** Editor colapsable de pesos (suman 1) y umbrales del análisis. */
export function AnalysisConfigEditor({ open, onToggle }: AnalysisConfigEditorProps) {
  const { config, loading, error, saving, save, reload } = useAnalysisConfig(open);

  const [weights, setWeights] = useState<Record<string, string>>({});
  const [thresholds, setThresholds] = useState<Record<string, string>>({});
  const [saveError, setSaveError] = useState<string | null>(null);
  const [savedAt, setSavedAt] = useState<string | null>(null);

  useEffect(() => {
    if (!config) return;
    setWeights(recordToStrings(config.weights_json, WEIGHT_FIELDS));
    setThresholds(recordToStrings(config.thresholds_json, THRESHOLD_FIELDS));
    setSavedAt(config.updated_at);
  }, [config]);

  const weightSum = useMemo(
    () => sumValues(weights, WEIGHT_FIELDS),
    [weights],
  );
  const sumWarning = Math.abs(weightSum - 1) > 0.0001;

  const handleSave = async () => {
    setSaveError(null);
    const parsedWeights = parseRecords(weights, WEIGHT_FIELDS);
    const parsedThresholds = parseRecords(thresholds, THRESHOLD_FIELDS);
    if (!parsedWeights || !parsedThresholds) {
      setSaveError("Todos los valores deben ser números válidos (usa punto decimal).");
      return;
    }
    try {
      await save({ weights: parsedWeights, thresholds: parsedThresholds });
      setSavedAt(new Date().toISOString());
    } catch (err) {
      setSaveError(toApiError(err).message);
    }
  };

  return (
    <section className="card config-editor">
      <button type="button" className="config-editor__toggle" onClick={onToggle} aria-expanded={open}>
        <span className={`config-editor__chevron ${open ? "config-editor__chevron--open" : ""}`} aria-hidden="true">
          ▸
        </span>
        Configuración de análisis (pesos y umbrales)
      </button>

      {open && (
        <div className="config-editor__body">
          {loading ? (
            <div className="panel__loading">
              <Spinner />
            </div>
          ) : error ? (
            <ErrorBanner error={error} onRetry={reload} />
          ) : config ? (
            <>
              <div className="config-editor__grid">
                <fieldset className="config-editor__group">
                  <legend>
                    Pesos de las señales{" "}
                    <span className={sumWarning ? "config-sum config-sum--warn" : "config-sum"}>
                      suma: {weightSum.toFixed(3)}
                      {sumWarning ? " (debería ser 1)" : ""}
                    </span>
                  </legend>
                  {WEIGHT_FIELDS.map((field) => (
                    <label key={field.key} className="config-field">
                      <span>{field.label}</span>
                      <input
                        type="number"
                        inputMode="decimal"
                        step={field.step}
                        min={field.min}
                        value={weights[field.key] ?? ""}
                        onChange={(event) =>
                          setWeights((prev) => ({ ...prev, [field.key]: event.target.value }))
                        }
                      />
                    </label>
                  ))}
                </fieldset>

                <fieldset className="config-editor__group">
                  <legend>Umbrales del pipeline</legend>
                  {THRESHOLD_FIELDS.map((field) => (
                    <label key={field.key} className="config-field">
                      <span>{field.label}</span>
                      <input
                        type="number"
                        inputMode="decimal"
                        step={field.step}
                        min={field.min}
                        value={thresholds[field.key] ?? ""}
                        onChange={(event) =>
                          setThresholds((prev) => ({ ...prev, [field.key]: event.target.value }))
                        }
                      />
                    </label>
                  ))}
                </fieldset>
              </div>

              {saveError && (
                <p className="form-error" role="alert">
                  {saveError}
                </p>
              )}
              {!saveError && savedAt && (
                <p className="form-hint">Última actualización: {new Date(savedAt).toLocaleString("es-ES")}</p>
              )}

              <div className="config-editor__actions">
                <button
                  type="button"
                  className="btn btn--primary btn--sm"
                  onClick={() => void handleSave()}
                  disabled={saving}
                >
                  {saving ? "Guardando…" : "Guardar configuración"}
                </button>
                <button type="button" className="btn btn--ghost btn--sm" onClick={reload} disabled={saving}>
                  Descartar cambios
                </button>
              </div>
            </>
          ) : (
            <p className="panel-hint">No hay configuración disponible.</p>
          )}
        </div>
      )}
    </section>
  );
}

function recordToStrings(
  source: Record<string, number>,
  fields: ReadonlyArray<NumericField>,
): Record<string, string> {
  const result: Record<string, string> = {};
  for (const field of fields) {
    const value = source[field.key];
    result[field.key] = typeof value === "number" && Number.isFinite(value) ? String(value) : "";
  }
  return result;
}

function sumValues(
  values: Record<string, string>,
  fields: ReadonlyArray<NumericField>,
): number {
  let total = 0;
  for (const field of fields) {
    const parsed = Number(values[field.key]);
    if (Number.isFinite(parsed)) total += parsed;
  }
  return total;
}

function parseRecords(
  values: Record<string, string>,
  fields: ReadonlyArray<NumericField>,
): Record<string, number> | null {
  const result: Record<string, number> = {};
  for (const field of fields) {
    const raw = (values[field.key] ?? "").trim();
    if (!raw) continue;
    const parsed = Number(raw);
    if (!Number.isFinite(parsed)) return null;
    result[field.key] = parsed;
  }
  return result;
}
