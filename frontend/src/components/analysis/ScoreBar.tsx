import { formatScore } from "../../lib/format";

interface ScoreBarProps {
  /** Puntuación 0-100. */
  value: number;
  label?: string;
}

/** Barra de puntuación 0-100 con el gradiente azul→morado del tema. */
export function ScoreBar({ value, label }: ScoreBarProps) {
  const clamped = Math.max(0, Math.min(100, Number.isFinite(value) ? value : 0));
  return (
    <div className="score-bar" title={label ?? "Puntuación de interés relativo (0-100)"}>
      <div className="score-bar__track">
        <div className="score-bar__fill" style={{ width: `${clamped}%` }} />
      </div>
      <span className="score-bar__value">{formatScore(clamped)}</span>
    </div>
  );
}
