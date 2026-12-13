import type { AnalysisSessionStatus, EpisodeStatus, TaskStatus } from "../api/types";
import type { BadgeVariant } from "../components/Badge";

export const EPISODE_STATUS_VARIANT: Record<EpisodeStatus, BadgeVariant> = {
  pending: "warn",
  probing: "blue",
  ready: "success",
  error: "error",
};

export const TASK_STATUS_VARIANT: Record<TaskStatus, BadgeVariant> = {
  queued: "muted",
  running: "blue",
  completed: "success",
  failed: "error",
  canceled: "purple",
};

/** Los estados de sesión de análisis comparten los valores de las tareas. */
export const ANALYSIS_STATUS_VARIANT: Record<AnalysisSessionStatus, BadgeVariant> =
  TASK_STATUS_VARIANT;
