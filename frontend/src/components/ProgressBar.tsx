interface ProgressBarProps {
  /** Progreso real en porcentaje (0-100). */
  value: number;
  showLabel?: boolean;
}

export function ProgressBar({ value, showLabel = true }: ProgressBarProps) {
  const clamped = Math.max(0, Math.min(100, Number.isFinite(value) ? value : 0));
  const pct = Math.round(clamped);
  return (
    <div
      className="progress"
      role="progressbar"
      aria-valuenow={pct}
      aria-valuemin={0}
      aria-valuemax={100}
    >
      <div className="progress__track">
        <div className="progress__fill" style={{ width: `${clamped}%` }} />
      </div>
      {showLabel && <span className="progress__label">{pct}%</span>}
    </div>
  );
}
