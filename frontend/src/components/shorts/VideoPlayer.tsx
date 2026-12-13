import { useCallback, useEffect, useRef, useState } from "react";

/** Formatea segundos como m:ss (o h:mm:ss). */
function formatTime(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return "0:00";
  const total = Math.floor(seconds);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  const mm = h > 0 ? String(m).padStart(2, "0") : String(m);
  return `${h > 0 ? `${h}:` : ""}${mm}:${String(s).padStart(2, "0")}`;
}

export interface VideoPlayerProps {
  src: string;
  /** Pista VTT generada localmente (subtítulos suaves, conmutables). */
  vttUrl?: string | null;
  poster?: string | null;
  /** Título visible sobre el reproductor (opcional). */
  title?: string | null;
  autoPlay?: boolean;
}

/**
 * Reproductor REAL de vídeo (elemento <video>) con controles propios:
 * reproducir/pausar/reanudar, reiniciar, volumen, silencio, ±5/±10 s,
 * barra de progreso, tiempo actual/duración, repetición y subtítulos VTT.
 * El encuadre vertical se muestra tal cual se renderizó (9:16).
 */
export function VideoPlayer({ src, vttUrl, poster, title, autoPlay = false }: VideoPlayerProps) {
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const [playing, setPlaying] = useState(false);
  const [currentTime, setCurrentTime] = useState(0);
  const [duration, setDuration] = useState(0);
  const [volume, setVolume] = useState(1);
  const [muted, setMuted] = useState(false);
  const [loop, setLoop] = useState(false);
  const [subtitlesOn, setSubtitlesOn] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Reinicio limpio al cambiar de fuente.
  useEffect(() => {
    setError(null);
    setCurrentTime(0);
    setDuration(0);
    setPlaying(false);
  }, [src]);

  const togglePlay = useCallback(() => {
    const video = videoRef.current;
    if (!video) return;
    if (video.paused || video.ended) {
      void video.play().catch(() => setError("El navegador no pudo reproducir el vídeo."));
    } else {
      video.pause();
    }
  }, []);

  const restart = useCallback(() => {
    const video = videoRef.current;
    if (!video) return;
    video.currentTime = 0;
    void video.play().catch(() => undefined);
  }, []);

  const seekBy = useCallback((delta: number) => {
    const video = videoRef.current;
    if (!video) return;
    video.currentTime = Math.max(0, Math.min(video.duration || 0, video.currentTime + delta));
  }, []);

  const handleSeek = useCallback((value: number) => {
    const video = videoRef.current;
    if (!video) return;
    video.currentTime = value;
    setCurrentTime(value);
  }, []);

  const applyVolume = useCallback((value: number) => {
    const video = videoRef.current;
    if (!video) return;
    video.volume = value;
    video.muted = value === 0;
    setVolume(value);
    setMuted(value === 0);
  }, []);

  const toggleMute = useCallback(() => {
    const video = videoRef.current;
    if (!video) return;
    video.muted = !video.muted;
    setMuted(video.muted);
  }, []);

  const toggleLoop = useCallback(() => {
    const video = videoRef.current;
    if (!video) return;
    video.loop = !video.loop;
    setLoop(video.loop);
  }, []);

  const toggleSubtitles = useCallback(() => {
    const video = videoRef.current;
    if (!video) return;
    const next = !subtitlesOn;
    setSubtitlesOn(next);
    const track = video.textTracks[0];
    if (track) track.mode = next ? "showing" : "hidden";
  }, [subtitlesOn]);

  // Atajos de teclado (espacio, flechas).
  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      if (target && ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName)) return;
      if (event.code === "Space") {
        event.preventDefault();
        togglePlay();
      } else if (event.code === "ArrowLeft") {
        seekBy(event.shiftKey ? -10 : -5);
      } else if (event.code === "ArrowRight") {
        seekBy(event.shiftKey ? 10 : 5);
      } else if (event.code === "KeyM") {
        toggleMute();
      } else if (event.code === "KeyR") {
        restart();
      }
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [togglePlay, seekBy, toggleMute, restart]);

  return (
    <div className="player">
      {title ? <div className="player__title">{title}</div> : null}
      <div className="player__stage">
        <video
          ref={videoRef}
          src={src}
          poster={poster ?? undefined}
          controls={false}
          autoPlay={autoPlay}
          playsInline
          preload="metadata"
          className="player__video"
          onClick={togglePlay}
          onPlay={() => setPlaying(true)}
          onPause={() => setPlaying(false)}
          onEnded={() => setPlaying(false)}
          onTimeUpdate={(event) => setCurrentTime(event.currentTarget.currentTime)}
          onLoadedMetadata={(event) => setDuration(event.currentTarget.duration || 0)}
          onError={() =>
            setError(
              "No se pudo cargar el vídeo. Genera la vista previa o comprueba que el archivo existe.",
            )
          }
        >
          {vttUrl ? (
            <track kind="subtitles" src={vttUrl} srcLang="orig" label="Subtítulos locales" default />
          ) : null}
        </video>
        {error ? <div className="player__error">{error}</div> : null}
        {!playing && !error ? (
          <button type="button" className="player__bigplay" onClick={togglePlay} aria-label="Reproducir">
            ▶
          </button>
        ) : null}
      </div>

      <div className="player__controls">
        <div className="player__seekrow">
          <input
            type="range"
            className="player__seek"
            min={0}
            max={duration || 0}
            step={0.05}
            value={Math.min(currentTime, duration || 0)}
            onChange={(event) => handleSeek(Number(event.target.value))}
            aria-label="Barra de progreso"
            disabled={duration === 0}
          />
          <span className="player__time">
            {formatTime(currentTime)} / {formatTime(duration)}
          </span>
        </div>
        <div className="player__buttons">
          <button type="button" className="btn btn--ghost btn--sm" onClick={togglePlay}>
            {playing ? "⏸ Pausar" : "▶ Reproducir"}
          </button>
          <button type="button" className="btn btn--ghost btn--sm" onClick={restart} title="Reiniciar desde el principio (R)">
            ⟲ Reiniciar
          </button>
          <button type="button" className="btn btn--ghost btn--sm" onClick={() => seekBy(-10)} title="Retroceder 10 s">
            −10 s
          </button>
          <button type="button" className="btn btn--ghost btn--sm" onClick={() => seekBy(-5)} title="Retroceder 5 s">
            −5 s
          </button>
          <button type="button" className="btn btn--ghost btn--sm" onClick={() => seekBy(5)} title="Avanzar 5 s">
            +5 s
          </button>
          <button type="button" className="btn btn--ghost btn--sm" onClick={() => seekBy(10)} title="Avanzar 10 s">
            +10 s
          </button>
          <div className="player__volume">
            <button type="button" className="btn btn--ghost btn--sm" onClick={toggleMute} title="Silenciar (M)">
              {muted ? "🔇" : "🔊"}
            </button>
            <input
              type="range"
              min={0}
              max={1}
              step={0.05}
              value={muted ? 0 : volume}
              onChange={(event) => applyVolume(Number(event.target.value))}
              aria-label="Volumen"
            />
          </div>
          <span className="player__spacer" />
          <button
            type="button"
            className={`btn btn--sm ${loop ? "btn--primary" : "btn--ghost"}`}
            onClick={toggleLoop}
            title="Repetir el clip"
          >
            ⟳ Repetir
          </button>
          {vttUrl ? (
            <button
              type="button"
              className={`btn btn--sm ${subtitlesOn ? "btn--primary" : "btn--ghost"}`}
              onClick={toggleSubtitles}
              title="Mostrar u ocultar los subtítulos locales"
            >
              💬 Subtítulos
            </button>
          ) : null}
        </div>
      </div>
    </div>
  );
}
