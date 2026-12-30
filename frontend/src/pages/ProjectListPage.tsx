import React, { useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  Archive,
  Download,
  FileText,
  FolderOpen,
  Pause,
  Play,
  RefreshCw,
  Search,
  Trash2,
  Upload,
} from "lucide-react";
import { api } from "../api/client";
import type { PreprocessOptions, ProjectSummary } from "../types/ir";

interface Props {
  onOpenProject: (projectId: string) => void;
}

type ExportFmt = "pdf" | "docx" | "markdown" | "sandwich_pdf" | "typst_zip";

const IMAGE_EXTS = [".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"];

const DEFAULT_PREPROCESS: PreprocessOptions = {
  dpi: 300,
  auto_split_double_page: true,
  deskew: true,
  crop_black_borders: true,
  remove_gray_watermark: true,
  remove_red_stamp: true,
  auto_vectorize_line_art: false,
  photo_enhance: false,
  use_native_text_layer: true,
  document_profile: "cn_standard",
};

const STATUS_LABELS: Record<string, string> = {
  queued: "排队中",
  preprocessing: "扫描预处理中",
  parsing: "GPU 解析中",
  exporting: "整本导出编译中",
  ready: "可校对 / 可导出",
  paused: "已暂停（可续跑）",
  error: "执行出错",
};

const FORMAT_LABELS: Record<ExportFmt, string> = {
  pdf: "高清矢量 PDF",
  docx: "可编辑 Word (.docx)",
  markdown: "Markdown + 插图包",
  sandwich_pdf: "双层可检索扫描 PDF",
  typst_zip: "Typst 源码包 (.zip)",
};

export const ProjectListPage: React.FC<Props> = ({ onOpenProject }) => {
  const [projects, setProjects] = useState<ProjectSummary[]>([]);
  const [opts, setOpts] = useState<PreprocessOptions>(DEFAULT_PREPROCESS);
  const [parserName, setParserName] = useState<string>("mineru");
  const [exportFmt, setExportFmt] = useState<ExportFmt>("pdf");
  const [searchQuery, setSearchQuery] = useState<string>("");
  const [statusFilter, setStatusFilter] = useState<string>("all");
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [dragOver, setDragOver] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [batchExporting, setBatchExporting] = useState(false);
  const [bannerMsg, setBannerMsg] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const restoreInputRef = useRef<HTMLInputElement>(null);
  const [restoreTargetId, setRestoreTargetId] = useState<string | null>(null);

  const loadList = async () => {
    try {
      const res = await api.listProjects();
      setProjects(res.projects);
    } catch (e) {
      setBannerMsg(`加载项目失败: ${e}`);
    }
  };

  useEffect(() => {
    loadList();
    api
      .getSettings()
      .then((r) => setParserName(r.settings.default_parser))
      .catch(() => {});
  }, []);

  // Subscribe via SSE for real-time progress on actively running projects (with low-frequency fallback sync)
  const runningIdsKey = projects
    .filter((p) => ["queued", "preprocessing", "parsing", "exporting"].includes(p.status))
    .map((p) => p.id)
    .sort()
    .join(",");

  useEffect(() => {
    if (!runningIdsKey) return;
    const ids = runningIdsKey.split(",").filter(Boolean);
    const sources: EventSource[] = [];

    for (const id of ids) {
      const es = new EventSource(`/api/tasks/${id}/events`);
      es.onmessage = (ev) => {
        try {
          const msg = JSON.parse(ev.data);
          if (!msg || msg.event === "connected") return;
          setProjects((prev) =>
            prev.map((item) =>
              item.id === id
                ? {
                    ...item,
                    status: msg.status ?? item.status,
                    total_source_pages: msg.total_source_pages ?? item.total_source_pages,
                    total_logical_pages: msg.total_logical_pages ?? item.total_logical_pages,
                    completed_pages: msg.completed_pages ?? item.completed_pages,
                    anomaly_pages: msg.anomaly_pages ?? item.anomaly_pages,
                    error_pages: msg.error_pages ?? item.error_pages,
                    error_message: msg.error_message !== undefined ? msg.error_message : item.error_message,
                  }
                : item
            )
          );
          if (msg.event === "export_done" && msg.download_url) {
            setBannerMsg("后台整本矢量 PDF 编译完成，可立即下载！");
            window.open(msg.download_url, "_blank");
            loadList();
          } else if (["ready", "paused", "error"].includes(msg.status)) {
            loadList();
          }
        } catch {
          // ignore keepalive
        }
      };
      sources.push(es);
    }

    const fallbackTimer = window.setInterval(loadList, 12000);
    return () => {
      sources.forEach((s) => s.close());
      window.clearInterval(fallbackTimer);
    };
  }, [runningIdsKey]);

  const handleUploadFiles = async (fileList: FileList | File[]) => {
    const arr = Array.from(fileList);
    const pdfs = arr.filter((f) => f.name.toLowerCase().endsWith(".pdf"));
    const images = arr.filter((f) => IMAGE_EXTS.some((ext) => f.name.toLowerCase().endsWith(ext)));

    if (pdfs.length === 0 && images.length === 0) {
      setBannerMsg("请拖入或选择 .pdf 文件或扫描/拍照图片 (.png/.jpg/.webp/.tiff)");
      return;
    }

    setUploading(true);
    setBannerMsg(null);
    try {
      if (pdfs.length > 0) {
        await api.uploadBatch(pdfs, opts, parserName, true);
      }
      if (images.length > 0) {
        await api.uploadImages(images, opts, parserName, undefined, true);
      }
      await loadList();
    } catch (e) {
      setBannerMsg(`上传失败: ${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setUploading(false);
    }
  };

  const handleExport = async (proj: ProjectSummary, fmt: ExportFmt = exportFmt) => {
    setBusyId(proj.id);
    setBannerMsg(null);
    try {
      if (fmt === "pdf" && proj.total_logical_pages >= 60) {
        await api.exportAsync(proj.id);
        setBannerMsg(`「${proj.name}」页数较多，已提交后台异步编译导出（实时推送进度，完成后自动下载）`);
        await loadList();
        return;
      }
      const res = await api.exportFormat(proj.id, fmt);
      setBannerMsg(
        fmt === "pdf"
          ? `导出成功：${proj.name} — 页数 ${res.actual_pages}/${res.expected_pages}（${
              res.page_lock_verified ? "严格 1:1 锁页通过" : "页数需核查"
            }），生成书签 ${res.bookmark_count ?? 0} 条`
          : `导出成功：${proj.name} (${FORMAT_LABELS[fmt]})`
      );
      await loadList();
      window.open(res.download_url, "_blank");
    } catch (e) {
      setBannerMsg(`导出失败: ${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setBusyId(null);
    }
  };

  const handleBatchExport = async () => {
    if (selectedIds.length === 0) return;
    setBatchExporting(true);
    setBannerMsg(null);
    try {
      const blob = await api.batchExportZip(selectedIds, exportFmt);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `recastpdf_batch_${exportFmt}.zip`;
      a.click();
      URL.revokeObjectURL(url);
      setBannerMsg(`已打包导出 ${selectedIds.length} 个项目（${FORMAT_LABELS[exportFmt]}）`);
    } catch (e) {
      setBannerMsg(`批量导出失败: ${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setBatchExporting(false);
    }
  };

  const filteredProjects = projects.filter((p) => {
    if (statusFilter !== "all" && p.status !== statusFilter) return false;
    if (searchQuery.trim()) {
      const q = searchQuery.trim().toLowerCase();
      return (
        p.name.toLowerCase().includes(q) ||
        p.filename.toLowerCase().includes(q) ||
        (p.meta.standard_code || "").toLowerCase().includes(q)
      );
    }
    return true;
  });

  const toggleSelect = (id: string) => {
    setSelectedIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  };

  return (
    <div className="page-container">
      <input
        ref={restoreInputRef}
        type="file"
        accept=".zip"
        style={{ display: "none" }}
        onChange={async (e) => {
          const f = e.target.files?.[0];
          const tid = restoreTargetId;
          e.target.value = "";
          if (!f || !tid) return;
          try {
            const res = await api.restoreProjectBackup(tid, f);
            setBannerMsg(`已从备份恢复 ${res.restored_pages} 页结构化校对数据`);
            await loadList();
          } catch (err) {
            setBannerMsg(`恢复备份失败: ${err instanceof Error ? err.message : String(err)}`);
          }
        }}
      />

      <div className="card">
        <div
          className={`upload-zone ${dragOver ? "drag-over" : ""}`}
          onDragOver={(e) => {
            e.preventDefault();
            setDragOver(true);
          }}
          onDragLeave={() => setDragOver(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDragOver(false);
            handleUploadFiles(e.dataTransfer.files);
          }}
          onClick={() => fileInputRef.current?.click()}
        >
          <input
            ref={fileInputRef}
            type="file"
            accept=".pdf,.png,.jpg,.jpeg,.webp,.bmp,.tif,.tiff"
            multiple
            style={{ display: "none" }}
            onChange={(e) => {
              if (e.target.files) handleUploadFiles(e.target.files);
              e.target.value = "";
            }}
          />
          <Upload size={28} color="#1d4ed8" />
          <div style={{ fontSize: 15, fontWeight: 700, marginTop: 8 }}>
            {uploading ? "正在上传并加入处理队列..." : "批量拖入扫描版 PDF 或拍照图片集，或点击选择文件"}
          </div>
          <div style={{ color: "var(--text-muted)", marginTop: 4, fontSize: 12.5 }}>
            支持 PDF（含 200+ 页超大国标）及多张 JPG/PNG/TIFF 自动合成项目；支持矢量 PDF / Word / Markdown / 双层可检索 PDF 交付
          </div>
        </div>

        <div className="options-grid">
          <label className="checkbox-row">
            <input
              type="checkbox"
              checked={opts.auto_split_double_page}
              onChange={(e) => setOpts({ ...opts, auto_split_double_page: e.target.checked })}
            />
            自动切分 A3 双页合扫为单页 A4
          </label>
          <label className="checkbox-row">
            <input
              type="checkbox"
              checked={opts.deskew}
              onChange={(e) => setOpts({ ...opts, deskew: e.target.checked })}
            />
            自动倾斜纠偏 (Deskew)
          </label>
          <label className="checkbox-row">
            <input
              type="checkbox"
              checked={opts.crop_black_borders}
              onChange={(e) => setOpts({ ...opts, crop_black_borders: e.target.checked })}
            />
            自动裁切黑边与扫描暗框
          </label>
          <label className="checkbox-row">
            <input
              type="checkbox"
              checked={opts.remove_gray_watermark}
              onChange={(e) => setOpts({ ...opts, remove_gray_watermark: e.target.checked })}
            />
            智能去除灰色斜体网站水印
          </label>
          <label className="checkbox-row">
            <input
              type="checkbox"
              checked={opts.remove_red_stamp}
              onChange={(e) => setOpts({ ...opts, remove_red_stamp: e.target.checked })}
            />
            红通道去公章（保护重叠黑字）
          </label>
          <label className="checkbox-row">
            <input
              type="checkbox"
              checked={opts.auto_vectorize_line_art}
              onChange={(e) => setOpts({ ...opts, auto_vectorize_line_art: e.target.checked })}
            />
            黑白工程图自动 SVG 矢量化
          </label>
          <label className="checkbox-row">
            <input
              type="checkbox"
              checked={Boolean(opts.photo_enhance)}
              onChange={(e) => setOpts({ ...opts, photo_enhance: e.target.checked })}
            />
            手机拍照透视矫正 + 去光照阴影
          </label>
          <label className="checkbox-row">
            <input
              type="checkbox"
              checked={opts.use_native_text_layer !== false}
              onChange={(e) => setOpts({ ...opts, use_native_text_layer: e.target.checked })}
            />
            混合 PDF 原生文字层交叉校验
          </label>
          <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap", gridColumn: "span 2" }}>
            <span style={{ fontSize: 12.5, color: "var(--text-muted)" }}>模板:</span>
            <select
              className="select"
              style={{ width: 150, padding: "3px 6px" }}
              value={opts.document_profile || "cn_standard"}
              onChange={(e) =>
                setOpts({
                  ...opts,
                  document_profile: e.target.value as "cn_standard" | "intl_standard" | "general_doc",
                })
              }
            >
              <option value="cn_standard">中国标准 (GB/YY/JB)</option>
              <option value="intl_standard">国际标准 (ISO/IEC)</option>
              <option value="general_doc">通用扫描书籍/论文</option>
            </select>
            <select
              className="select"
              style={{ width: 92, padding: "3px 6px" }}
              value={opts.dpi}
              onChange={(e) => setOpts({ ...opts, dpi: Number(e.target.value) })}
            >
              <option value={300}>300 DPI</option>
              <option value={220}>220 DPI</option>
              <option value={150}>150 DPI</option>
            </select>
            <select
              className="select"
              style={{ width: 112, padding: "3px 6px" }}
              value={parserName}
              onChange={(e) => setParserName(e.target.value)}
            >
              <option value="mineru">MinerU GPU</option>
              <option value="mock">Mock 演示</option>
            </select>
          </div>
        </div>
      </div>

      {bannerMsg && (
        <div
          className="card"
          style={{
            marginTop: 12,
            padding: "10px 14px",
            background: "var(--primary-soft)",
            borderColor: "#93c5fd",
            color: "#1e3a8a",
          }}
        >
          {bannerMsg}
        </div>
      )}

      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          marginTop: 18,
          gap: 10,
          flexWrap: "wrap",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
          <h3 style={{ margin: 0, fontSize: 15 }}>
            标准项目与批处理队列（{filteredProjects.length}/{projects.length}）
          </h3>
          <div style={{ position: "relative" }}>
            <Search size={13} style={{ position: "absolute", left: 8, top: 8, color: "var(--text-muted)" }} />
            <input
              className="input"
              style={{ width: 190, padding: "4px 8px 4px 26px", fontSize: 12.5 }}
              placeholder="搜索项目名 / 标准号..."
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
            />
          </div>
          <select
            className="select"
            style={{ width: 120, padding: "4px 6px", fontSize: 12.5 }}
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
          >
            <option value="all">全部状态</option>
            <option value="ready">已完成</option>
            <option value="parsing">解析中</option>
            <option value="paused">已暂停</option>
            <option value="error">出错</option>
          </select>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
          <select
            className="select"
            style={{ width: 156, padding: "4px 6px", fontSize: 12.5 }}
            value={exportFmt}
            onChange={(e) => setExportFmt(e.target.value as ExportFmt)}
            title="选择默认导出格式"
          >
            {(Object.keys(FORMAT_LABELS) as ExportFmt[]).map((k) => (
              <option key={k} value={k}>
                {FORMAT_LABELS[k]}
              </option>
            ))}
          </select>
          {selectedIds.length > 0 && (
            <button className="btn btn-sm btn-primary" onClick={handleBatchExport} disabled={batchExporting}>
              <Archive size={13} /> {batchExporting ? "打包中..." : `批量导出 ZIP (${selectedIds.length})`}
            </button>
          )}
          <button className="btn btn-sm" onClick={loadList}>
            <RefreshCw size={13} /> 刷新
          </button>
        </div>
      </div>

      <div className="projects-list">
        {filteredProjects.length === 0 ? (
          <div className="card" style={{ textAlign: "center", padding: 36, color: "var(--text-muted)" }}>
            {projects.length === 0
              ? "暂无项目。将扫描版 PDF 或拍照图片拖入上方区域即可开始重构。"
              : "没有符合当前筛选条件的项目。"}
          </div>
        ) : (
          filteredProjects.map((p) => {
            const pct =
              p.total_logical_pages > 0 ? Math.round((p.completed_pages / p.total_logical_pages) * 100) : 0;
            const isRunning = ["queued", "preprocessing", "parsing", "exporting"].includes(p.status);
            const checked = selectedIds.includes(p.id);
            return (
              <div key={p.id} className="project-row">
                <div>
                  <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={() => toggleSelect(p.id)}
                      title="勾选用于批量导出"
                    />
                    <FileText size={16} color="#1d4ed8" />
                    <strong style={{ fontSize: 14.5 }}>{p.name}</strong>
                    <span className={`status-tag status-${p.status}`}>{STATUS_LABELS[p.status] || p.status}</span>
                    {p.anomaly_pages > 0 && (
                      <span className="status-tag status-paused">
                        <AlertTriangle size={12} /> {p.anomaly_pages} 页待核对
                      </span>
                    )}
                    {(p.error_pages ?? 0) > 0 && (
                      <span className="status-tag status-error">
                        <AlertTriangle size={12} /> {p.error_pages} 页失败
                      </span>
                    )}
                    <span style={{ fontSize: 12, color: "var(--text-muted)" }}>
                      引擎: {p.parser_name} · 原件 {p.total_source_pages} 页 → 逻辑 {p.total_logical_pages} 页
                    </span>
                  </div>

                  <div className="progress-track">
                    <div className="progress-fill" style={{ width: `${pct}%` }} />
                  </div>
                  <div style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 4 }}>
                    已完成 {p.completed_pages} / {p.total_logical_pages} 页 ({pct}%)
                    {p.error_message && (
                      <span style={{ color: "var(--danger)", marginLeft: 10 }}>
                        错误: {p.error_message.slice(0, 140)}
                      </span>
                    )}
                  </div>
                </div>

                <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                  {isRunning ? (
                    <button
                      className="btn btn-sm btn-warn"
                      onClick={async () => {
                        await api.pauseTask(p.id);
                        loadList();
                      }}
                    >
                      <Pause size={13} /> 暂停
                    </button>
                  ) : p.status === "paused" || p.status === "error" || p.completed_pages < p.total_logical_pages ? (
                    <button
                      className="btn btn-sm"
                      onClick={async () => {
                        await api.resumeTask(p.id);
                        loadList();
                      }}
                    >
                      <Play size={13} /> 续跑
                    </button>
                  ) : null}

                  {(p.error_pages ?? 0) > 0 && !isRunning && (
                    <button
                      className="btn btn-sm btn-warn"
                      onClick={async () => {
                        await api.retryErrors(p.id);
                        setBannerMsg(`已将「${p.name}」的失败页重新加入解析队列`);
                        loadList();
                      }}
                    >
                      <RefreshCw size={13} /> 重试错误页
                    </button>
                  )}

                  <button
                    className="btn btn-sm btn-primary"
                    disabled={p.completed_pages === 0}
                    onClick={() => onOpenProject(p.id)}
                  >
                    <FolderOpen size={13} /> 校对台
                  </button>

                  <button
                    className="btn btn-sm"
                    disabled={p.completed_pages === 0 || busyId === p.id}
                    onClick={() => handleExport(p)}
                    title={`导出为 ${FORMAT_LABELS[exportFmt]}`}
                  >
                    <Download size={13} /> {busyId === p.id ? "导出中..." : "导出"}
                  </button>

                  <a
                    className="btn btn-sm"
                    href={api.backupProjectUrl(p.id)}
                    title="下载校对 IR 快照备份 (.zip)"
                  >
                    <Archive size={13} />
                  </a>

                  <button
                    className="btn btn-sm"
                    title="从 IR 快照备份 (.zip) 恢复"
                    onClick={() => {
                      setRestoreTargetId(p.id);
                      restoreInputRef.current?.click();
                    }}
                  >
                    恢复
                  </button>

                  <button
                    className="btn btn-sm btn-danger"
                    title="删除项目"
                    onClick={async () => {
                      if (!window.confirm(`确认删除项目「${p.name}」及本地文件？`)) return;
                      await api.deleteProject(p.id);
                      setSelectedIds((prev) => prev.filter((id) => id !== p.id));
                      loadList();
                    }}
                  >
                    <Trash2 size={13} />
                  </button>
                </div>
              </div>
            );
          })
        )}
      </div>
    </div>
  );
};
