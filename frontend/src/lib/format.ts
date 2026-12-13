import type { AnalysisSessionStatus, EpisodeStatus, TaskStatus } from "../api/types";

const UNKNOWN = "—";

/** Duración como h:mm:ss o mm:ss. */
export function formatDuration(seconds: number | null): string {
  if (seconds === null || !Number.isFinite(seconds) || seconds < 0) return UNKNOWN;
  const total = Math.round(seconds);
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  const mm = hours > 0 ? String(minutes).padStart(2, "0") : String(minutes);
  const ss = String(secs).padStart(2, "0");
  return hours > 0 ? `${hours}:${mm}:${ss}` : `${mm}:${ss}`;
}

/** Marca de tiempo con décimas: m:ss.d (o h:mm:ss.d para vídeos largos). */
export function formatClock(seconds: number | null | undefined, tenths = true): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds) || seconds < 0) {
    return UNKNOWN;
  }
  const total = Math.floor(seconds);
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  const mm = hours > 0 ? String(minutes).padStart(2, "0") : String(minutes);
  const ss = String(secs).padStart(2, "0");
  const base = hours > 0 ? `${hours}:${mm}:${ss}` : `${mm}:${ss}`;
  if (!tenths) return base;
  const dec = Math.floor((seconds - total) * 10);
  return `${base}.${dec}`;
}

/** Intervalo de una escena: "0:12.3 - 0:24.8". */
export function formatClockRange(
  start: number | null | undefined,
  end: number | null | undefined,
): string {
  return `${formatClock(start)} - ${formatClock(end)}`;
}

const numberFormatterEs = new Intl.NumberFormat("es-ES", { maximumFractionDigits: 2 });
const numberFormatterEs1 = new Intl.NumberFormat("es-ES", { maximumFractionDigits: 1 });

/** Segundos legibles en español: "12,4 s". */
export function formatSecondsShort(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) return UNKNOWN;
  return `${numberFormatterEs1.format(seconds)} s`;
}

/** Puntuación 0-100 con separador decimal español. */
export function formatScore(score: number | null | undefined): string {
  if (score === null || score === undefined || !Number.isFinite(score)) return UNKNOWN;
  return numberFormatterEs1.format(Math.round(score * 10) / 10);
}

/** Probabilidad 0-1 como porcentaje: "87%". */
export function formatProbability(probability: number | null | undefined): string {
  if (probability === null || probability === undefined || !Number.isFinite(probability)) {
    return UNKNOWN;
  }
  return `${Math.round(probability * 100)}%`;
}

/** Memoria en MB como MB/GB. */
export function formatMemoryMb(mb: number | null | undefined): string {
  if (mb === null || mb === undefined || !Number.isFinite(mb) || mb < 0) return UNKNOWN;
  if (mb < 1024) return `${numberFormatterEs.format(Math.round(mb))} MB`;
  return `${numberFormatterEs1.format(Math.round((mb / 1024) * 10) / 10)} GB`;
}

/** Valor numérico genérico (señales crudas). */
export function formatNumberEs(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return UNKNOWN;
  return numberFormatterEs.format(value);
}

const BYTE_UNITS: ReadonlyArray<string> = ["KB", "MB", "GB", "TB", "PB"];

/** Tamaño en base 1024: B, KB, MB, GB… */
export function formatBytes(bytes: number | null): string {
  if (bytes === null || !Number.isFinite(bytes) || bytes < 0) return UNKNOWN;
  if (bytes < 1024) return `${bytes} B`;
  let value = bytes;
  let unit = "B";
  for (const next of BYTE_UNITS) {
    value /= 1024;
    unit = next;
    if (value < 1024) break;
  }
  const rounded =
    value >= 100 ? value.toFixed(0) : value >= 10 ? value.toFixed(1) : value.toFixed(2);
  return `${rounded} ${unit}`;
}

export function formatFps(fps: number | null): string {
  if (fps === null || !Number.isFinite(fps) || fps <= 0) return UNKNOWN;
  return `${Math.round(fps * 1000) / 1000} fps`;
}

export function formatResolution(width: number | null, height: number | null): string {
  if (width === null && height === null) return UNKNOWN;
  return `${width ?? "?"}×${height ?? "?"}`;
}

const dateTimeFormatter = new Intl.DateTimeFormat("es-ES", {
  dateStyle: "medium",
  timeStyle: "short",
});
const dateFormatter = new Intl.DateTimeFormat("es-ES", { dateStyle: "medium" });

export function formatDateTime(iso: string | null): string {
  if (!iso) return UNKNOWN;
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return dateTimeFormatter.format(date);
}

export function formatDate(iso: string | null): string {
  if (!iso) return UNKNOWN;
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return dateFormatter.format(date);
}

export function formatCount(value: number | null): string {
  if (value === null) return UNKNOWN;
  return new Intl.NumberFormat("es-ES").format(value);
}

/** Convierte tipos de tarea como "import_episode" en "Import episode". */
export function humanizeTaskType(type: string): string {
  const cleaned = type.replace(/[_-]+/g, " ").trim();
  if (!cleaned) return type;
  return cleaned.charAt(0).toUpperCase() + cleaned.slice(1);
}

export const EPISODE_STATUS_LABEL: Record<EpisodeStatus, string> = {
  pending: "Pendiente",
  probing: "Analizando",
  ready: "Listo",
  error: "Error",
};

export const TASK_STATUS_LABEL: Record<TaskStatus, string> = {
  queued: "En cola",
  running: "En ejecución",
  completed: "Completada",
  failed: "Fallida",
  canceled: "Cancelada",
};

export const ANALYSIS_STATUS_LABEL: Record<AnalysisSessionStatus, string> = {
  queued: "En cola",
  running: "En ejecución",
  completed: "Completado",
  failed: "Fallido",
  canceled: "Cancelado",
};
