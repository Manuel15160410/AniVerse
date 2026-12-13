import { useState } from "react";
import { SettingsModal } from "./components/SettingsModal";
import { TopBar, type TabId } from "./components/TopBar";
import { useHealth } from "./hooks/useHealth";
import { AnalysisView } from "./views/AnalysisView";
import { Dashboard } from "./views/Dashboard";
import { Library } from "./views/Library";
import { ModelsView } from "./views/ModelsView";
import { MyShortsView } from "./views/MyShortsView";
import { Projects } from "./views/Projects";
import { ShortsBuilderView } from "./views/ShortsBuilderView";
import { Tasks } from "./views/Tasks";

export default function App() {
  const [tab, setTab] = useState<TabId>("dashboard");
  const [settingsOpen, setSettingsOpen] = useState(false);
  const connected = useHealth();

  return (
    <div className="app">
      <TopBar
        active={tab}
        onChange={setTab}
        connected={connected}
        onOpenSettings={() => setSettingsOpen(true)}
      />
      <main className="main">
        {tab === "dashboard" && <Dashboard />}
        {tab === "library" && <Library />}
        {tab === "projects" && <Projects />}
        {tab === "tasks" && <Tasks />}
        {tab === "analysis" && <AnalysisView />}
        {tab === "models" && <ModelsView />}
        {tab === "shorts-builder" && <ShortsBuilderView />}
        {tab === "my-shorts" && <MyShortsView />}
      </main>
      {settingsOpen && <SettingsModal onClose={() => setSettingsOpen(false)} />}
    </div>
  );
}
