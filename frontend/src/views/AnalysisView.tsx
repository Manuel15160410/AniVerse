import { useEffect, useMemo, useRef, useState } from "react";
import { api, toApiError } from "../api/client";
import type { Task } from "../api/types";
import { Badge } from "../components/Badge";
import { EmptyState } from "../components/EmptyState";
import { ErrorBanner } from "../components/ErrorBanner";
import { ProgressBar } from "../components/ProgressBar";
import { Spinner } from "../components/Spinner";
import { AnalysisConfigEditor } from "../components/analysis/AnalysisConfigEditor";
import { AnalysisHistory } from "../components/analysis/AnalysisHistory";
import { CandidatesPanel } from "../components/analysis/CandidatesPanel";
import { SceneCard } from "../components/analysis/SceneCard";
import { TranscriptPanel } from "../components/analysis/TranscriptPanel";
import { useEpisodes } from "../hooks/useEpisodes";
import { useAnalysisSessions } from "../hooks/useAnalysisSessions";
import { useScenes } from "../hooks/useScenes";
import { useTasks } from "../hooks/useTasks";
import { CATEGORY_IDS, CATEGORY_LABELS } from "../lib/categories";
import { formatMemoryMb, formatSecondsShort } from "../lib/format";

type LanguageChoice = "auto" | "es" | "ja";
type SceneOrder = "score_desc" | "time";
type AnalysisTab = "scenes" | "candidates" | "transcript" | "history";

const LANGUAGE_OPTIONS: ReadonlyArray<{ value: LanguageChoice; label: string }> = [
  { value: "auto", label: "Detectar automáticamente" },
  { value: "es", label: "Español" },
  { value: "ja", label: "Japonés" },
];

const ANALYSIS_TABS: ReadonlyArray<{ id: AnalysisTab; label: string }> = [
  { id: "scenes", label: "Escenas" },
  { id: "candidates", label: "Candidatos" },
  { id: "transcript", label: "Transcripción" },
  { id: "history", label: "Historial" },
];

const SCENE_PAGE_SIZE = 60;

function isTaskActive(task: Task | null | undefined): boolean {
  return !!task && (task.status === "queued" || task.status === "running");
}

export function AnalysisView() {
  const episodes = useEpisodes({ projectId: null, status: "ready", q: "", limit: 200, offset: 0 });
  const [episodeId, setEpisodeId] = useState("");
  const [language, setLanguage] = useState<LanguageChoice>("auto");

  const sessions = useAnalysisSessions(episodeId || null);
  const tasks = useTasks(50);

  const [tab, setTab] = useState<AnalysisTab>("scenes");
  const [configOpen, setConfigOpen] = useState(false);

  // ------------------------------------------------------- analizar acción
  const [postedTask, setPostedTask] = useState<Task | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [analyzeError, setAnalyzeError] = useState<string | null>(null);

  // Tarea activa en vivo: la devuelta por el POST (SSE la va actualizando)
  // o, tras recargar, cualquier tarea de análisis activa del episodio.
  const livePostedTask = postedTask
    ? tasks.tasks.find((task) => task.id === postedTask.id) ?? postedTask
    : null;
  const derivedTask = useMemo(
    () =>
      tasks.tasks.find(
        (task) =>
          task.type === "analyze_episode" && task.episode_id === episodeId && isTaskActive(task),
      ) ?? null,
    [tasks.tasks, episodeId],
  );
  const activeTask = isTaskActive(livePostedTask) ? livePostedTask : derivedTask;

  const latest = sessions.latest;
  const analysisActive = sessions.analyzing || isTaskActive(activeTask);
  const hasSessions = sessions.total > 0;

  // Cronómetro local mientras corre (cada segundo).
  const [tick, setTick] = useState(0);
  useEffect(() => {
    if (!analysisActive) return;
    const timer = window.setInterval(() => setTick((value) => value + 1), 1000);
    return () => window.clearInterval(timer);
  }, [analysisActive]);
  const elapsedSeconds = useMemo(() => {
    const startIso =
      latest?.started_at ?? latest?.created_at ?? activeTask?.started_at ?? activeTask?.created_at;
    if (!analysisActive || !startIso) return null;
    const start = new Date(startIso).getTime();
    if (Number.isNaN(start)) return null;
    return Math.max(0, (Date.now() - start) / 1000);
    // `tick` fuerza el recálculo cada segundo.
  }, [analysisActive, latest, activeTask, tick]);

  const handleAnalyze = async () => {
    if (!episodeId || analysisActive || submitting) return;
    setAnalyzeError(null);
    setSubmitting(true);
    try {
      const { task } = await api.analyzeEpisode(episodeId, { language });
      setPostedTask(task);
      sessions.reload();
    } catch (err) {
      setAnalyzeError(toApiError(err).message);
    } finally {
      setSubmitting(false);
    }
  };

  // ------------------------------------------------------------- escenas
  const [order, setOrder] = useState<SceneOrder>("score_desc");
  const [category, setCategory] = useState("");
  const [tagInput, setTagInput] = useState("");
  const [tag, setTag] = useState("");
  const [minScoreInput, setMinScoreInput] = useState("");
  const [minScore, setMinScore] = useState<number | null>(null);
  const [limit, setLimit] = useState(SCENE_PAGE_SIZE);

  useEffect(() => {
    const timer = window.setTimeout(() => setTag(tagInput.trim()), 300);
    return () => window.clearTimeout(timer);
  }, [tagInput]);
  useEffect(() => {
    const timer = window.setTimeout(() => {
      const parsed = Number(minScoreInput);
      setMinScore(minScoreInput.trim() === "" || !Number.isFinite(parsed) ? null : parsed);
    }, 300);
    return () => window.clearTimeout(timer);
  }, [minScoreInput]);

  const scenes = useScenes(
    episodeId || null,
    { order, category: category || null, tag, min_score: minScore, limit, offset: 0 },
    !!episodeId,
  );

  // Cuando la sesión más reciente termina, refresca la lista de escenas una vez.
  const previousStatusRef = useRef<string | null>(null);
  useEffect(() => {
    const status = latest?.status ?? null;
    const previous = previousStatusRef.current;
    previousStatusRef.current = status;
    if (status === "completed" && previous !== "completed") {
      scenes.reload();
    }
  }, [latest?.status, scenes.reload]);

  // Cambiar de episodio resetea filtros y pestañas.
  useEffect(() => {
    setOrder("score_desc");
    setCategory("");
    setTagInput("");
    setTag("");
    setMinScoreInput("");
    setMinScore(null);
    setLimit(SCENE_PAGE_SIZE);
    setTab("scenes");
    setPostedTask(null);
    setAnalyzeError(null);
  }, [episodeId]);

  const hasFilters = Boolean(category || tag || minScore !== null);
  const selectedEpisode = episodes.episodes.find((episode) => episode.id === episodeId) ?? null;

  const progress = analysisActive
    ? latest && (latest.status === "running" || latest.status === "queued")
      ? latest.progress
      : (activeTask?.progress ?? 0)
    : 0;
  const statusMessage = latest?.message ?? activeTask?.message ?? null;

  return (
    <section className="view">
      <header className="view__header">
        <div>
          <h1>Análisis</h1>
          <p className="view__subtitle">
            Escenas con señales multimodales (movimiento, visión, audio, diálogo) y puntuación
            explicable.
          </p>
        </div>
      </header>

      {episodes.error && <ErrorBanner error={episodes.error} onRetry={episodes.reload} />}
      {analyzeError && <ErrorBanner error={analyzeError} />}
      {sessions.error && <ErrorBanner error={sessions.error} onRetry={sessions.reload} />}

      <div className="card analysis-controls">
        <div className="form-field form-field--compact form-field--grow">
          <label htmlFor="analysis-episode">Episodio (estado listo)</label>
          <select
            id="analysis-episode"
            value={episodeId}
            onChange={(event) => setEpisodeId(event.target.value)}
            disabled={episodes.loading || episodes.episodes.length === 0}
          >
            <option value="">{episodes.loading ? "Cargando episodios…" : "Selecciona un episodio"}</option>
            {episodes.episodes.map((episode) => (
              <option key={episode.id} value={episode.id}>
                {episode.title}
              </option>
            ))}
          </select>
        </div>
        <div className="form-field form-field--compact">
          <label htmlFor="analysis-language">Idioma de transcripción</label>
          <select
            id="analysis-language"
            value={language}
            onChange={(event) => setLanguage(event.target.value as LanguageChoice)}
          >
            {LANGUAGE_OPTIONS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </div>
        <button
          type="button"
          className="btn btn--primary"
          onClick={() => void handleAnalyze()}
          disabled={!episodeId || analysisActive || submitting || episodes.loading}
        >
          {submitting ? "Encolando…" : analysisActive ? "Analizando…" : "Analizar episodio"}
        </button>
      </div>

      {episodes.loading && (
        <div className="panel__loading">
          <Spinner />
        </div>
      )}

      {analysisActive && (
        <section className="card running-panel">
          <div className="running-panel__top">
            <Badge variant="blue">{latest?.status === "queued" ? "En cola" : "En ejecución"}</Badge>
            {latest?.stage && <span className="running-panel__stage">{latest.stage}</span>}
            <span className="running-panel__timer" title="Tiempo transcurrido (cronómetro local)">
              ⏱ {formatSecondsShort(elapsedSeconds)}
            </span>
          </div>
          <ProgressBar value={progress} />
          {statusMessage && <p className="running-panel__message">{statusMessage}</p>}
          {latest?.vram_peak_mb != null && (
            <p className="running-panel__meta">VRAM pico: {formatMemoryMb(latest.vram_peak_mb)}</p>
          )}
        </section>
      )}

      {!episodes.loading && episodes.episodes.length === 0 ? (
        <EmptyState
          icon="🎬"
          title="No hay episodios listos"
          description="Importa un episodio en la Biblioteca y espera a que su estado sea «Listo» para analizarlo."
        />
      ) : !hasSessions && !sessions.loading && episodeId ? (
        <EmptyState
          icon="🧠"
          title="Este episodio aún no tiene análisis"
          description="Descarga los modelos en la pestaña Modelos y analiza un episodio para ver escenas aquí"
        />
      ) : hasSessions || sessions.loading ? (
        <>
          <AnalysisConfigEditor open={configOpen} onToggle={() => setConfigOpen((value) => !value)} />

          <div className="subtabs" role="tablist" aria-label="Secciones de análisis">
            {ANALYSIS_TABS.map((item) => (
              <button
                key={item.id}
                type="button"
                role="tab"
                aria-selected={tab === item.id}
                className={`subtab ${tab === item.id ? "subtab--active" : ""}`}
                onClick={() => setTab(item.id)}
              >
                {item.label}
              </button>
            ))}
          </div>

          {tab === "scenes" && (
            <>
              <div className="card filters">
                <div className="form-field form-field--compact">
                  <label htmlFor="scenes-order">Orden</label>
                  <select
                    id="scenes-order"
                    value={order}
                    onChange={(event) => setOrder(event.target.value as SceneOrder)}
                  >
                    <option value="score_desc">Por puntuación</option>
                    <option value="time">Por tiempo</option>
                  </select>
                </div>
                <div className="form-field form-field--compact">
                  <label htmlFor="scenes-category">Categoría</label>
                  <select
                    id="scenes-category"
                    value={category}
                    onChange={(event) => setCategory(event.target.value)}
                  >
                    <option value="">Todas las categorías</option>
                    {CATEGORY_IDS.map((id) => (
                      <option key={id} value={id}>
                        {CATEGORY_LABELS[id]}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="form-field form-field--compact">
                  <label htmlFor="scenes-tag">Etiqueta (WD14)</label>
                  <input
                    id="scenes-tag"
                    type="text"
                    value={tagInput}
                    onChange={(event) => setTagInput(event.target.value)}
                    placeholder="Ej.: explosion, magic…"
                  />
                </div>
                <div className="form-field form-field--compact">
                  <label htmlFor="scenes-min-score">Puntuación mínima</label>
                  <input
                    id="scenes-min-score"
                    type="number"
                    min={0}
                    max={100}
                    step={1}
                    value={minScoreInput}
                    onChange={(event) => setMinScoreInput(event.target.value)}
                    placeholder="0"
                  />
                </div>
                {hasFilters && (
                  <button
                    type="button"
                    className="btn btn--ghost"
                    onClick={() => {
                      setCategory("");
                      setTagInput("");
                      setTag("");
                      setMinScoreInput("");
                      setMinScore(null);
                    }}
                  >
                    Limpiar filtros
                  </button>
                )}
              </div>

              {scenes.error ? (
                <ErrorBanner error={scenes.error} onRetry={scenes.reload} />
              ) : scenes.loading ? (
                <div className="panel__loading">
                  <Spinner />
                </div>
              ) : scenes.scenes.length === 0 ? (
                <EmptyState
                  icon="🎞️"
                  title="Sin escenas que coincidan"
                  description="Ninguna escena cumple los filtros aplicados. Prueba a bajar la puntuación mínima o limpiar los filtros."
                  action={
                    hasFilters ? (
                      <button
                        type="button"
                        className="btn btn--ghost"
                        onClick={() => {
                          setCategory("");
                          setTagInput("");
                          setTag("");
                          setMinScoreInput("");
                          setMinScore(null);
                        }}
                      >
                        Limpiar filtros
                      </button>
                    ) : undefined
                  }
                />
              ) : (
                <>
                  <p className="scenes-count">
                    {scenes.scenes.length} de {scenes.total} escena(s)
                    {selectedEpisode ? ` · ${selectedEpisode.title}` : ""}
                  </p>
                  <div className="scenes-grid">
                    {scenes.scenes.map((scene) => (
                      <SceneCard key={scene.id} scene={scene} onUpdated={scenes.replaceScene} />
                    ))}
                  </div>
                  {scenes.scenes.length < scenes.total && (
                    <div className="load-more">
                      <button
                        type="button"
                        className="btn btn--ghost"
                        onClick={() => setLimit((value) => value + SCENE_PAGE_SIZE)}
                      >
                        Mostrar más ({scenes.total - scenes.scenes.length} restantes)
                      </button>
                    </div>
                  )}
                </>
              )}
            </>
          )}

          {tab === "candidates" && <CandidatesPanel episodeId={episodeId || null} enabled={hasSessions} />}

          {tab === "transcript" && (
            <TranscriptPanel episodeId={episodeId || null} enabled={hasSessions} />
          )}

          {tab === "history" && (
            <AnalysisHistory sessions={sessions.sessions} loading={sessions.loading} />
          )}
        </>
      ) : null}
    </section>
  );
}
