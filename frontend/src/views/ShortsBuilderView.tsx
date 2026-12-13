import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, toApiError } from "../api/client";
import {
  DURATION_PRESET_SECONDS,
  type LlmStatus,
  type ShortCandidate,
  type ShortDetail,
  type Task,
} from "../api/types";
import { EmptyState } from "../components/EmptyState";
import { ErrorBanner } from "../components/ErrorBanner";
import { ProgressBar } from "../components/ProgressBar";
import { Spinner } from "../components/Spinner";
import {
  ReframeEditor,
  SubtitleStyleEditor,
} from "../components/shorts/ShortEditors";
import {
  ShortCandidateCard,
  shortStatusLabel,
} from "../components/shorts/ShortCandidateCard";
import { ShortScoreBreakdown } from "../components/shorts/ShortScoreBreakdown";
import { VideoPlayer } from "../components/shorts/VideoPlayer";
import { useEpisodes } from "../hooks/useEpisodes";
import { useTasks } from "../hooks/useTasks";
import { formatSecondsShort } from "../lib/format";

type DetailTab = "breakdown" | "subtitles" | "reframe" | "scenes";

const PRESETS: ReadonlyArray<{ id: string; label: string; seconds: number }> = [
  { id: "corto", label: "Corto · 30 s", seconds: 30 },
  { id: "medio", label: "Medio · 45 s", seconds: 45 },
  { id: "estandar", label: "Estándar · 60 s", seconds: 60 },
  { id: "largo", label: "Largo · 75 s", seconds: 75 },
  { id: "extendido", label: "Extendido · 90 s", seconds: 90 },
];

const DETAIL_TABS: ReadonlyArray<{ id: DetailTab; label: string }> = [
  { id: "breakdown", label: "Puntuación" },
  { id: "subtitles", label: "Subtítulos" },
  { id: "reframe", label: "Encuadre 9:16" },
  { id: "scenes", label: "Escenas y cortes" },
];

function isTaskActive(task: Task | null | undefined): boolean {
  return !!task && (task.status === "queued" || task.status === "running");
}

export function ShortsBuilderView() {
  const episodes = useEpisodes({ projectId: null, status: "ready", q: "", limit: 200, offset: 0 });
  const tasks = useTasks(80);

  const [episodeId, setEpisodeId] = useState("");
  const [preset, setPreset] = useState("estandar");
  const [minSeconds, setMinSeconds] = useState(15);
  const [maxSeconds, setMaxSeconds] = useState(90);
  const [topN, setTopN] = useState(6);
  const [useLlm, setUseLlm] = useState(true);

  const [buildTask, setBuildTask] = useState<Task | null>(null);
  const [renderTask, setRenderTask] = useState<Task | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [building, setBuilding] = useState(false);

  const [candidates, setCandidates] = useState<ShortCandidate[]>([]);
  const [candidatesTotal, setCandidatesTotal] = useState(0);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<ShortDetail | null>(null);
  const [detailTab, setDetailTab] = useState<DetailTab>("breakdown");
  const [loadingCandidates, setLoadingCandidates] = useState(false);

  const [llm, setLlm] = useState<LlmStatus | null>(null);
  const detailRef = useRef<string | null>(null);

  const loadCandidates = useCallback(
    async (targetEpisode: string) => {
      if (!targetEpisode) {
        setCandidates([]);
        setCandidatesTotal(0);
        return;
      }
      setLoadingCandidates(true);
      try {
        const page = await api.listEpisodeShorts(targetEpisode);
        setCandidates(page.items);
        setCandidatesTotal(page.total);
      } catch (err) {
        setActionError(toApiError(err).message);
      } finally {
        setLoadingCandidates(false);
      }
    },
    [],
  );

  useEffect(() => {
    void loadCandidates(episodeId);
    setSelectedId(null);
    setDetail(null);
    setBuildTask(null);
    setRenderTask(null);
  }, [episodeId, loadCandidates]);

  // Estado del LLM local (Ollama opcional).
  useEffect(() => {
    let cancelled = false;
    const controller = new AbortController();
    api
      .getLlmStatus(controller.signal)
      .then((status) => {
        if (!cancelled) setLlm(status);
      })
      .catch(() => {
        if (!cancelled) setLlm(null);
      });
    return () => {
      cancelled = true;
      controller.abort();
    };
  }, []);

  const refreshDetail = useCallback(async (id: string) => {
    try {
      const fresh = await api.getShort(id);
      setDetail(fresh);
    } catch (err) {
      setActionError(toApiError(err).message);
    }
  }, []);



  // Tarea activa en vivo (SSE actualiza `tasks`; aquí la sincronizamos).
  const liveBuildTask = useMemo(() => {
    if (!buildTask) return null;
    return tasks.tasks.find((task) => task.id === buildTask.id) ?? buildTask;
  }, [buildTask, tasks.tasks]);
  const liveRenderTask = useMemo(() => {
    if (!renderTask) return null;
    return tasks.tasks.find((task) => task.id === renderTask.id) ?? renderTask;
  }, [renderTask, tasks.tasks]);

  // Cuando la tarea de construcción termina → recargar candidatos.
  const previousBuildStatus = useRef<string | null>(null);
  useEffect(() => {
    const status = liveBuildTask?.status ?? null;
    if (previousBuildStatus.current && previousBuildStatus.current !== status) {
      if (status === "completed" || status === "failed" || status === "canceled") {
        void loadCandidates(episodeId);
        if (status === "completed") setActionError(null);
      }
    }
    previousBuildStatus.current = status;
  }, [liveBuildTask?.status, episodeId, loadCandidates]);

  // Cuando el render termina → refrescar detalle y lista.
  const previousRenderStatus = useRef<string | null>(null);
  useEffect(() => {
    const status = liveRenderTask?.status ?? null;
    if (previousRenderStatus.current && previousRenderStatus.current !== status) {
      if (status === "completed" && selectedId) {
        void refreshDetail(selectedId);
        void loadCandidates(episodeId);
      }
    }
    previousRenderStatus.current = status;
  }, [liveRenderTask?.status, selectedId, episodeId, loadCandidates, refreshDetail]);

  // Cargar el detalle al seleccionar un candidato.
  useEffect(() => {
    if (!selectedId) {
      setDetail(null);
      return;
    }
    if (detailRef.current === selectedId) return;
    detailRef.current = selectedId;
    void refreshDetail(selectedId);
  }, [selectedId, refreshDetail]);

  const targetSeconds = DURATION_PRESET_SECONDS[preset] ?? 60;

  const handleBuild = async () => {
    if (!episodeId || building) return;
    setActionError(null);
    setBuilding(true);
    try {
      const { task } = await api.buildShorts(episodeId, {
        duration_preset: preset,
        target_seconds: targetSeconds,
        min_seconds: minSeconds,
        max_seconds: maxSeconds,
        top_n: topN,
        use_llm: useLlm,
      });
      setBuildTask(task);
    } catch (err) {
      setActionError(toApiError(err).message);
    } finally {
      setBuilding(false);
    }
  };

  const handlePreview = async (candidate: ShortCandidate) => {
    setActionError(null);
    try {
      const { task } = await api.renderShortPreview(candidate.id);
      setRenderTask(task);
      await api.updateShort(candidate.id, {}).catch(() => undefined);
      await refreshDetail(candidate.id);
      await loadCandidates(episodeId);
    } catch (err) {
      setActionError(toApiError(err).message);
    }
  };

  const handleExport = async (candidate: ShortCandidate) => {
    setActionError(null);
    try {
      const { task } = await api.exportShort(candidate.id);
      setRenderTask(task);
      await refreshDetail(candidate.id);
    } catch (err) {
      setActionError(toApiError(err).message);
    }
  };

  const handleToggleFavorite = async (candidate: ShortCandidate) => {
    try {
      await api.updateShort(candidate.id, { favorite: !candidate.favorite });
      await loadCandidates(episodeId);
      if (selectedId === candidate.id) await refreshDetail(candidate.id);
    } catch (err) {
      setActionError(toApiError(err).message);
    }
  };

  const handleDelete = async (candidate: ShortCandidate) => {
    if (!window.confirm(`¿Eliminar "${candidate.title}"? El vídeo fuente no se toca.`)) return;
    setActionError(null);
    try {
      await api.deleteShort(candidate.id);
      if (selectedId === candidate.id) {
        setSelectedId(null);
        setDetail(null);
        detailRef.current = null;
      }
      await loadCandidates(episodeId);
    } catch (err) {
      setActionError(toApiError(err).message);
    }
  };

  const handleDownloadLlm = async () => {
    setActionError(null);
    try {
      await api.downloadLlmModel();
      setActionError(null);
    } catch (err) {
      setActionError(toApiError(err).message);
    }
  };

  const buildActive = isTaskActive(liveBuildTask);
  const renderActive = isTaskActive(liveRenderTask);
  const episode = episodes.episodes.find((item) => item.id === episodeId) ?? null;

  return (
    <section className="view">
      <header className="view__header">
        <div>
          <h2>Constructor de Shorts</h2>
          <p className="muted">
            Agrupa escenas relacionadas en momentos completos y construye clips verticales
            listos para revisar. Calidad primero: nunca se rellena un clip con material irrelevante.
          </p>
        </div>
        {llm ? (
          <div className={`llm-chip ${llm.server_ok && llm.model_installed ? "llm-chip--ok" : "llm-chip--off"}`}>
            <strong>LLM local:</strong>{" "}
            {llm.server_ok
              ? llm.model_installed
                ? `${llm.model} lista${llm.vram_sufficient ? " · VRAM OK" : " · VRAM insuficiente"}`
                : `${llm.model} no instalada`
              : "Ollama no responde (se usa la puntuación heurística)"}
            {llm.server_ok && !llm.model_installed ? (
              <button type="button" className="btn btn--ghost btn--sm" onClick={handleDownloadLlm}>
                Descargar modelo
              </button>
            ) : null}
          </div>
        ) : null}
      </header>

      {actionError ? <ErrorBanner error={actionError} onRetry={() => setActionError(null)} /> : null}

      <div className="builder-config panel">
        <div className="form-grid form-grid--wide">
          <label>
            Episodio analizado
            <select value={episodeId} onChange={(event) => setEpisodeId(event.target.value)}>
              <option value="">Selecciona un episodio…</option>
              {episodes.episodes.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.title} ({formatSecondsShort(item.duration_seconds ?? 0)})
                </option>
              ))}
            </select>
          </label>
          <label>
            Duración objetivo
            <select value={preset} onChange={(event) => setPreset(event.target.value)}>
              {PRESETS.map((option) => (
                <option key={option.id} value={option.id}>
                  {option.label}
                </option>
              ))}
            </select>
          </label>
          <label>
            Mínima ({minSeconds} s)
            <input
              type="range"
              min={10}
              max={60}
              value={minSeconds}
              onChange={(event) => setMinSeconds(Number(event.target.value))}
            />
          </label>
          <label>
            Máxima ({maxSeconds} s)
            <input
              type="range"
              min={30}
              max={180}
              value={maxSeconds}
              onChange={(event) => setMaxSeconds(Number(event.target.value))}
            />
          </label>
          <label>
            Candidatos ({topN})
            <input
              type="range"
              min={1}
              max={12}
              value={topN}
              onChange={(event) => setTopN(Number(event.target.value))}
            />
          </label>
          <label className="checkbox">
            <input
              type="checkbox"
              checked={useLlm}
              onChange={(event) => setUseLlm(event.target.checked)}
            />
            Revisar con Ollama si está disponible
          </label>
        </div>
        <div className="actions-row">
          <button
            type="button"
            className="btn btn--primary"
            onClick={handleBuild}
            disabled={!episodeId || building || buildActive}
          >
            {buildActive ? "Construyendo…" : `Construir candidatos (${targetSeconds} s)`}
          </button>
          {!episode ? null : (
            <span className="muted">
              Fuente: {episode.file_name} · {episode.width}×{episode.height}
            </span>
          )}
        </div>
        {buildActive ? (
          <div className="builder-progress">
            <ProgressBar value={liveBuildTask?.progress ?? 0} />
            <span className="muted">{liveBuildTask?.message ?? "En cola…"}</span>
          </div>
        ) : null}
        {renderActive ? (
          <div className="builder-progress">
            <ProgressBar value={liveRenderTask?.progress ?? 0} />
            <span className="muted">
              {liveRenderTask?.message ?? "Render en cola…"}{" "}
              <a href="#/tasks" className="link">ver en Tareas</a>
            </span>
          </div>
        ) : null}
      </div>

      {!episodeId ? (
        <EmptyState
          title="Selecciona un episodio"
          description="Los candidatos se construyen a partir del análisis de la Fase 3 (escenas, movimiento, semántica y diálogo)."
        />
      ) : loadingCandidates && candidates.length === 0 ? (
        <div className="center"><Spinner /></div>
      ) : candidates.length === 0 ? (
        <EmptyState
          title="Sin candidatos todavía"
          description="Configura la duración objetivo y pulsa «Construir candidatos»."
        />
      ) : (
        <div className="builder-layout">
          <div className="builder-layout__list">
            <h3 className="section-title">
              Candidatos ({candidatesTotal}) · escenas ≠ Shorts
            </h3>
            <div className="short-grid">
              {candidates.map((candidate) => (
                <ShortCandidateCard
                  key={candidate.id}
                  candidate={candidate}
                  selected={candidate.id === selectedId}
                  onSelect={(item) => setSelectedId(item.id)}
                />
              ))}
            </div>
          </div>

          {detail ? (
            <div className="builder-layout__detail">
              <div className="panel">
                <div className="detail-header">
                  <div>
                    <h3>{detail.candidate.title}</h3>
                    <span className={`badge ${shortStatusLabel(detail.candidate.status).className}`}>
                      {shortStatusLabel(detail.candidate.status).label}
                    </span>
                  </div>
                  <div className="actions-row">
                    <button
                      type="button"
                      className="btn btn--primary"
                      onClick={() => handlePreview(detail.candidate)}
                      disabled={renderActive}
                    >
                      {detail.candidate.has_preview_video ? "Regenerar vista previa" : "Generar vista previa"}
                    </button>
                    <button
                      type="button"
                      className="btn"
                      onClick={() => handleExport(detail.candidate)}
                      disabled={renderActive}
                    >
                      Exportar MP4 (1080×1920)
                    </button>
                    <button
                      type="button"
                      className="btn btn--ghost"
                      onClick={() => handleToggleFavorite(detail.candidate)}
                    >
                      {detail.candidate.favorite ? "★ Favorito" : "☆ Favorito"}
                    </button>
                    <button
                      type="button"
                      className="btn btn--danger"
                      onClick={() => handleDelete(detail.candidate)}
                    >
                      Eliminar
                    </button>
                  </div>
                </div>
                {detail.candidate.error_message ? (
                  <ErrorBanner error={detail.candidate.error_message} />
                ) : null}

                {detail.candidate.has_preview_video ? (
                  <VideoPlayer
                    src={api.getShortVideoUrl(detail.candidate.id)}
                    vttUrl={detail.subtitles?.available ? api.getShortVttUrl(detail.candidate.id) : null}
                    poster={detail.candidate.thumbnail_url}
                    title={`Vista previa · ${formatSecondsShort(detail.candidate.duration_seconds)} · 720×1280`}
                  />
                ) : (
                  <p className="muted center">
                    Genera la vista previa para reproducir el clip real (recorte 9:16 + subtítulos).
                  </p>
                )}

                <div className="detail-tabs">
                  {DETAIL_TABS.map((tab) => (
                    <button
                      key={tab.id}
                      type="button"
                      className={`tab ${detailTab === tab.id ? "tab--active" : ""}`}
                      onClick={() => setDetailTab(tab.id)}
                    >
                      {tab.label}
                    </button>
                  ))}
                </div>

                {detailTab === "breakdown" ? (
                  <ShortScoreBreakdown breakdown={detail.candidate.score_breakdown} />
                ) : null}
                {detailTab === "subtitles" ? (
                  <SubtitleStyleEditor detail={detail} onSaved={setDetail} />
                ) : null}
                {detailTab === "reframe" ? (
                  <ReframeEditor detail={detail} onSaved={setDetail} />
                ) : null}
                {detailTab === "scenes" ? (
                  <div className="scenes-cutlist">
                    <h4>Puntos de corte</h4>
                    <ul>
                      {detail.cut_points.map((point) => (
                        <li key={point.kind}>
                          <strong>{point.kind === "start" ? "Inicio" : "Fin"}:</strong>{" "}
                          {point.seconds.toFixed(2)} s (original {point.original_seconds.toFixed(2)} ·
                          confianza {Math.round(point.confidence * 100)}%) — {point.reason}
                        </li>
                      ))}
                    </ul>
                    <h4>Escenas agrupadas ({detail.scenes.length})</h4>
                    <ul className="scenes-cutlist__scenes">
                      {detail.scenes.map((scene) => (
                        <li key={scene.scene_id}>
                          #{scene.position + 1} · {formatSecondsShort(scene.start_seconds ?? 0)}–
                          {formatSecondsShort(scene.end_seconds ?? 0)} · contribución{" "}
                          {scene.contribution.toFixed(1)}
                        </li>
                      ))}
                    </ul>
                    {detail.config ? (
                      <p className="muted">
                        Objetivo: {detail.config.target_seconds} s · límites {detail.config.min_seconds}–
                        {detail.config.max_seconds} s
                      </p>
                    ) : null}
                  </div>
                ) : null}
              </div>
            </div>
          ) : (
            <div className="builder-layout__detail">
              <EmptyState
                title="Elige un candidato"
                description="Verás su desglose de puntuación, subtítulos, encuadre y el reproductor."
              />
            </div>
          )}
        </div>
      )}
    </section>
  );
}
