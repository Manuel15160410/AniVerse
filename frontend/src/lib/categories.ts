/** Mapa de categorías semánticas (ids del backend → etiqueta en español). */
export const CATEGORY_LABELS: Readonly<Record<string, string>> = {
  fight: "Pelea",
  action: "Acción intensa",
  transformation: "Transformación",
  power_up: "Aumento de poder",
  special_attack: "Ataque especial",
  explosion: "Explosión",
  chase: "Persecución",
  drama: "Dramático",
  emotional: "Emocional",
  reveal: "Revelación",
  tension: "Tensión",
  visual_impact: "Visualmente impactante",
  no_dialogue_impact: "Impacto sin diálogo",
  comedy: "Comedia",
};

/** Ids de categoría en orden estable (para el selector de filtros). */
export const CATEGORY_IDS: ReadonlyArray<string> = Object.keys(CATEGORY_LABELS);

export function categoryLabel(id: string | null | undefined): string {
  if (!id) return "—";
  return CATEGORY_LABELS[id] ?? id;
}

/** Etiquetas legibles de los detectores de cortes. */
export const DETECTOR_LABELS: Readonly<Record<string, string>> = {
  transnetv2: "TransNetV2",
  pyscenedetect: "PySceneDetect",
};

export function detectorLabel(detector: string | null | undefined): string {
  if (!detector) return "—";
  return DETECTOR_LABELS[detector] ?? detector;
}

/** Etiquetas legibles de las señales de la puntuación. */
export const SIGNAL_LABELS: Readonly<Record<string, string>> = {
  motion: "Movimiento visual",
  wd14_action: "Acción (WD14)",
  semantic: "Semántica (SigLIP)",
  audio: "Energía de audio",
  dialog: "Diálogo",
  duration: "Duración útil",
};

export function signalLabel(id: string, provided?: string | null): string {
  if (provided && provided.trim()) return provided;
  return SIGNAL_LABELS[id] ?? id;
}

/** Orden de las señales en la tabla "¿Por qué esta puntuación?". */
export const SIGNAL_ORDER: ReadonlyArray<string> = [
  "motion",
  "wd14_action",
  "semantic",
  "audio",
  "dialog",
  "duration",
];
