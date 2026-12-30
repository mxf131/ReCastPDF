import React from "react";
import { AlertTriangle, ExternalLink, RefreshCw } from "lucide-react";
import { api } from "../api/client";
import type { PageIR } from "../types/ir";

interface Props {
  projectId: string;
  page: PageIR;
  previewRev: number;
  onRefreshPreview: () => void;
  onUpdatePageTuning: (patch: Partial<PageIR>) => void;
}

export const PdfPreviewPane: React.FC<Props> = ({
  projectId,
  page,
  previewRev,
  onRefreshPreview,
  onUpdatePageTuning,
}) => {
  const hasOverflow = page.anomalies.some((a) => a.code === "page_overflow");
  const pdfUrl = api.pagePreviewPdfUrl(projectId, page.page_index, previewRev, previewRev > 0);

  return (
    <div className="pane" style={{ borderRight: "none" }}>
      <div className="pane-header">
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <strong>右侧：Typst 矢量 PDF 实时预览</strong>
          {hasOverflow ? (
            <span className="status-tag status-paused">
              <AlertTriangle size={12} /> 自动防溢出微缩 ({page.force_fit_scale?.toFixed(2) || "已收敛"})
            </span>
          ) : page.convergence_level > 0 ? (
            <span className="status-tag status-parsing">已微调收敛 L{page.convergence_level}</span>
          ) : (
            <span className="status-tag status-ready">GB/T 标准 1:1 锁页</span>
          )}
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
          <label style={{ fontSize: 12, color: "var(--text-muted)", display: "flex", alignItems: "center", gap: 4 }}>
            字号缩放
            <select
              className="select"
              style={{ width: 72, padding: "2px 4px", fontSize: 12 }}
              value={page.custom_scale ?? 1.0}
              onChange={(e) => {
                const v = Number(e.target.value);
                onUpdatePageTuning({ custom_scale: v === 1.0 ? null : v });
              }}
            >
              <option value={1.08}>108%</option>
              <option value={1.0}>100%</option>
              <option value={0.95}>95%</option>
              <option value={0.9}>90%</option>
              <option value={0.85}>85%</option>
            </select>
          </label>
          <button className="btn btn-sm" onClick={onRefreshPreview} title="重新编译本页矢量预览">
            <RefreshCw size={13} />
          </button>
          <a className="btn btn-sm" href={pdfUrl} target="_blank" rel="noreferrer" title="新标签打开单页 PDF">
            <ExternalLink size={13} />
          </a>
        </div>
      </div>

      {page.anomalies.length > 0 && (
        <div className="anomaly-banner">
          {page.anomalies.map((a, i) => (
            <div key={i} style={{ display: "flex", alignItems: "center", gap: 5 }}>
              <AlertTriangle size={12} />
              <span>{a.message}</span>
            </div>
          ))}
        </div>
      )}

      <div style={{ flex: 1, background: "#525659", position: "relative" }}>
        <iframe
          key={`${projectId}-${page.page_index}-${previewRev}`}
          src={pdfUrl}
          title={`Vector Preview Page ${page.page_index + 1}`}
          style={{ width: "100%", height: "100%", border: "none", display: "block" }}
        />
      </div>
    </div>
  );
};
