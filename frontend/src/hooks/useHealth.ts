import { useEffect, useState } from "react";
import { api } from "../api/client";
import { useApiBase } from "./useApiBase";

/** Indicador de conexión: comprueba GET /api/health de forma periódica. */
export function useHealth(intervalMs = 10000): boolean | null {
  const { apiBase } = useApiBase();
  const [connected, setConnected] = useState<boolean | null>(null);

  useEffect(() => {
    let cancelled = false;
    let timer: number | undefined;

    const check = async () => {
      try {
        await api.getHealth();
        if (!cancelled) setConnected(true);
      } catch {
        if (!cancelled) setConnected(false);
      } finally {
        if (!cancelled) timer = window.setTimeout(check, intervalMs);
      }
    };

    setConnected(null);
    void check();

    return () => {
      cancelled = true;
      if (timer !== undefined) window.clearTimeout(timer);
    };
  }, [apiBase, intervalMs]);

  return connected;
}
