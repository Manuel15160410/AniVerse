import { useState } from "react";
import { api } from "../../api/client";
import type { ShortDetail } from "../../api/types";
import { formatSecondsShort } from "../../lib/format";
import { CueEditor, MontageEditor, PublishPanel } from "./ClipEditor";
import { ReframeEditor, SubtitleStyleEditor } from "./ShortEditors";
import { ShortScoreBreakdown } from "./ShortScoreBreakdown";
import { VideoPlayer } from "./VideoPlayer";

type WorkspaceTab = "montage" | "subtitles" | "reframe" | "publish" | "breakdown" | "scenes";

const TABS: ReadonlyArray<{ id: WorkspaceTab; label: string }> = [
  { id: "montage", label: "Montaje" },
  { id: "subtitles", label: "Subtítulos" },
  { id: "reframe", label: "Encuadre 9:16" },
  { id: "publish", label: "YouTube" },
  { id: "breakdown", label: "Puntuación" },
  { id: "scenes", label: "Escenas y cortes" },
];

/** Reproductor y editor de un Short (Constructor y Mis Shorts). */
export function ShortWorkspace({
  detail,
  onSaved,
}: {
  detail: ShortDetail;
  onSaved: (detail: ShortDetail) => void;
}) {
  const [tab, setTab] = useState<WorkspaceTab>("montage");
  const { candidate } = detail;

  // Se muestra lo más reciente: la vista previa o el archivo exportado.
  const showExport =
    candidate.has_export_video &&
    (!candidate.has_preview_video || candidate.export_version > candidate.preview_version);
  const hasVideo = candidate.has_preview_video || candidate.has_export_video;
  const outdated = showExport ? candidate.export_outdated : candidate.preview_outdated;
  const burnedIn = Boolean(detail.subtitles?.enabled && detail.subtitles.burned_in);

  // Al guardar se remonta el editor con los valores que confirma el backend.
  const editorKey = JSON.stringify([
    candidate.start_seconds, candidate.end_seconds, candidate.title, detail.edit, detail.config?.fps,
  ]);
  const cuesKey = JSON.stringify(detail.subtitles?.cues ?? []);

  return (
    <>
      {hasVideo ? (
        <>
          {outdated ? (
            <p className="notice" role="status">
              Hay cambios sin renderizar: genera de nuevo la vista previa o exporta para verlos.
            </p>
          ) : null}
          <VideoPlayer
            src={api.getShortVideoUrl(
              candidate.id,
              showExport ? "export" : "preview",
              showExport ? candidate.export_version : candidate.preview_version,
            )}
            vttUrl={detail.subtitles?.available && !burnedIn ? api.getShortVttUrl(candidate.id) : null}
            poster={api.mediaUrl(candidate.thumbnail_url)}
            title={`${showExport ? "Exportado · 1080×1920" : "Vista previa · 720×1280"} · ${formatSecondsShort(
              candidate.duration_seconds / detail.edit.speed,
            )}`}
          />
        </>
      ) : (
        <p className="muted center">
          Genera la vista previa para reproducir el clip real (recorte 9:16 + subtítulos).
        </p>
      )}

      <div className="detail-tabs">
        {TABS.map((item) => (
          <button
            key={item.id}
            type="button"
            className={`tab ${tab === item.id ? "tab--active" : ""}`}
            onClick={() => setTab(item.id)}
          >
            {item.label}
          </button>
        ))}
      </div>

      {tab === "montage" ? <MontageEditor key={editorKey} detail={detail} onSaved={onSaved} /> : null}
      {tab === "subtitles" ? (
        <>
          <CueEditor key={cuesKey} detail={detail} onSaved={onSaved} />
          <SubtitleStyleEditor detail={detail} onSaved={onSaved} />
        </>
      ) : null}
      {tab === "reframe" ? <ReframeEditor detail={detail} onSaved={onSaved} /> : null}
      {tab === "publish" ? <PublishPanel detail={detail} /> : null}
      {tab === "breakdown" ? <ShortScoreBreakdown breakdown={candidate.score_breakdown} /> : null}
      {tab === "scenes" ? (
        <div className="scenes-cutlist">
          <h4>Puntos de corte elegidos por el análisis</h4>
          <ul>
            {detail.cut_points.map((point) => (
              <li key={point.kind}>
                <strong>{point.kind === "start" ? "Inicio" : "Fin"}:</strong> {point.seconds.toFixed(2)} s
                (confianza {Math.round(point.confidence * 100)}%) — {point.reason}
              </li>
            ))}
          </ul>
          <h4>Escenas agrupadas ({detail.scenes.length})</h4>
          <ul className="scenes-cutlist__scenes">
            {detail.scenes.map((scene) => (
              <li key={scene.scene_id}>
                #{scene.position + 1} · {formatSecondsShort(scene.start_seconds ?? 0)}–
                {formatSecondsShort(scene.end_seconds ?? 0)} · contribución {scene.contribution.toFixed(1)}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </>
  );
}
