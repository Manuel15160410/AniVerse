interface SpinnerProps {
  size?: number;
}

export function Spinner({ size = 22 }: SpinnerProps) {
  return (
    <span
      className="spinner"
      role="status"
      aria-label="Cargando"
      style={{ width: size, height: size }}
    />
  );
}
