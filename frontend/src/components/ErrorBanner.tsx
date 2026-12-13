import { toApiError } from "../api/client";

interface ErrorBannerProps {
  /** ApiError, mensaje plano o cualquier error capturado. */
  error: unknown;
  onRetry?: () => void;
}

export function ErrorBanner({ error, onRetry }: ErrorBannerProps) {
  const apiError = toApiError(error);
  return (
    <div className="error-banner" role="alert">
      <div className="error-banner__body">
        <strong className="error-banner__title">Se produjo un error</strong>
        <span className="error-banner__message">{apiError.message}</span>
        <span className="error-banner__code">Código: {apiError.code}</span>
      </div>
      {onRetry && (
        <button type="button" className="btn btn--ghost btn--sm" onClick={onRetry}>
          Reintentar
        </button>
      )}
    </div>
  );
}
