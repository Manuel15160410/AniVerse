export type TabId =
  | "dashboard"
  | "projects"
  | "library"
  | "analysis"
  | "shorts-builder"
  | "my-shorts"
  | "tasks"
  | "models";

const TABS: ReadonlyArray<{ id: TabId; label: string }> = [
  { id: "dashboard", label: "Inicio" },
  { id: "projects", label: "Proyectos" },
  { id: "library", label: "Biblioteca" },
  { id: "analysis", label: "Análisis" },
  { id: "shorts-builder", label: "Constructor de Shorts" },
  { id: "my-shorts", label: "Mis Shorts" },
  { id: "tasks", label: "Tareas" },
  { id: "models", label: "Modelos" },
];

interface TopBarProps {
  active: TabId;
  onChange: (tab: TabId) => void;
  connected: boolean | null;
  onOpenSettings: () => void;
}

function ConnectionIndicator({ connected }: { connected: boolean | null }) {
  const stateClass =
    connected === null ? "conn-dot--unknown" : connected ? "conn-dot--ok" : "conn-dot--down";
  const label =
    connected === null ? "Conectando…" : connected ? "Conectado" : "Sin conexión";
  return (
    <div className="connection" title={`Estado del backend: ${label}`}>
      <span className={`conn-dot ${stateClass}`} aria-hidden="true" />
      <span className="connection__label">{label}</span>
    </div>
  );
}

export function TopBar({ active, onChange, connected, onOpenSettings }: TopBarProps) {
  return (
    <header className="topbar">
      <div className="topbar__brand">
        <svg className="brand-mark" viewBox="0 0 32 32" width="28" height="28" aria-hidden="true">
          <defs>
            <linearGradient id="brand-gradient" x1="0" y1="0" x2="1" y2="1">
              <stop offset="0%" stopColor="#3B82F6" />
              <stop offset="100%" stopColor="#8B5CF6" />
            </linearGradient>
          </defs>
          <rect width="32" height="32" rx="9" fill="url(#brand-gradient)" />
          <path d="M12.5 9.5 23 16l-10.5 6.5z" fill="#fff" />
        </svg>
        <span className="brand-name">AniVerse</span>
        <span className="brand-sub">Shorts Generator</span>
      </div>
      <nav className="topbar__tabs" aria-label="Secciones">
        {TABS.map((tab) => (
          <button
            key={tab.id}
            type="button"
            className={`tab ${active === tab.id ? "tab--active" : ""}`}
            onClick={() => onChange(tab.id)}
            aria-current={active === tab.id ? "page" : undefined}
          >
            {tab.label}
          </button>
        ))}
      </nav>
      <div className="topbar__actions">
        <ConnectionIndicator connected={connected} />
        <button type="button" className="btn btn--ghost btn--sm" onClick={onOpenSettings}>
          Ajustes
        </button>
      </div>
    </header>
  );
}
