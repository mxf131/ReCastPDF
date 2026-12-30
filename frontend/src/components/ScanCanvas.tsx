import React, { useRef, useState } from "react";
import { Crosshair, Eye, ZoomIn, ZoomOut } from "lucide-react";
import { api } from "../api/client";
import type { AnomalyFlag, BBox, BlockIR } from "../types/ir";

interface Props {
  projectId: string;
  pageIndex: number;
  blocks: BlockIR[];
  anomalies: AnomalyFlag[];
  selectedBlockId: string | null;
  onSelectBlock: (blockId: string | null) => void;
  onDrawRegionComplete: (bbox: BBox) => void;
}

const BLOCK_LABELS: Record<string, string> = {
  heading: "标题",
  paragraph: "正文",
  table: "表格",
  formula: "公式",
  figure: "插图",
  code: "代码",
  footnote: "脚注",
  toc_entry: "目次",
  header_footer: "页眉页脚",
};

const BLOCK_COLORS: Record<string, string> = {
  heading: "#1d4ed8",
  paragraph: "#334155",
  table: "#059669",
  formula: "#7c3aed",
  figure: "#d97706",
  code: "#0891b2",
  footnote: "#64748b",
  toc_entry: "#4f46e5",
  header_footer: "#94a3b8",
};

export const ScanCanvas: React.FC<Props> = ({
  projectId,
  pageIndex,
  blocks,
  anomalies,
  selectedBlockId,
  onSelectBlock,
  onDrawRegionComplete,
}) => {
  const [variant, setVariant] = useState<"clean" | "raw">("clean");
  const [zoom, setZoom] = useState<number>(100);
  const [showBoxes, setShowBoxes] = useState<boolean>(true);
  const [drawMode, setDrawMode] = useState<boolean>(false);
  const [dragStart, setDragStart] = useState<{ x: number; y: number } | null>(null);
  const [dragCurr, setDragCurr] = useState<{ x: number; y: number } | null>(null);
  const stageRef = useRef<HTMLDivElement>(null);

  const anomalyBlockIds = new Set(anomalies.map((a) => a.block_id).filter(Boolean) as string[]);

  const toNorm = (e: React.MouseEvent): { x: number; y: number } | null => {
    const el = stageRef.current;
    if (!el) return null;
    const rect = el.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return null;
    const x = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
    const y = Math.max(0, Math.min(1, (e.clientY - rect.top) / rect.height));
    return { x, y };
  };

  const handleMouseDown = (e: React.MouseEvent) => {
    if (!drawMode) return;
    const pt = toNorm(e);
    if (!pt) return;
    setDragStart(pt);
    setDragCurr(pt);
  };

  const handleMouseMove = (e: React.MouseEvent) => {
    if (!drawMode || !dragStart) return;
    const pt = toNorm(e);
    if (pt) setDragCurr(pt);
  };

  const handleMouseUp = () => {
    if (!drawMode || !dragStart || !dragCurr) return;
    const x0 = Math.min(dragStart.x, dragCurr.x);
    const y0 = Math.min(dragStart.y, dragCurr.y);
    const x1 = Math.max(dragStart.x, dragCurr.x);
    const y1 = Math.max(dragStart.y, dragCurr.y);
    setDragStart(null);
    setDragCurr(null);
    if (x1 - x0 > 0.02 && y1 - y0 > 0.015) {
      setDrawMode(false);
      onDrawRegionComplete({ x0, y0, x1, y1 });
    }
  };

  const drawBoxStyle =
    dragStart && dragCurr
      ? {
          left: `${Math.min(dragStart.x, dragCurr.x) * 100}%`,
          top: `${Math.min(dragStart.y, dragCurr.y) * 100}%`,
          width: `${Math.abs(dragCurr.x - dragStart.x) * 100}%`,
          height: `${Math.abs(dragCurr.y - dragStart.y) * 100}%`,
        }
      : null;

  const baseWidthPx = Math.round(540 * (zoom / 100));

  return (
    <div className="pane">
      <div className="pane-header">
        <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
          <strong>左侧：原扫描页</strong>
          <button
            className={`btn btn-sm ${variant === "clean" ? "btn-active" : ""}`}
            onClick={() => setVariant(variant === "clean" ? "raw" : "clean")}
            title="切换清洗去水印图 / 原始扫描图"
          >
            {variant === "clean" ? "清洗图" : "原图"}
          </button>
          <button
            className={`btn btn-sm ${showBoxes ? "btn-active" : ""}`}
            onClick={() => setShowBoxes((v) => !v)}
          >
            <Eye size={13} /> 红框
          </button>
          <button
            className={`btn btn-sm ${drawMode ? "btn-warn" : ""}`}
            onClick={() => setDrawMode((v) => !v)}
            title="在原图上拖拽画框，新增块或直接发给云端 VLM 识别"
          >
            <Crosshair size={13} /> {drawMode ? "拖拽画框中..." : "拉框精修"}
          </button>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 4 }}>
          <button className="btn btn-sm" onClick={() => setZoom((z) => Math.max(50, z - 15))}>
            <ZoomOut size={13} />
          </button>
          <span style={{ minWidth: 38, textAlign: "center", fontSize: 12 }}>{zoom}%</span>
          <button className="btn btn-sm" onClick={() => setZoom((z) => Math.min(220, z + 15))}>
            <ZoomIn size={13} />
          </button>
        </div>
      </div>

      <div className="scan-viewport">
        <div
          ref={stageRef}
          className="scan-stage"
          style={{ width: baseWidthPx, cursor: drawMode ? "crosshair" : "default" }}
          onMouseDown={handleMouseDown}
          onMouseMove={handleMouseMove}
          onMouseUp={handleMouseUp}
        >
          <img src={api.pageImageUrl(projectId, pageIndex, variant)} alt={`Page ${pageIndex + 1}`} />

          {showBoxes &&
            blocks.map((blk) => {
              const isSelected = blk.id === selectedBlockId;
              const isAnom = anomalyBlockIds.has(blk.id);
              const color = BLOCK_COLORS[blk.type] || "#1d4ed8";
              return (
                <div
                  key={blk.id}
                  className={`bbox-rect ${isSelected ? "selected" : ""} ${isAnom ? "anomaly" : ""}`}
                  style={{
                    left: `${blk.bbox.x0 * 100}%`,
                    top: `${blk.bbox.y0 * 100}%`,
                    width: `${Math.max(0.01, blk.bbox.x1 - blk.bbox.x0) * 100}%`,
                    height: `${Math.max(0.01, blk.bbox.y1 - blk.bbox.y0) * 100}%`,
                    borderColor: isSelected ? "#dc2626" : isAnom ? "#d97706" : color,
                  }}
                  onClick={(e) => {
                    if (drawMode) return;
                    e.stopPropagation();
                    onSelectBlock(blk.id);
                  }}
                >
                  {(isSelected || isAnom) && (
                    <span className="bbox-tag" style={{ background: isSelected ? "#dc2626" : "#b45309" }}>
                      {BLOCK_LABELS[blk.type] || blk.type}
                      {blk.source === "cloud_vlm" ? " · AI" : ""}
                    </span>
                  )}
                </div>
              );
            })}

          {drawBoxStyle && <div className="draw-rect" style={drawBoxStyle} />}
        </div>
      </div>
    </div>
  );
};
