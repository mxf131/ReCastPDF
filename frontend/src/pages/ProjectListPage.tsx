import React, { useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  Download,
  FileText,
  FolderOpen,
  Pause,
  Play,
  RefreshCw,
  Trash2,
  Upload,
} from "lucide-react";
import { api } from "../api/client";
import type { PreprocessOptions, ProjectSummary } from "../types/ir";

interface Props {
  onOpenProject: (projectId: string) => void;
}

const DEFAULT_PREPROCESS: PreprocessOptions = {
  dpi: 300,
  auto_split_double_page: true,
  deskew: true,
  crop_black_borders: true,
  remove_gray_watermark: true,
  remove_red_stamp: true,
  auto_vectorize_line_art: false,
};

const STATUS_LABELS: Record<string, string> = {
  queued: "排队中",
  preprocessing: "扫描预处理中",
  parsing: "GPU 解析中",
  ready: "可校对 / 可导出",
  paused: "已暂停（可续跑）",
  error: "执行出错",
};

export const ProjectListPage: React.FC<Props> = ({ onOpenProject }) => {
  const [projects, setProjects] = useState<ProjectSummary[]>([]);
  const [opts, setOpts] = useState<PreprocessOptions>(DEFAULT_PREPROCESS);
  const [parserName, setParserName] = useState<string>("mineru");
  const [dragOver, setDragOver] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [bannerMsg, setBannerMsg] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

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

  // Poll actively running projects every 2s for smooth progress updates across batch runs
  useEffect(() => {
    const hasRunning = projects.some((p) => ["queued", "preprocessing", "parsing"].includes(p.status));
    if (!hasRunning) return;
    const timer = window.setInterval(loadList, 2000);
    return () => window.clearInterval(timer);
  }, [projects]);

  const handleUploadFiles = async (fileList: FileList | File[]) => {
    const pdfs = Array.from(fileList).filter((f) => f.name.toLowerCase().endsWith(".pdf"));
    if (pdfs.length === 0) {
      setBannerMsg("请拖入或选择 .pdf 格式的扫描版标准文件");
      return;
    }
    setUploading(true);
    setBannerMsg(null);
    try {
      await api.uploadBatch(pdfs, opts, parserName, true);
      await loadList();
    } catch (e) {
      setBannerMsg(`上传失败: ${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setUploading(false);
    }
  };

  const handleExport = async (proj: ProjectSummary) => {
    setBusyId(proj.id);
    setBannerMsg(null);
    try {
      const res = await api.exportPdf(proj.id);
      setBannerMsg(
        `导出成功：${proj.name} — 页数 ${res.actual_pages}/${res.expected_pages}（${
          res.page_lock_verified ? "严格 1:1 锁页通过" : "页数需核查"
        }），生成书签 ${res.bookmark_count} 条`
      );
      await loadList();
      window.open(res.download_url, "_blank");
    } catch (e) {
      setBannerMsg(`导出失败: ${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="page-container">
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
            accept=".pdf"
            multiple
            style={{ display: "none" }}
            onChange={(e) => {
              if (e.target.files) handleUploadFiles(e.target.files);
              e.target.value = "";
            }}
          />
          <Upload size={28} color="#1d4ed8" />
          <div style={{ fontSize: 15, fontWeight: 700, marginTop: 8 }}>
            {uploading ? "正在上传并加入处理队列..." : "批量拖入扫描版国标 PDF，或点击选择文件"}
          </div>
          <div style={{ color: "var(--text-muted)", marginTop: 4, fontSize: 12.5 }}>
            支持一次导入多份及 200+ 页超大国标；按页落盘断点续传，严格 1:1 锁定页码输出高清矢量 PDF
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
          <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
            <span style={{ fontSize: 12.5, color: "var(--text-muted)" }}>DPI:</span>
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

      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginTop: 20 }}>
        <h3 style={{ margin: 0, fontSize: 15 }}>历史标准项目与批处理队列（{projects.length}）</h3>
        <button className="btn btn-sm" onClick={loadList}>
          <RefreshCw size={13} /> 刷新状态
        </button>
      </div>

      <div className="projects-list">
        {projects.length === 0 ? (
          <div className="card" style={{ textAlign: "center", padding: 36, color: "var(--text-muted)" }}>
            暂无项目。将扫描版国标 PDF 拖入上方区域即可开始重构。
          </div>
        ) : (
          projects.map((p) => {
            const pct =
              p.total_logical_pages > 0 ? Math.round((p.completed_pages / p.total_logical_pages) * 100) : 0;
            const isRunning = ["queued", "preprocessing", "parsing"].includes(p.status);
            return (
              <div key={p.id} className="project-row">
                <div>
                  <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                    <FileText size={16} color="#1d4ed8" />
                    <strong style={{ fontSize: 14.5 }}>{p.name}</strong>
                    <span className={`status-tag status-${p.status}`}>{STATUS_LABELS[p.status] || p.status}</span>
                    {p.anomaly_pages > 0 && (
                      <span className="status-tag status-paused">
                        <AlertTriangle size={12} /> {p.anomaly_pages} 页待核对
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

                <div style={{ display: "flex", alignItems: "center", gap: 7, flexWrap: "wrap" }}>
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

                  <button
                    className="btn btn-sm btn-primary"
                    disabled={p.completed_pages === 0}
                    onClick={() => onOpenProject(p.id)}
                  >
                    <FolderOpen size={13} /> 进入校对台
                  </button>

                  <button
                    className="btn btn-sm"
                    disabled={p.completed_pages === 0 || busyId === p.id}
                    onClick={() => handleExport(p)}
                  >
                    <Download size={13} /> {busyId === p.id ? "编译中..." : "导出矢量 PDF"}
                  </button>

                  <button
                    className="btn btn-sm btn-danger"
                    title="删除项目"
                    onClick={async () => {
                      if (!window.confirm(`确认删除项目「${p.name}」及本地文件？`)) return;
                      await api.deleteProject(p.id);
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
