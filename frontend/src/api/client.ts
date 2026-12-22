import type {
  AnalysisConfig,
  AnalysisSession,
  Episode,
  EpisodeStatus,
  LlmStatus,
  ModelInfo,
  Page,
  Project,
  Scene,
  SceneQuery,
  ShortCandidate,
  ShortDetail,
  ShortsConfigInfo,
  ShortUpdatePayload,
  SystemStatus,
  Task,
  TaskStatus,
  TranscriptData,
} from "./types";

const LS_KEY = "aniverse.apiBase";
export const DEFAULT_API_BASE = "http://127.0.0.1:8791";

/** Error normalizado del backend: {"error":{"code","message","details"}}. */
export class ApiError extends Error {
  readonly code: string;
  readonly status: number;
  readonly details: unknown;

  constructor(message: string, code: string, status: number, details?: unknown) {
    super(message);
    this.name = "ApiError";
    this.code = code;
    this.status = status;
    this.details = details;
  }
}

export function toApiError(error: unknown): ApiError {
  if (error instanceof ApiError) return error;
  if (typeof error === "string" && error.trim()) {
    return new ApiError(error, "app_error", 0);
  }
  if (error instanceof Error && error.message) {
    return new ApiError(error.message, "client_error", 0);
  }
  return new ApiError("Error inesperado en la aplicación.", "unknown_error", 0);
}

export function normalizeBase(raw: string): string {
  const trimmed = raw.trim();
  if (!trimmed) return DEFAULT_API_BASE;
  const withScheme = /^https?:\/\//i.test(trimmed) ? trimmed : `http://${trimmed}`;
  return withScheme.replace(/\/+$/, "");
}

function resolveInitialBase(): string {
  try {
    const saved = localStorage.getItem(LS_KEY);
    if (saved && saved.trim()) return normalizeBase(saved);
    // Puente de Electron: se adopta una sola vez por encima del valor por defecto.
    const desktopUrl = window.aniverse?.getBackendUrl?.() ?? null;
    if (desktopUrl && desktopUrl.trim()) {
      const normalized = normalizeBase(desktopUrl);
      localStorage.setItem(LS_KEY, normalized);
      return normalized;
    }
  } catch {
    // localStorage puede no estar disponible: se usa el valor por defecto.
  }
  return DEFAULT_API_BASE;
}

let currentBase = resolveInitialBase();
const baseListeners = new Set<(base: string) => void>();

export function getApiBase(): string {
  return currentBase;
}

export function setApiBase(raw: string): string {
  currentBase = normalizeBase(raw);
  try {
    localStorage.setItem(LS_KEY, currentBase);
  } catch {
    // Sin persistencia: la base vive solo en memoria durante esta sesión.
  }
  for (const listener of baseListeners) listener(currentBase);
  return currentBase;
}

export function subscribeApiBase(listener: (base: string) => void): () => void {
  baseListeners.add(listener);
  return () => {
    baseListeners.delete(listener);
  };
}

export function thumbnailUrl(episodeId: string): string {
  return `${currentBase}/api/episodes/${episodeId}/thumbnail`;
}

/** Fotograma representativo de una escena (JPEG). */
export function sceneFrameUrl(scene: Pick<Scene, "id" | "representative_frame_url">): string | null {
  if (!scene.representative_frame_url) return null;
  if (/^https?:\/\//i.test(scene.representative_frame_url)) return scene.representative_frame_url;
  return `${currentBase}${scene.representative_frame_url.startsWith("/") ? "" : "/"}${
    scene.representative_frame_url
  }`;
}

export function hasDesktopBridge(): boolean {
  return typeof window.aniverse?.pickVideo === "function";
}

export async function pickVideoPath(): Promise<string | null> {
  if (!window.aniverse) return null;
  return window.aniverse.pickVideo();
}

interface RequestOptions {
  method?: "GET" | "POST" | "PATCH" | "PUT" | "DELETE";
  body?: unknown;
  signal?: AbortSignal;
}

function buildQuery(params: Record<string, string | number | null | undefined>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === null || value === undefined || value === "") continue;
    search.set(key, String(value));
  }
  const qs = search.toString();
  return qs ? `?${qs}` : "";
}

async function parseErrorResponse(response: Response): Promise<ApiError> {
  const fallback = new ApiError(
    `El backend respondió con el error HTTP ${response.status}.`,
    `http_${response.status}`,
    response.status,
  );
  try {
    const data: unknown = await response.json();
    if (data && typeof data === "object" && "error" in data) {
      const payload = (data as { error?: unknown }).error;
      if (payload && typeof payload === "object") {
        const err = payload as { code?: unknown; message?: unknown; details?: unknown };
        const code = typeof err.code === "string" ? err.code : fallback.code;
        const message =
          typeof err.message === "string" && err.message ? err.message : fallback.message;
        return new ApiError(message, code, response.status, err.details);
      }
    }
  } catch {
    // Cuerpo sin JSON válido: se usa el error genérico HTTP.
  }
  return fallback;
}

async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { method = "GET", body, signal } = options;
  const init: RequestInit = { method, signal };
  if (body !== undefined) {
    init.headers = { "Content-Type": "application/json" };
    init.body = JSON.stringify(body);
  }

  let response: Response;
  try {
    response = await fetch(`${currentBase}${path}`, init);
  } catch (error) {
    if (signal?.aborted) throw error;
    if (error instanceof TypeError) {
      throw new ApiError(
        "No se pudo conectar con el backend. Comprueba que esté en ejecución y revisa la URL en Ajustes.",
        "network_error",
        0,
      );
    }
    throw error;
  }

  if (!response.ok) {
    throw await parseErrorResponse(response);
  }
  if (response.status === 204) return undefined as T;

  const text = await response.text();
  if (!text) return undefined as T;
  try {
    return JSON.parse(text) as T;
  } catch {
    throw new ApiError(
      "La respuesta del backend no es un JSON válido.",
      "invalid_response",
      response.status,
    );
  }
}

export interface ImportEpisodeResult {
  episode: Episode;
  task: Task;
}

export interface EpisodeListParams {
  project_id?: string | null;
  status?: EpisodeStatus | null;
  q?: string | null;
  limit?: number;
  offset?: number;
}

export const api = {
  async getHealth(): Promise<void> {
    await request<void>("/api/health");
  },

  getSystemStatus(): Promise<SystemStatus> {
    return request<SystemStatus>("/api/system/status");
  },

  listProjects(limit = 200, offset = 0): Promise<Page<Project>> {
    return request<Page<Project>>(`/api/projects${buildQuery({ limit, offset })}`);
  },

  createProject(body: { name: string; description?: string | null }): Promise<Project> {
    return request<Project>("/api/projects", { method: "POST", body });
  },

  updateProject(
    id: string,
    body: { name?: string; description?: string | null },
  ): Promise<Project> {
    return request<Project>(`/api/projects/${encodeURIComponent(id)}`, { method: "PATCH", body });
  },

  deleteProject(id: string): Promise<void> {
    return request<void>(`/api/projects/${encodeURIComponent(id)}`, { method: "DELETE" });
  },

  listEpisodes(params: EpisodeListParams, signal?: AbortSignal): Promise<Page<Episode>> {
    const query = buildQuery({
      project_id: params.project_id,
      status: params.status,
      q: params.q,
      limit: params.limit,
      offset: params.offset,
    });
    return request<Page<Episode>>(`/api/episodes${query}`, { signal });
  },

  getEpisode(id: string): Promise<Episode> {
    return request<Episode>(`/api/episodes/${encodeURIComponent(id)}`);
  },

  importEpisode(body: {
    path: string;
    project_id?: string | null;
    title?: string | null;
  }): Promise<ImportEpisodeResult> {
    return request<ImportEpisodeResult>("/api/episodes/import", { method: "POST", body });
  },

  updateEpisode(
    id: string,
    body: { title?: string; project_id?: string | null; remove_project?: boolean },
  ): Promise<Episode> {
    return request<Episode>(`/api/episodes/${encodeURIComponent(id)}`, { method: "PATCH", body });
  },

  deleteEpisode(id: string): Promise<void> {
    return request<void>(`/api/episodes/${encodeURIComponent(id)}`, { method: "DELETE" });
  },

  listTasks(status?: TaskStatus | null, limit = 50, offset = 0): Promise<Page<Task>> {
    return request<Page<Task>>(`/api/tasks${buildQuery({ status, limit, offset })}`);
  },

  getTask(id: string): Promise<Task> {
    return request<Task>(`/api/tasks/${encodeURIComponent(id)}`);
  },

  cancelTask(id: string): Promise<Task> {
    return request<Task>(`/api/tasks/${encodeURIComponent(id)}/cancel`, { method: "POST" });
  },

  /* ------------------------------------------------ Fase 3: modelos */

  listModels(signal?: AbortSignal): Promise<ModelInfo[]> {
    return request<ModelInfo[]>("/api/models", { signal });
  },

  downloadModel(name: string): Promise<{ task: Task }> {
    return request<{ task: Task }>(`/api/models/${encodeURIComponent(name)}/download`, {
      method: "POST",
    });
  },

  /* ------------------------------------------------ Fase 3: análisis */

  analyzeEpisode(
    episodeId: string,
    body: {
      language?: "auto" | "es" | "ja" | null;
      weights?: Record<string, number>;
      thresholds?: Record<string, number>;
    },
  ): Promise<{ task: Task }> {
    return request<{ task: Task }>(`/api/episodes/${encodeURIComponent(episodeId)}/analyze`, {
      method: "POST",
      body,
    });
  },

  listAnalysisSessions(
    episodeId: string,
    limit = 20,
    signal?: AbortSignal,
  ): Promise<Page<AnalysisSession>> {
    return request<Page<AnalysisSession>>(
      `/api/episodes/${encodeURIComponent(episodeId)}/analysis${buildQuery({ limit })}`,
      { signal },
    );
  },

  listScenes(
    episodeId: string,
    params: SceneQuery = {},
    signal?: AbortSignal,
  ): Promise<Page<Scene>> {
    const query = buildQuery({
      order: params.order,
      category: params.category,
      tag: params.tag,
      min_score: params.min_score,
      limit: params.limit,
      offset: params.offset,
      session_id: params.session_id,
    });
    return request<Page<Scene>>(
      `/api/episodes/${encodeURIComponent(episodeId)}/scenes${query}`,
      { signal },
    );
  },

  listCandidates(episodeId: string, top = 10, signal?: AbortSignal): Promise<Page<Scene>> {
    return request<Page<Scene>>(
      `/api/episodes/${encodeURIComponent(episodeId)}/candidates${buildQuery({ top })}`,
      { signal },
    );
  },

  getTranscript(episodeId: string, signal?: AbortSignal): Promise<TranscriptData> {
    return request<TranscriptData>(
      `/api/episodes/${encodeURIComponent(episodeId)}/transcript`,
      { signal },
    );
  },

  markScene(
    sceneId: string,
    body: { marked: boolean; note?: string | null },
  ): Promise<Scene> {
    return request<Scene>(`/api/scenes/${encodeURIComponent(sceneId)}/mark`, {
      method: "PATCH",
      body,
    });
  },

  getAnalysisConfig(signal?: AbortSignal): Promise<AnalysisConfig> {
    return request<AnalysisConfig>("/api/analysis/config", { signal });
  },

  updateAnalysisConfig(body: {
    weights?: Record<string, number>;
    thresholds?: Record<string, number>;
    options?: Record<string, unknown>;
  }): Promise<AnalysisConfig> {
    return request<AnalysisConfig>("/api/analysis/config", { method: "PUT", body });
  },

  /* ------------------------------------------------- Fase 4: Shorts */

  buildShorts(
    episodeId: string,
    body: {
      session_id?: string | null;
      duration_preset?: string;
      target_seconds?: number;
      min_seconds?: number;
      max_seconds?: number;
      top_n?: number;
      use_llm?: boolean;
      skip_themes?: boolean;
    } = {},
  ): Promise<{ task: Task }> {
    return request<{ task: Task }>(
      `/api/episodes/${encodeURIComponent(episodeId)}/shorts/build`,
      { method: "POST", body },
    );
  },

  /** Todo en uno: analiza el episodio, elige los mejores momentos y los exporta. */
  autoShorts(
    episodeId: string,
    body: {
      duration_preset?: string;
      top_n?: number;
      min_seconds?: number;
      max_seconds?: number;
      use_llm?: boolean;
      skip_themes?: boolean;
    } = {},
  ): Promise<{ task: Task }> {
    return request<{ task: Task }>(
      `/api/episodes/${encodeURIComponent(episodeId)}/auto-shorts`,
      { method: "POST", body },
    );
  },

  listEpisodeShorts(
    episodeId: string,
    order: "score_desc" | "recent" | "time" = "score_desc",
    signal?: AbortSignal,
  ): Promise<Page<ShortCandidate>> {
    return request<Page<ShortCandidate>>(
      `/api/episodes/${encodeURIComponent(episodeId)}/shorts${buildQuery({ order })}`,
      { signal },
    );
  },

  listShorts(
    params: {
      episode_id?: string | null;
      status?: string | null;
      favorite?: boolean | null;
      order?: string;
      limit?: number;
      offset?: number;
    } = {},
    signal?: AbortSignal,
  ): Promise<Page<ShortCandidate>> {
    return request<Page<ShortCandidate>>(
      `/api/shorts${buildQuery({
        episode_id: params.episode_id,
        status: params.status,
        favorite: params.favorite === null || params.favorite === undefined ? null : String(params.favorite),
        order: params.order,
        limit: params.limit,
        offset: params.offset,
      })}`,
      { signal },
    );
  },

  getShort(id: string, signal?: AbortSignal): Promise<ShortDetail> {
    return request<ShortDetail>(`/api/shorts/${encodeURIComponent(id)}`, { signal });
  },

  updateShort(id: string, body: ShortUpdatePayload): Promise<ShortCandidate> {
    return request<ShortCandidate>(`/api/shorts/${encodeURIComponent(id)}`, {
      method: "PATCH",
      body,
    });
  },

  deleteShort(id: string): Promise<void> {
    return request<void>(`/api/shorts/${encodeURIComponent(id)}`, { method: "DELETE" });
  },

  renderShortPreview(id: string): Promise<{ task: Task }> {
    return request<{ task: Task }>(`/api/shorts/${encodeURIComponent(id)}/preview`, {
      method: "POST",
    });
  },

  exportShort(id: string): Promise<{ task: Task }> {
    return request<{ task: Task }>(`/api/shorts/${encodeURIComponent(id)}/export`, {
      method: "POST",
    });
  },

  /** Convierte una ruta del backend (/api/…) en URL absoluta. */
  mediaUrl(path: string | null): string | null {
    return path?.startsWith("/") ? `${currentBase}${path}` : path;
  },

  getEpisodeFrameUrl(id: string, at: number): string {
    return `${currentBase}/api/episodes/${encodeURIComponent(id)}/frame?at=${at.toFixed(1)}`;
  },

  getShortVideoUrl(id: string, kind: "preview" | "export", version: number): string {
    return `${currentBase}/api/shorts/${encodeURIComponent(id)}/video?kind=${kind}&v=${version}`;
  },

  getShortDownloadUrl(id: string): string {
    return `${currentBase}/api/shorts/${encodeURIComponent(id)}/video?kind=export&download=true`;
  },

  getShortThumbnailUrl(id: string): string {
    return `${currentBase}/api/shorts/${encodeURIComponent(id)}/thumbnail`;
  },

  getShortFramePreviewUrl(
    id: string,
    params: { mode?: string; x_offset?: number; y_offset?: number; at?: number; v?: string },
  ): string {
    return `${currentBase}/api/shorts/${encodeURIComponent(id)}/frame-preview${buildQuery({
      mode: params.mode,
      x_offset: params.x_offset,
      y_offset: params.y_offset,
      at: params.at,
      v: params.v,
    })}`;
  },

  getShortSubtitlesUrl(id: string, fmt: "srt" | "ass" | "vtt"): string {
    return `${currentBase}/api/shorts/${encodeURIComponent(id)}/subtitles/${fmt}`;
  },

  getShortVttUrl(id: string): string {
    return `${currentBase}/api/shorts/${encodeURIComponent(id)}/subtitles/vtt`;
  },

  getShortsConfig(signal?: AbortSignal): Promise<ShortsConfigInfo> {
    return request<ShortsConfigInfo>("/api/shorts/config", { signal });
  },

  updateShortsConfig(settings: Record<string, unknown>): Promise<ShortsConfigInfo> {
    return request<ShortsConfigInfo>("/api/shorts/config", {
      method: "PUT",
      body: { settings },
    });
  },

  getLlmStatus(signal?: AbortSignal): Promise<LlmStatus> {
    return request<LlmStatus>("/api/shorts/llm/status", { signal });
  },

  downloadLlmModel(): Promise<{ task: Task }> {
    return request<{ task: Task }>("/api/shorts/llm/download-model", { method: "POST" });
  },
};
