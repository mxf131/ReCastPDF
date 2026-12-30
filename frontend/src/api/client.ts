import type {
  BBox,
  BlockType,
  CloudPreset,
  CloudVLMConfig,
  ExportResult,
  FontSlotMapping,
  FontsInfo,
  HealthInfo,
  PageIR,
  PreprocessOptions,
  ProjectSummary,
  RuntimeSettings,
  StandardMeta,
  TextStyle,
} from "../types/ir";

async function reqJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init);
  if (!res.ok) {
    let msg = `HTTP ${res.status}`;
    try {
      const data = await res.json();
      msg = data.detail || JSON.stringify(data);
    } catch {
      msg = await res.text();
    }
    throw new Error(msg || `HTTP ${res.status}`);
  }
  return res.json() as Promise<T>;
}

export const api = {
  health: () => reqJson<HealthInfo>("/api/health"),

  listProjects: () => reqJson<{ projects: ProjectSummary[] }>("/api/projects"),

  getProject: (id: string) => reqJson<ProjectSummary>(`/api/projects/${id}`),

  uploadBatch: async (
    files: File[],
    options: PreprocessOptions,
    parserName: string,
    autoStart = true
  ) => {
    const fd = new FormData();
    for (const f of files) fd.append("files", f);
    fd.append("preprocess_options_json", JSON.stringify(options));
    fd.append("parser_name", parserName);
    fd.append("auto_start", String(autoStart));
    return reqJson<{ projects: ProjectSummary[] }>("/api/projects/batch", {
      method: "POST",
      body: fd,
    });
  },

  deleteProject: (id: string) =>
    reqJson<{ deleted: boolean }>(`/api/projects/${id}`, { method: "DELETE" }),

  updateMeta: (id: string, meta: StandardMeta) =>
    reqJson<{ meta: StandardMeta }>(`/api/projects/${id}/meta`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(meta),
    }),

  applyStyleBrush: (
    projectId: string,
    payload: {
      scope: "page" | "document";
      page_index?: number;
      target_block_type: BlockType;
      heading_level?: number | null;
      style: TextStyle;
    }
  ) =>
    reqJson<{ updated_blocks: number; touched_pages: number }>(
      `/api/projects/${projectId}/apply-style-brush`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      }
    ),

  exportPdf: (id: string) =>
    reqJson<ExportResult>(`/api/projects/${id}/export`, { method: "POST" }),

  pauseTask: (id: string) =>
    reqJson<{ status: string }>(`/api/tasks/${id}/pause`, { method: "POST" }),

  resumeTask: (id: string) =>
    reqJson<{ status: string }>(`/api/tasks/${id}/resume`, { method: "POST" }),

  retryErrors: (id: string) =>
    reqJson<{ status: string }>(`/api/tasks/${id}/retry-errors`, { method: "POST" }),

  getPageIR: (projectId: string, pageIndex: number) =>
    reqJson<PageIR>(`/api/projects/${projectId}/pages/${pageIndex}/ir`),

  savePageIR: (projectId: string, pageIndex: number, ir: PageIR) =>
    reqJson<PageIR>(`/api/projects/${projectId}/pages/${pageIndex}/ir`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(ir),
    }),

  refinePage: (
    projectId: string,
    pageIndex: number,
    body: {
      mode: "region" | "full_page";
      block_id?: string | null;
      bbox?: BBox | null;
      target_type?: string;
    }
  ) =>
    reqJson<{ page: PageIR; meta?: StandardMeta; info?: Record<string, unknown> }>(
      `/api/projects/${projectId}/pages/${pageIndex}/refine`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }
    ),

  reextractFigure: (projectId: string, pageIndex: number, blockId: string, autoVectorize: boolean) =>
    reqJson<{ page: PageIR }>(
      `/api/projects/${projectId}/pages/${pageIndex}/reextract-figure`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ block_id: blockId, auto_vectorize: autoVectorize }),
      }
    ),

  pageImageUrl: (projectId: string, pageIndex: number, variant: "clean" | "raw" = "clean") =>
    `/api/projects/${projectId}/pages/${pageIndex}/image?variant=${variant}`,

  pagePreviewPdfUrl: (projectId: string, pageIndex: number, rev: number, refresh = false) =>
    `/api/projects/${projectId}/pages/${pageIndex}/preview.pdf?refresh=${refresh}&v=${rev}#toolbar=0&navpanes=0&view=FitH`,

  pagePreviewPngUrl: (projectId: string, pageIndex: number, rev: number, refresh = false) =>
    `/api/projects/${projectId}/pages/${pageIndex}/preview.png?refresh=${refresh}&v=${rev}`,

  getSettings: () =>
    reqJson<{ settings: RuntimeSettings; presets: CloudPreset[] }>("/api/settings"),

  saveSettings: (s: RuntimeSettings) =>
    reqJson<{ settings: RuntimeSettings }>("/api/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(s),
    }),

  testCloud: (cfg: CloudVLMConfig) =>
    reqJson<{ ok: boolean; reply: string; latency_ms: number }>("/api/settings/test-cloud", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(cfg),
    }),

  getFonts: () => reqJson<FontsInfo>("/api/fonts"),

  uploadFont: async (file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return reqJson<{ uploaded: { filename: string; families: string[] }; available_families: string[] }>(
      "/api/fonts/upload",
      { method: "POST", body: fd }
    );
  },

  deleteFont: (filename: string) =>
    reqJson<{ deleted: boolean }>(`/api/fonts/${encodeURIComponent(filename)}`, { method: "DELETE" }),

  saveFontSlots: (mapping: FontSlotMapping) =>
    reqJson<{ slot_mapping: FontSlotMapping }>("/api/fonts/slots", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(mapping),
    }),

  retrainFontClassifier: () =>
    reqJson<{ started: boolean; message: string }>("/api/fonts/retrain", { method: "POST" }),
};
