import { useEffect, useState } from "react";
import { getApiBase, setApiBase, subscribeApiBase } from "../api/client";

/** Base URL actual de la API, sincronizada con el modal de Ajustes. */
export function useApiBase() {
  const [apiBase, setApiBaseState] = useState<string>(getApiBase);

  useEffect(() => subscribeApiBase(setApiBaseState), []);

  return { apiBase, setApiBase };
}
