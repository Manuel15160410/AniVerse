import { useCallback, useEffect, useMemo, useState } from "react";
import { api, toApiError } from "../api/client";
import type { ShortCandidate, ShortDetail, Task } from "../api/types";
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

type LibraryTab = "breakdown" | "subtitles" | "reframe";

const STATUS_FILTERS: ReadonlyArray<{ id: string; label: string }> = [
  { id: "", label: "Todos" },
  { id: "candidate", label: "Candidatos" },
  { id: "preview_pending", label: "Vista previa pendiente" },
  { id: "preview_ready", label: "Vista previa lista" },
  { id: "ready_to_export", label: "Listos para exportar" },
  { id: "error", label: "Con error" },
];

const LIBRARY_TABS: ReadonlyArray<{ id: LibraryTab; label: string }> = [
  { id: "breakdown", label: "Puntuación" },
  { id: "subtitles", label: "Subtítulos" },
  { id: "reframe", label: "Encuadre 9:16" },
];

function isTaskActive(task: Task | null | undefined): boolean {
  return !!task && (task.status === "queued" || task.status === "running");
}

/** Biblioteca permanente «Mis Shorts»: persiste en SQLite entre reinicios. */
export function MyShortsView() {
  const [status, setStatus] = useState("");
  const [favoritesOnly, setFavoritesOnly] = useState(false);
  const [order, setOrder] = useState<"score_desc" | "recent" | "time">("recent");
  const [items, setItems] = useState<ShortCandidate[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<ShortDetail | null>(null);
  const [tab, setTab] = useState<LibraryTab>("breakdown");
  const [renderTask, setRenderTask] = useState<Task | null>(null);

  const episodes = useEpisodes({ projectId: null, status: "ready", q: "", limit: 200, offset: 0 });
  const tasks = useTasks(80);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const page = await api.listShorts({
        status: status || null,
        favorite: favoritesOnly ? true : null,
        order,
        limit: 60,
      });
      setItems(page.items);
      setTotal(page.total);
    } catch (err) {
      setError(toApiError(err).message);
    } finally {
      setLoading(false);
    }
  }, [status, favoritesOnly, order]);

  useEffect(() => {
    void load();
  }, [load]);

  const refreshDetail = useCallback(async (id: string) => {
    try {
      const fresh = await api.getShort(id);
      setDetail(fresh);
    } catch (err) {
      setError(toApiError(err).message);
    }
  }, []);

  useEffect(() => {
    if (!selectedId) {
      setDetail(null);
      return;
    }
    void refreshDetail(selectedId);
  }, [selectedId, refreshDetail]);

  const liveRenderTask = useMemo(() => {
    if (!renderTask) return null;
    return tasks.tasks.find((task) => task.id === renderTask.id) ?? renderTask;
  }, [renderTask, tasks.tasks]);

  useEffect(() => {
    const statusNow = liveRenderTask?.status ?? null;
    if (statusNow === "completed" && selectedId) {
      void refreshDetail(selectedId);
      void load();
    }
  }, [liveRenderTask?.status, selectedId, refreshDetail, load]);

  const episodeTitle = useCallback(
    (episodeId: string) =>
      episodes.episodes.find((item) => item.id === episodeId)?.title ?? "Episodio",
    [episodes.episodes],
  );

  const handlePreview = async (candidate: ShortCandidate) => {
    setError(null);
    try {
      const { task } = await api.renderShortPreview(candidate.id);
      setRenderTask(task);
      await refreshDetail(candidate.id);
      await load();
    } catch (err) {
      setError(toApiError(err).message);
    }
  };

  const handleExport = async (candidate: ShortCandidate) => {
    setError(null);
    try {
      const { task } = await api.exportShort(candidate.id);
      setRenderTask(task);
      await refreshDetail(candidate.id);
    } catch (err) {
      setError(toApiError(err).message);
    }
  };

  const handleToggleFavorite = async (candidate: ShortCandidate) => {
    try {
      await api.updateShort(candidate.id, { favorite: !candidate.favorite });
      await load();
      if (selectedId === candidate.id) await refreshDetail(candidate.id);
    } catch (err) {
      setError(toApiError(err).message);
    }
  };

  const handleDelete = async (candidate: ShortCandidate) => {
    if (!window.confirm(`¿Eliminar "${candidate.title}" de Mis Shorts? El episodio original no se toca.`)) return;
    try {
      await api.deleteShort(candidate.id);
      if (selectedId === candidate.id) setSelectedId(null);
      await load();
    } catch (err) {
      setError(toApiError(err).message);
    }
  };

  const changeDuration = async (candidate: ShortCandidate, target: number) => {
    try {
      await api.updateShort(candidate.id, {
        target_seconds: target,
        min_seconds: Math.min(15, Math.max(5, Math.round(target / 4))),
        max_seconds: Math.min(240, Math.round(target * 1.5)),
      });
      await refreshDetail(candidate.id);
      await load();
    } catch (err) {
      setError(toApiError(err).message);
    }
  };

  const renderActive = isTaskActive(liveRenderTask);

  return (
    <section className="view">
      <header className="view__header">
        <div>
          <h2>Mis Shorts</h2>
          <p className="muted">
            Biblioteca independiente de los episodios: se conserva tras reiniciar AniVerse.
            El vídeo fuente nunca se elimina al borrar un Short.
          </p>
        </div>
        <div className="actions-row">
          <select value={order} onChange={(event) => setOrder(event.target.value as typeof order)}>
            <option value="recent">Más recientes</option>
            <option value="score_desc">Mejor puntuación</option>
            <option value="time">Orden temporal</option>
          </select>
          <label className="checkbox">
            <input
              type="checkbox"
              checked={favoritesOnly}
              onChange={(event) => setFavoritesOnly(event.target.checked)}
            />
            Solo favoritos
          </label>
        </div>
      </header>

      {error ? <ErrorBanner error={error} onRetry={() => setError(null)} /> : null}
      {renderActive && liveRenderTask ? (
        <div className="builder-progress">
          <ProgressBar value={liveRenderTask.progress} />
          <span className="muted">{liveRenderTask.message ?? "Render en cola…"}</span>
        </div>
      ) : null}

      <div className="filter-row">
        {STATUS_FILTERS.map((filter) => (
          <button
            key={filter.id}
            type="button"
            className={`chip-btn ${status === filter.id ? "chip-btn--active" : ""}`}
            onClick={() => setStatus(filter.id)}
          >
            {filter.label}
          </button>
        ))}
      </div>

      {loading && items.length === 0 ? (
        <div className="center"><Spinner /></div>
      ) : items.length === 0 ? (
        <EmptyState
          title="Todavía no hay Shorts guardados"
          description="Construye candidatos desde el Constructor de Shorts: aparecerán aquí automáticamente."
        />
      ) : (
        <div className="builder-layout">
          <div className="builder-layout__list">
            <h3 className="section-title">Guardados ({total})</h3>
            <div className="short-grid">
              {items.map((candidate) => (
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
                    <span className="muted detail-header__origin">
                      de «{episodeTitle(detail.candidate.episode_id)}»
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
                      Exportar MP4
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
                    title={`Vista previa · ${formatSecondsShort(detail.candidate.duration_seconds)}`}
                  />
                ) : (
                  <p className="muted center">
                    Este Short no tiene vista previa generada todavía.
                  </p>
                )}

                <div className="detail-header detail-header--secondary">
                  <span className="muted">Cambiar duración:</span>
                  {[30, 45, 60, 75, 90].map((seconds) => (
                    <button
                      key={seconds}
                      type="button"
                      className={`btn btn--sm ${detail.config?.target_seconds === seconds ? "btn--primary" : "btn--ghost"}`}
                      onClick={() => changeDuration(detail.candidate, seconds)}
                    >
                      {seconds} s
                    </button>
                  ))}
                </div>

                <div className="detail-tabs">
                  {LIBRARY_TABS.map((libraryTab) => (
                    <button
                      key={libraryTab.id}
                      type="button"
                      className={`tab ${tab === libraryTab.id ? "tab--active" : ""}`}
                      onClick={() => setTab(libraryTab.id)}
                    >
                      {libraryTab.label}
                    </button>
                  ))}
                </div>

                {tab === "breakdown" ? (
                  <ShortScoreBreakdown breakdown={detail.candidate.score_breakdown} />
                ) : null}
                {tab === "subtitles" ? (
                  <SubtitleStyleEditor detail={detail} onSaved={setDetail} />
                ) : null}
                {tab === "reframe" ? <ReframeEditor detail={detail} onSaved={setDetail} /> : null}

                {detail.exports.length > 0 ? (
                  <div className="exports-history">
                    <h4>Historial de exportaciones</h4>
                    <ul>
                      {detail.exports.map((item) => (
                        <li key={item.id}>
                          {new Date(item.created_at).toLocaleString()} · {item.width}×{item.height} ·{" "}
                          {((item.size_bytes ?? 0) / 1e6).toFixed(1)} MB · {item.status}
                        </li>
                      ))}
                    </ul>
                  </div>
                ) : null}
              </div>
            </div>
          ) : (
            <div className="builder-layout__detail">
              <EmptyState
                title="Elige un Short"
                description="Reprodúcelo, cambia su duración, subtítulos o encuadre antes de exportar."
              />
            </div>
          )}
        </div>
      )}
    </section>
  );
}
