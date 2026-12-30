import React, { useEffect, useState } from "react";
import { Cpu, Settings } from "lucide-react";
import { api } from "./api/client";
import { SettingsModal } from "./components/SettingsModal";
import { ProjectListPage } from "./pages/ProjectListPage";
import { WorkbenchPage } from "./pages/WorkbenchPage";
import type { HealthInfo } from "./types/ir";

export const App: React.FC = () => {
  const [activeProjectId, setActiveProjectId] = useState<string | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [health, setHealth] = useState<HealthInfo | null>(null);

  useEffect(() => {
    api
      .health()
      .then(setHealth)
      .catch(() => {});
  }, []);

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="topbar-brand" onClick={() => setActiveProjectId(null)}>
          <span className="brand-pill">ReCastPDF</span>
          <span>扫描版标准与文档高清矢量重铸工作台</span>
        </div>

        <div className="topbar-right">
          {health && (
            <span className={`gpu-badge ${health.gpu.cuda_available ? "" : "cpu"}`}>
              <Cpu size={13} />
              {health.gpu.cuda_available ? `${health.gpu.gpu_name} · CUDA 就绪` : "CPU 模式"}
            </span>
          )}
          <button className="btn btn-sm btn-dark" onClick={() => setSettingsOpen(true)}>
            <Settings size={14} /> 引擎 / 云端 API 设置
          </button>
        </div>
      </header>

      {activeProjectId ? (
        <WorkbenchPage projectId={activeProjectId} onBack={() => setActiveProjectId(null)} />
      ) : (
        <ProjectListPage onOpenProject={(id) => setActiveProjectId(id)} />
      )}

      <SettingsModal open={settingsOpen} onClose={() => setSettingsOpen(false)} />
    </div>
  );
};

export default App;
