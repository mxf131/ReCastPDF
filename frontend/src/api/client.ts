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

  uploadImages: async (
    files: File[],
    options: PreprocessOptions,
    parserName: string,
    projectName?: string,
    autoStart = true
  ) => {
    const fd = new FormData();
    for (const f of files) fd.append("files", f);
    if (projectName) fd.append("project_name", projectName);
    fd.append("preprocess_options_json", JSON.stringify(options));
    fd.append("parser_name", parserName);
    fd.append("auto_start", String(autoStart));
    return reqJson<{ project: ProjectSummary }>("/api/projects/from-images", {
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

  reharmonizeProject: (projectId: string) =>
    reqJson<{ project_id: string; harmonized_pages: number }>(
      `/api/projects/${projectId}/reharmonize`,
      { method: "POST" }
    ),

  exportPdf: (id: string) =>
    reqJson<ExportResult>(`/api/projects/${id}/export`, { method: "POST" }),

  exportAsync: (id: string) =>
    reqJson<{ project_id: string; status: string }>(`/api/projects/${id}/export-async`, {
      method: "POST",
    }),

  exportFormat: (
    id: string,
    fmt: "pdf" | "docx" | "markdown" | "sandwich_pdf" | "typst_zip"
  ) =>
    reqJson<{
      project_id: string;
      format: string;
      filename: string;
      download_url: string;
      pages?: number;
      expected_pages?: number;
      actual_pages?: number;
      page_lock_verified?: boolean;
      bookmark_count?: number;
    }>(`/api/projects/${id}/export/${fmt}`, { method: "POST" }),

  batchExportZip: async (
    projectIds: string[],
    format: "pdf" | "docx" | "markdown" | "sandwich_pdf" | "typst_zip"
  ): Promise<Blob> => {
    const res = await fetch("/api/projects/batch-export", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ project_ids: projectIds, format }),
    });
    if (!res.ok) {
      let msg = `HTTP ${res.status}`;
      try {
        const d = await res.json();
        msg = d.detail || msg;
      } catch {
        // ignore
      }
      throw new Error(msg);
    }
    return res.blob();
  },

  backupProjectUrl: (projectId: string) => `/api/projects/${projectId}/backup`,

  restoreProjectBackup: async (projectId: string, file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return reqJson<{ restored_pages: number; project_id: string }>(`/api/projects/${projectId}/restore`, {
      method: "POST",
      body: fd,
    });
  },

  getStorageStats: () =>
    reqJson<{
      cache_total_mb: number;
      cache_breakdown_mb: Record<string, number>;
      projects_total_mb: number;
      reclaimable_mb: number;
      projects: Array<{
        id: string;
        name: string;
        status: string;
        work_mb: number;
        pages_mb: number;
        preview_mb: number;
        output_mb: number;
        total_mb: number;
      }>;
    }>("/api/maintenance/storage"),

  runStorageCleanup: (body: {
    clean_work: boolean;
    clean_previews: boolean;
    clean_tmp_cache: boolean;
    project_id?: string | null;
  }) =>
    reqJson<{ freed_mb: number; cleaned_projects: number }>("/api/maintenance/cleanup", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),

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

  createBlock: (
    projectId: string,
    pageIndex: number,
    body: {
      type: BlockType;
      bbox: BBox;
      text?: string;
      caption?: string;
      heading_level?: number | null;
      auto_vectorize?: boolean;
    }
  ) =>
    reqJson<{ page: PageIR; block: Record<string, unknown> }>(
      `/api/projects/${projectId}/pages/${pageIndex}/blocks`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }
    ),

  searchProject: (
    projectId: string,
    body: {
      query: string;
      regex?: boolean;
      case_sensitive?: boolean;
      block_types?: BlockType[] | null;
    }
  ) =>
    reqJson<{
      total_matches: number;
      matched_pages: number;
      matches: Array<{
        page_index: number;
        display_page_num: string | null;
        block_id: string;
        block_type: string;
        target: string;
        row: number | null;
        col: number | null;
        note_index: number | null;
        snippet: string;
        match_count: number;
      }>;
    }>(`/api/projects/${projectId}/search`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),

  replaceProject: (
    projectId: string,
    body: {
      query: string;
      replacement: string;
      regex?: boolean;
      case_sensitive?: boolean;
      block_types?: BlockType[] | null;
      page_index?: number | null;
      block_id?: string | null;
    }
  ) =>
    reqJson<{
      replaced_count: number;
      touched_blocks: number;
      touched_pages: number;
      pages: number[];
    }>(`/api/projects/${projectId}/replace`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),

  getOutline: (projectId: string) =>
    reqJson<{
      headings: Array<{
        page_index: number;
        display_page_num: string | null;
        block_id: string;
        text: string;
        level: number;
        clause_number: string | null;
        warnings: string[];
      }>;
      toc_entries: Array<{
        page_index: number;
        block_id: string;
        text: string;
        toc_page_ref: string | null;
        matched_page_index: number | null;
        actual_page_num: string | null;
        mismatch: boolean;
      }>;
      warnings_count: number;
    }>(`/api/projects/${projectId}/outline`),

  formulaPreviewBlob: async (projectId: string, latex: string): Promise<Blob> => {
    const res = await fetch(`/api/projects/${projectId}/formula-preview`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ latex }),
    });
    if (!res.ok) {
      let msg = `HTTP ${res.status}`;
      try {
        const d = await res.json();
        msg = d.detail || msg;
      } catch {
        // ignore
      }
      throw new Error(msg);
    }
    return res.blob();
  },

  runQaAudit: (projectId: string, computeMissingScores = true) =>
    reqJson<{
      project_id: string;
      generated_at: string;
      total_pages: number;
      health_score: number;
      avg_alignment_score: number | null;
      overflow_pages: number;
      fallback_formulas: number;
      anomaly_pages: number;
      global_issues: Array<{
        code: string;
        severity: string;
        page_index: number;
        block_id: string | null;
        message: string;
      }>;
      pages: Array<{
        page_index: number;
        display_page_num: string | null;
        status: string;
        layout_mode: string;
        alignment_score: number | null;
        anomaly_count: number;
        has_overflow: boolean;
        fallback_formula_count: number;
        issues: string[];
      }>;
    }>(`/api/projects/${projectId}/qa-audit?compute_missing_scores=${computeMissingScores}`, {
      method: "POST",
    }),

  getQaAudit: (projectId: string) =>
    reqJson<{
      project_id: string;
      generated_at: string;
      total_pages: number;
      health_score: number;
      avg_alignment_score: number | null;
      overflow_pages: number;
      fallback_formulas: number;
      anomaly_pages: number;
      global_issues: Array<{
        code: string;
        severity: string;
        page_index: number;
        block_id: string | null;
        message: string;
      }>;
      pages: Array<{
        page_index: number;
        display_page_num: string | null;
        status: string;
        layout_mode: string;
        alignment_score: number | null;
        anomaly_count: number;
        has_overflow: boolean;
        fallback_formula_count: number;
        issues: string[];
      }>;
    }>(`/api/projects/${projectId}/qa-audit`),

  batchRefine: (
    projectId: string,
    body: {
      engine: "local_xhigh" | "cloud_vlm";
      max_items?: number;
      dry_run?: boolean;
    }
  ) =>
    reqJson<{
      dry_run: boolean;
      engine: string;
      candidate_count?: number;
      candidate_pages?: number[];
      refined_count?: number;
      failed_count?: number;
      touched_pages?: number[];
      refined_pages?: number[];
      total_tokens?: number;
      total_latency_ms?: number;
    }>(`/api/projects/${projectId}/batch-refine`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),

  repreprocessPage: (
    projectId: string,
    pageIndex: number,
    body: {
      deskew?: boolean;
      crop_black_borders?: boolean;
      remove_gray_watermark?: boolean;
      remove_red_stamp?: boolean;
      photo_enhance?: boolean;
      rotate_deg?: 0 | 90 | 180 | 270;
      auto_reparse?: boolean;
      effort?: "flash" | "medium" | "high" | "xhigh";
    }
  ) =>
    reqJson<{ page: PageIR; skew_angle: number }>(
      `/api/projects/${projectId}/pages/${pageIndex}/repreprocess`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }
    ),

  reparsePageLocal: (
    projectId: string,
    pageIndex: number,
    effort: "flash" | "medium" | "high" | "xhigh" = "xhigh"
  ) =>
    reqJson<{ page: PageIR; effort: string }>(
      `/api/projects/${projectId}/pages/${pageIndex}/reparse`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ effort }),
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
