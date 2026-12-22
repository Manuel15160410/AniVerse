export type EpisodeStatus = "pending" | "probing" | "ready" | "error";
export type TaskStatus = "queued" | "running" | "completed" | "failed" | "canceled";

export interface SystemStatus {
  app: { name: string; version: string; data_dir: string; db_path: string };
  ffmpeg: {
    found: boolean;
    version: string | null;
    ffprobe_version: string | null;
    ffmpeg_path: string | null;
    ffprobe_path: string | null;
  };
  storage: {
    data_dir: string;
    db_path: string;
    project_count: number;
    episode_count: number;
    episode_ready_count: number;
  };
}

export interface Project {
  id: string;
  name: string;
  description: string | null;
  episode_count: number;
  created_at: string;
  updated_at: string;
}

export interface Episode {
  id: string;
  project_id: string | null;
  title: string;
  original_path: string;
  file_name: string;
  extension: string;
  size_bytes: number | null;
  duration_seconds: number | null;
  width: number | null;
  height: number | null;
  fps: number | null;
  video_codec: string | null;
  audio_codec: string | null;
  has_audio: boolean;
  bitrate: number | null;
  status: EpisodeStatus;
  error_message: string | null;
  has_thumbnail: boolean;
  thumbnail_url: string | null;
  created_at: string;
  updated_at: string;
}

export interface Task {
  id: string;
  type: string;
  status: TaskStatus;
  progress: number;
  message: string | null;
  error: string | null;
  episode_id: string | null;
  payload: Record<string, unknown> | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface Page<T> {
  items: T[];
  total: number;
}

/* ============================================================
   Fase 3 — Modelos locales
   ============================================================ */

export interface ModelInfo {
  name: string;
  purpose: string;
  license: string;
  license_notes: string;
  source_url: string;
  runtime: string;
  memory_requirement_mb: number;
  expected_size_bytes: number;
  size_on_disk_bytes: number;
  installed: boolean;
  status: string;
  version: string | null;
  sha256: string | null;
  local_path: string | null;
  error: string | null;
}

/* ============================================================
   Fase 3 — Análisis: sesiones, escenas, transcripción y config
   ============================================================ */

export type AnalysisSessionStatus =
  | "queued"
  | "running"
  | "completed"
  | "failed"
  | "canceled";

export type SceneDetector = "transnetv2" | "pyscenedetect";

export interface AnalysisTimings {
  stages_seconds?: Record<string, number>;
  warnings?: string[];
}

export interface AnalysisSession {
  id: string;
  episode_id: string;
  status: AnalysisSessionStatus | string;
  stage: string | null;
  progress: number;
  message: string | null;
  error: string | null;
  config_json: Record<string, unknown> | null;
  model_versions_json: Record<string, unknown> | null;
  timings_json: AnalysisTimings | null;
  vram_peak_mb: number | null;
  ram_peak_mb: number | null;
  scene_count: number | null;
  analysis_seconds: number | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

/** Entrada de etiqueta WD14 agregada para una escena. */
export interface SceneTagHit {
  tag: string;
  mean: number;
  max: number;
  frames: number;
}

/** Evidencia de acción WD14 por etiqueta. */
export interface SceneActionEvidence {
  score_max: number;
  frames: number;
}

export interface SceneTags {
  general?: SceneTagHit[];
  character?: SceneTagHit[];
  action_evidence?: Record<string, SceneActionEvidence>;
}

export interface SceneCategoryHit {
  mean: number;
  max: number;
  frames: number;
}

export interface SceneCategories {
  categories?: Record<string, SceneCategoryHit>;
  top_category?: string | null;
}

export interface TranscriptFragment {
  start: number;
  end: number;
  text: string;
  is_low_confidence?: boolean;
}

export interface SceneTranscript {
  fragments?: TranscriptFragment[];
}

export interface ScoreSignal {
  label_es?: string;
  normalized?: number;
  weight?: number;
  contribution?: number;
}

export interface ScoreBreakdown {
  signals?: Record<string, ScoreSignal>;
  weights_sum?: number | null;
  raw?: {
    motion?: { mean?: number | null; peak?: number | null } | null;
    audio?: { rms_mean?: number | null; rms_peak?: number | null } | null;
    voice_ratio?: number | null;
    speech_chars?: number | null;
    wd14_action_raw?: number | null;
    semantic_raw?: number | null;
  } | null;
  note?: string;
}

export interface Scene {
  id: string;
  session_id: string;
  position: number;
  start_seconds: number;
  end_seconds: number;
  duration_seconds: number;
  representative_ts: number | null;
  representative_frame_url: string | null;
  detector: string | null;
  motion_mean: number | null;
  motion_peak: number | null;
  audio_rms_mean: number | null;
  audio_rms_peak: number | null;
  voice_ratio: number | null;
  speech_chars: number | null;
  tags: SceneTags | null;
  categories: SceneCategories | null;
  transcript: SceneTranscript | null;
  combined_score: number;
  score_breakdown: ScoreBreakdown | null;
  user_marked: boolean;
  user_note: string | null;
  created_at: string;
}

export interface SceneQuery {
  order?: "score_desc" | "time";
  category?: string | null;
  tag?: string | null;
  min_score?: number | null;
  limit?: number;
  offset?: number;
  session_id?: string | null;
}

export interface TranscriptSegment {
  start_seconds: number;
  end_seconds: number;
  text: string;
  language: string | null;
  language_probability: number | null;
  avg_logprob: number | null;
  no_speech_prob: number | null;
  is_low_confidence: boolean;
}

export interface TranscriptData {
  language: string | null;
  language_probability: number | null;
  items: TranscriptSegment[];
  total: number;
}

export interface AnalysisConfig {
  id: string;
  name: string;
  is_default: boolean;
  weights_json: Record<string, number>;
  thresholds_json: Record<string, number>;
  options_json: Record<string, unknown> | null;
  updated_at: string;
}

/* ============================================================
   Fase 4 — Constructor de Shorts
   ============================================================ */

export type ShortStatus =
  | "candidate"
  | "preview_pending"
  | "preview_ready"
  | "ready_to_export"
  | "error";

export type DurationPreset =
  | "corto"
  | "medio"
  | "estandar"
  | "largo"
  | "extendido"
  | "personalizado";

export const DURATION_PRESET_SECONDS: Record<string, number> = {
  corto: 30,
  medio: 45,
  estandar: 60,
  largo: 75,
  extendido: 90,
};

export interface ShortScoreSignal {
  label_es?: string;
  normalized?: number;
  weight?: number;
  contribution?: number;
}

export interface ShortScoreBreakdown {
  signals?: Record<string, ShortScoreSignal>;
  weights_sum?: number | null;
  note?: string;
  start_cut?: { seconds: number; original: number; confidence: number; reason: string };
  end_cut?: { seconds: number; original: number; confidence: number; reason: string };
}

export interface ShortLlmReview {
  status?: string;
  model?: string | null;
  rank?: number | null;
  reason?: string | null;
  notes?: string | null;
}

export interface ShortCandidate {
  id: string;
  episode_id: string;
  session_id: string;
  title: string;
  start_seconds: number;
  end_seconds: number;
  duration_seconds: number;
  score: number;
  score_breakdown: ShortScoreBreakdown | null;
  heuristic_score: number | null;
  llm_review: ShortLlmReview | null;
  status: ShortStatus | string;
  error_message: string | null;
  favorite: boolean;
  duration_preset: string | null;
  category_summary: {
    categories?: [string, number][];
    characters?: [string, number][];
  } | null;
  thumbnail_url: string | null;
  scene_count: number;
  has_preview_video: boolean;
  has_export_video: boolean;
  /** Cambian con cada render: evitan reproducir un vídeo antiguo. */
  preview_version: number;
  export_version: number;
  /** Hay ediciones posteriores al último render. */
  preview_outdated: boolean;
  export_outdated: boolean;
  subtitles_available: boolean;
  subtitle_language: string | null;
  subtitle_note: string | null;
  reframe_mode: string | null;
  created_at: string;
}

export interface ShortCutPointInfo {
  kind: string;
  seconds: number;
  original_seconds: number;
  confidence: number;
  reason: string | null;
}

export interface ShortSceneLinkInfo {
  scene_id: string;
  position: number;
  contribution: number;
  start_seconds: number | null;
  end_seconds: number | null;
  thumbnail_url: string | null;
}

export interface ShortCue {
  start: number;
  end: number;
  text: string;
  low_confidence: boolean;
}

export interface ShortEdit {
  hook_text: string;
  hook_seconds: number;
  hook_always: boolean;
  speed: number;
  volume: number;
  normalize_audio: boolean;
  fade_seconds: number;
  color: "none" | "vivid" | "cinematic";
  remaster: boolean;
  music_path: string;
  music_volume: number;
}

export interface ShortPublishKit {
  title: string;
  description: string;
  hashtags: string[];
}

export interface ShortSubtitleInfo {
  available: boolean;
  enabled: boolean;
  burned_in: boolean;
  language: string | null;
  language_probability: number | null;
  is_original_language: boolean;
  translated: boolean;
  low_confidence_count: number;
  note: string | null;
  style: Record<string, unknown> | null;
  cues: ShortCue[];
}

export interface ShortReframeInfo {
  mode: string;
  x_offset: number;
  y_offset: number;
  smart_center: number | null;
  blur_background: boolean;
  src_width: number | null;
  src_height: number | null;
  plan: Record<string, unknown> | null;
}

export interface ShortRenderInfo {
  id: string;
  kind: "preview" | "export" | string;
  status: string;
  progress: number;
  error: string | null;
  file_path: string | null;
  size_bytes: number | null;
  duration_seconds: number | null;
  width: number | null;
  height: number | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface ShortExportInfo {
  id: string;
  output_path: string;
  format: string;
  width: number | null;
  height: number | null;
  size_bytes: number | null;
  status: string;
  created_at: string;
}

export interface ShortClipConfigInfo {
  duration_preset: string;
  target_seconds: number;
  min_seconds: number;
  max_seconds: number;
  fps: number | null;
  options: Record<string, unknown> | null;
}

export interface ShortDetail {
  candidate: ShortCandidate;
  config: ShortClipConfigInfo | null;
  subtitles: ShortSubtitleInfo | null;
  reframe: ShortReframeInfo | null;
  scenes: ShortSceneLinkInfo[];
  cut_points: ShortCutPointInfo[];
  renders: ShortRenderInfo[];
  exports: ShortExportInfo[];
  edit: ShortEdit;
  episode_duration: number | null;
  source_available: boolean;
  publish: ShortPublishKit | null;
}

export interface ShortsConfigInfo {
  id: string;
  name: string;
  is_default: boolean;
  settings_json: {
    duration_preset?: string;
    target_seconds?: number;
    min_seconds?: number;
    max_seconds?: number;
    top_n?: number;
    join_threshold?: number;
    use_llm?: boolean;
    weights?: Record<string, number> | null;
    preview_width?: number;
    preview_height?: number;
    export_width?: number;
    export_height?: number;
    enable_nvenc?: boolean;
  };
  updated_at: string;
}

export interface LlmStatus {
  server_ok: boolean;
  base_url: string;
  model: string;
  model_installed: boolean;
  models: string[];
  loaded_models: string[];
  vram_free_mb: number | null;
  vram_total_mb: number | null;
  vram_required_mb: number;
  vram_sufficient: boolean;
  error: string | null;
}

export interface ShortUpdatePayload extends Partial<ShortEdit> {
  start_seconds?: number;
  end_seconds?: number;
  cues?: Pick<ShortCue, "start" | "end" | "text">[];
  title?: string;
  favorite?: boolean;
  notes?: string;
  fps?: number;
  subtitle_enabled?: boolean;
  subtitle_burned_in?: boolean;
  subtitle_style?: Record<string, unknown>;
  reframe_mode?: "center" | "smart" | "blur" | "manual" | "framed";
  x_offset?: number;
  y_offset?: number;
  target_seconds?: number;
  min_seconds?: number;
  max_seconds?: number;
}
