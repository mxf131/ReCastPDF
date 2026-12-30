import React, { useEffect, useRef, useState } from "react";
import { Crosshair, Eye, Minus, ZoomIn, ZoomOut } from "lucide-react";
import { api } from "../api/client";
import type { AnomalyFlag, BBox, BlockIR, VectorGraphicIR } from "../types/ir";

interface Props {
  projectId: string;
  pageIndex: number;
  imageRev?: number;
  blocks: BlockIR[];
  graphics?: VectorGraphicIR[];
  anomalies: AnomalyFlag[];
  selectedBlockId: string | null;
  zoom: number;
  onZoomChange: (nextZoom: number) => void;
  syncScrollRatio?: number;
  onScrollRatioChange?: (ratio: number) => void;
  onSelectBlock: (blockId: string | null) => void;
  onDrawRegionComplete: (bbox: BBox) => void;
  onUpdateBlockBBox?: (blockId: string, bbox: BBox) => void;
  onDeleteGraphic?: (graphicId: string) => void;
}

type HandleMode = "move" | "nw" | "n" | "ne" | "e" | "se" | "s" | "sw" | "w";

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

const HANDLES: { mode: Exclude<HandleMode, "move">; style: React.CSSProperties; cursor: string }[] = [
  { mode: "nw", style: { top: -5, left: -5 }, cursor: "nwse-resize" },
  { mode: "n", style: { top: -5, left: "calc(50% - 4px)" }, cursor: "ns-resize" },
  { mode: "ne", style: { top: -5, right: -5 }, cursor: "nesw-resize" },
  { mode: "e", style: { top: "calc(50% - 4px)", right: -5 }, cursor: "ew-resize" },
  { mode: "se", style: { bottom: -5, right: -5 }, cursor: "nwse-resize" },
  { mode: "s", style: { bottom: -5, left: "calc(50% - 4px)" }, cursor: "ns-resize" },
  { mode: "sw", style: { bottom: -5, left: -5 }, cursor: "nesw-resize" },
  { mode: "w", style: { top: "calc(50% - 4px)", left: -5 }, cursor: "ew-resize" },
];

const clamp01 = (v: number) => Math.max(0, Math.min(1, v));

export const ScanCanvas: React.FC<Props> = ({
  projectId,
  pageIndex,
  imageRev = 0,
  blocks,
  graphics = [],
  anomalies,
  selectedBlockId,
  zoom,
  onZoomChange,
  syncScrollRatio,
  onScrollRatioChange,
  onSelectBlock,
  onDrawRegionComplete,
  onUpdateBlockBBox,
  onDeleteGraphic,
}) => {
  const [variant, setVariant] = useState<"clean" | "raw">("clean");
  const [showBoxes, setShowBoxes] = useState<boolean>(true);
  const [showGraphics, setShowGraphics] = useState<boolean>(false);
  const [drawMode, setDrawMode] = useState<boolean>(false);
  const [dragStart, setDragStart] = useState<{ x: number; y: number } | null>(null);
  const [dragCurr, setDragCurr] = useState<{ x: number; y: number } | null>(null);
  const [editDrag, setEditDrag] = useState<{
    blockId: string;
    mode: HandleMode;
    startPt: { x: number; y: number };
    orig: BBox;
    curr: BBox;
  } | null>(null);

  const stageRef = useRef<HTMLDivElement>(null);
  const viewportRef = useRef<HTMLDivElement>(null);
  const suppressScrollRef = useRef<boolean>(false);

  const anomalyBlockIds = new Set(anomalies.map((a) => a.block_id).filter(Boolean) as string[]);

  useEffect(() => {
    if (syncScrollRatio === undefined) return;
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
  }, [syncScrollRatio]);

  const toNorm = (e: React.MouseEvent): { x: number; y: number } | null => {
    const el = stageRef.current;
    if (!el) return null;
    const rect = el.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return null;
    return {
      x: clamp01((e.clientX - rect.left) / rect.width),
      y: clamp01((e.clientY - rect.top) / rect.height),
    };
  };

  const handleMouseDown = (e: React.MouseEvent) => {
    if (!drawMode) return;
    const pt = toNorm(e);
    if (!pt) return;
    setDragStart(pt);
    setDragCurr(pt);
  };

  const startEditDrag = (e: React.MouseEvent, blk: BlockIR, mode: HandleMode) => {
    if (drawMode || !onUpdateBlockBBox) return;
    e.stopPropagation();
    const pt = toNorm(e);
    if (!pt) return;
    setEditDrag({
      blockId: blk.id,
      mode,
      startPt: pt,
      orig: { ...blk.bbox },
      curr: { ...blk.bbox },
    });
  };

  const handleMouseMove = (e: React.MouseEvent) => {
    const pt = toNorm(e);
    if (!pt) return;

    if (editDrag) {
      const dx = pt.x - editDrag.startPt.x;
      const dy = pt.y - editDrag.startPt.y;
      const o = editDrag.orig;
      const minSize = 0.012;
      let { x0, y0, x1, y1 } = o;

      if (editDrag.mode === "move") {
        const w = o.x1 - o.x0;
        const h = o.y1 - o.y0;
        x0 = Math.max(0, Math.min(1 - w, o.x0 + dx));
        y0 = Math.max(0, Math.min(1 - h, o.y0 + dy));
        x1 = x0 + w;
        y1 = y0 + h;
      } else {
        if (editDrag.mode.includes("w")) x0 = Math.min(o.x1 - minSize, clamp01(o.x0 + dx));
        if (editDrag.mode.includes("e")) x1 = Math.max(o.x0 + minSize, clamp01(o.x1 + dx));
        if (editDrag.mode.includes("n")) y0 = Math.min(o.y1 - minSize, clamp01(o.y0 + dy));
        if (editDrag.mode.includes("s")) y1 = Math.max(o.y0 + minSize, clamp01(o.y1 + dy));
      }

      setEditDrag({ ...editDrag, curr: { x0, y0, x1, y1 } });
      return;
    }

    if (drawMode && dragStart) {
      setDragCurr(pt);
    }
  };

  const finishInteraction = () => {
    if (editDrag) {
      const { blockId, orig, curr } = editDrag;
      setEditDrag(null);
      const changed =
        Math.abs(orig.x0 - curr.x0) > 0.002 ||
        Math.abs(orig.y0 - curr.y0) > 0.002 ||
        Math.abs(orig.x1 - curr.x1) > 0.002 ||
        Math.abs(orig.y1 - curr.y1) > 0.002;
      if (changed && onUpdateBlockBBox) {
        onUpdateBlockBBox(blockId, curr);
      }
      return;
    }

    if (drawMode && dragStart && dragCurr) {
      const x0 = Math.min(dragStart.x, dragCurr.x);
      const y0 = Math.min(dragStart.y, dragCurr.y);
      const x1 = Math.max(dragStart.x, dragCurr.x);
      const y1 = Math.max(dragStart.y, dragCurr.y);
      setDragStart(null);
      setDragCurr(null);
      if (x1 - x0 > 0.015 && y1 - y0 > 0.012) {
        setDrawMode(false);
        onDrawRegionComplete({ x0, y0, x1, y1 });
      }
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
  const imgSrc = `${api.pageImageUrl(projectId, pageIndex, variant)}&r=${imageRev}`;

  return (
    <div className="pane">
      <div className="pane-header">
        <div style={{ display: "flex", alignItems: "center", gap: 5, flexWrap: "wrap" }}>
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
          {graphics.length > 0 && (
            <button
              className={`btn btn-sm ${showGraphics ? "btn-active" : ""}`}
              onClick={() => setShowGraphics((v) => !v)}
              title="显示检测到的装饰横线与矩形框，点击可删除误检线条"
            >
              <Minus size={13} /> 线条({graphics.length})
            </button>
          )}
          <button
            className={`btn btn-sm ${drawMode ? "btn-warn" : ""}`}
            onClick={() => setDrawMode((v) => !v)}
            title="在原图上拖拽画框，可离线裁图/新建块或云端 AI 识别"
          >
            <Crosshair size={13} /> {drawMode ? "拖拽画框中..." : "拉框新增"}
          </button>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 4 }}>
          <button className="btn btn-sm" onClick={() => onZoomChange(Math.max(50, zoom - 15))}>
            <ZoomOut size={13} />
          </button>
          <span style={{ minWidth: 38, textAlign: "center", fontSize: 12 }}>{zoom}%</span>
          <button className="btn btn-sm" onClick={() => onZoomChange(Math.min(220, zoom + 15))}>
            <ZoomIn size={13} />
          </button>
        </div>
      </div>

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
        <div
          ref={stageRef}
          className="scan-stage"
          style={{ width: baseWidthPx, cursor: drawMode ? "crosshair" : "default" }}
          onMouseDown={handleMouseDown}
          onMouseMove={handleMouseMove}
          onMouseUp={finishInteraction}
          onMouseLeave={finishInteraction}
        >
          <img src={imgSrc} alt={`Page ${pageIndex + 1}`} />

          {showGraphics &&
            graphics.map((g) => (
              <div
                key={g.id}
                className="graphic-rect"
                title={`装饰图形 (${g.kind}) · 点击删除该误检线条`}
                style={{
                  left: `${g.bbox.x0 * 100}%`,
                  top: `${g.bbox.y0 * 100}%`,
                  width: `${Math.max(0.015, g.bbox.x1 - g.bbox.x0) * 100}%`,
                  height: `${Math.max(0.008, g.bbox.y1 - g.bbox.y0) * 100}%`,
                }}
                onClick={(e) => {
                  e.stopPropagation();
                  if (onDeleteGraphic && window.confirm("确认删除该检测到的装饰线条/矩形框？")) {
                    onDeleteGraphic(g.id);
                  }
                }}
              />
            ))}

          {showBoxes &&
            blocks.map((blk) => {
              const isSelected = blk.id === selectedBlockId;
              const isAnom = anomalyBlockIds.has(blk.id);
              const color = BLOCK_COLORS[blk.type] || "#1d4ed8";
              const bb = editDrag && editDrag.blockId === blk.id ? editDrag.curr : blk.bbox;
              return (
                <div
                  key={blk.id}
                  className={`bbox-rect ${isSelected ? "selected" : ""} ${isAnom ? "anomaly" : ""}`}
                  style={{
                    left: `${bb.x0 * 100}%`,
                    top: `${bb.y0 * 100}%`,
                    width: `${Math.max(0.01, bb.x1 - bb.x0) * 100}%`,
                    height: `${Math.max(0.01, bb.y1 - bb.y0) * 100}%`,
                    borderColor: isSelected ? "#dc2626" : isAnom ? "#d97706" : color,
                    cursor: isSelected && !drawMode && onUpdateBlockBBox ? "move" : "pointer",
                  }}
                  onMouseDown={(e) => {
                    if (isSelected && !drawMode && onUpdateBlockBBox) {
                      startEditDrag(e, blk, "move");
                    }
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
                  {isSelected &&
                    !drawMode &&
                    onUpdateBlockBBox &&
                    HANDLES.map((h) => (
                      <div
                        key={h.mode}
                        className="bbox-handle"
                        style={{ ...h.style, cursor: h.cursor }}
                        onMouseDown={(e) => startEditDrag(e, blk, h.mode)}
                      />
                    ))}
                </div>
              );
            })}

          {drawBoxStyle && <div className="draw-rect" style={drawBoxStyle} />}
        </div>
      </div>
    </div>
  );
};
