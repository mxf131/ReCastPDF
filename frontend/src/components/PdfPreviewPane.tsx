import React, { useEffect, useRef, useState } from "react";
import { AlertTriangle, ExternalLink, FileText, Image as ImageIcon, RefreshCw } from "lucide-react";
import { api } from "../api/client";
import type { PageIR } from "../types/ir";

interface Props {
  projectId: string;
  page: PageIR;
  previewRev: number;
  forceRefresh?: boolean;
  zoom: number;
  syncScrollRatio?: number;
  onScrollRatioChange?: (ratio: number) => void;
  onRefreshPreview: () => void;
  onUpdatePageTuning: (patch: Partial<PageIR>) => void;
}

export const PdfPreviewPane: React.FC<Props> = ({
  projectId,
  page,
  previewRev,
  forceRefresh = false,
  zoom,
  syncScrollRatio,
  onScrollRatioChange,
  onRefreshPreview,
  onUpdatePageTuning,
}) => {
  const [renderMode, setRenderMode] = useState<"sync_png" | "native_pdf">("sync_png");
  const viewportRef = useRef<HTMLDivElement>(null);
  const suppressScrollRef = useRef<boolean>(false);

  const hasOverflow = page.anomalies.some((a) => a.code === "page_overflow");
  const pdfUrl = api.pagePreviewPdfUrl(projectId, page.page_index, previewRev, forceRefresh);
  const pngUrl = api.pagePreviewPngUrl(projectId, page.page_index, previewRev, forceRefresh);
  const baseWidthPx = Math.round(540 * (zoom / 100));

  useEffect(() => {
    if (renderMode !== "sync_png" || syncScrollRatio === undefined) return;
    const el = viewportRef.current;
    if (!el) return;
    const maxScroll = el.scrollHeight - el.clientHeight;
    if (maxScroll <= 0) return;
    const targetTop = syncScrollRatio * maxScroll;
    if (Math.abs(el.scrollTop - targetTop) < 3) return;
    suppressScrollRef.current = true;
    el.scrollTop = targetTop;
    window.setTimeout(() => {
      suppressScrollRef.current = false;
    }, 50);
  }, [syncScrollRatio, renderMode]);

  return (
    <div className="pane" style={{ borderRight: "none" }}>
      <div className="pane-header">
        <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
          <strong>右侧：矢量重铸预览</strong>
          {hasOverflow ? (
            <span className="status-tag status-paused">
              <AlertTriangle size={12} /> 微缩 ({page.force_fit_scale?.toFixed(2) || "已收敛"})
            </span>
          ) : page.convergence_level > 0 ? (
            <span className="status-tag status-parsing">收敛 L{page.convergence_level}</span>
          ) : (
            <span className="status-tag status-ready">1:1 锁页</span>
          )}
          <button
            className={`btn btn-sm ${renderMode === "sync_png" ? "btn-active" : ""}`}
            onClick={() => setRenderMode(renderMode === "sync_png" ? "native_pdf" : "sync_png")}
            title="切换同步滚动高清预览图 / 浏览器原生 PDF（可复制测试文本）"
          >
            {renderMode === "sync_png" ? (
              <>
                <ImageIcon size={12} /> 同步图
              </>
            ) : (
              <>
                <FileText size={12} /> 原生 PDF
              </>
            )}
          </button>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
          <label style={{ fontSize: 12, color: "var(--text-muted)", display: "flex", alignItems: "center", gap: 4 }}>
            字号
            <select
              className="select"
              style={{ width: 68, padding: "2px 4px", fontSize: 12 }}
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
          <button className="btn btn-sm" onClick={onRefreshPreview} title="强制重新编译本页矢量预览">
            <RefreshCw size={13} />
          </button>
          <a className="btn btn-sm" href={pdfUrl} target="_blank" rel="noreferrer" title="新标签打开单页矢量 PDF">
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

      {renderMode === "sync_png" ? (
        <div
          ref={viewportRef}
          className="scan-viewport"
          onScroll={(e) => {
            if (suppressScrollRef.current || !onScrollRatioChange) return;
            const el = e.currentTarget;
            const maxScroll = el.scrollHeight - el.clientHeight;
            if (maxScroll > 0) onScrollRatioChange(el.scrollTop / maxScroll);
          }}
        >
          <div className="scan-stage" style={{ width: baseWidthPx }}>
            <img
              key={`${projectId}-${page.page_index}-${previewRev}-${forceRefresh ? 1 : 0}`}
              src={pngUrl}
              alt={`Vector Preview Page ${page.page_index + 1}`}
            />
          </div>
        </div>
      ) : (
        <div style={{ flex: 1, background: "#525659", position: "relative" }}>
          <iframe
            key={`${projectId}-${page.page_index}-${previewRev}-${forceRefresh ? 1 : 0}`}
            src={pdfUrl}
            title={`Vector Preview Page ${page.page_index + 1}`}
            style={{ width: "100%", height: "100%", border: "none", display: "block" }}
          />
        </div>
      )}
    </div>
  );
};
