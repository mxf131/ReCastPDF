import React, { useEffect, useRef, useState } from "react";
import { Eye, Layers, RefreshCw, ZoomIn, ZoomOut } from "lucide-react";
import { api } from "../api/client";
import type { AnomalyFlag, BlockIR } from "../types/ir";

interface Props {
  projectId: string;
  pageIndex: number;
  previewRev: number;
  forceRefresh?: boolean;
  blocks: BlockIR[];
  anomalies: AnomalyFlag[];
  selectedBlockId: string | null;
  onSelectBlock: (blockId: string | null) => void;
  onRefreshPreview: () => void;
}

export const OverlayDiffPane: React.FC<Props> = ({
  projectId,
  pageIndex,
  previewRev,
  forceRefresh = false,
  blocks,
  anomalies,
  selectedBlockId,
  onSelectBlock,
  onRefreshPreview,
}) => {
  const [mode, setMode] = useState<"diff" | "blend">("diff");
  const [opacity, setOpacity] = useState<number>(50);
  const [zoom, setZoom] = useState<number>(100);
  const [showBoxes, setShowBoxes] = useState<boolean>(true);
  const [alignScore, setAlignScore] = useState<string | null>(null);
  const [loading, setLoading] = useState<boolean>(true);

  const canvasRef = useRef<HTMLCanvasElement>(null);
  const scanImgRef = useRef<HTMLImageElement | null>(null);
  const vecImgRef = useRef<HTMLImageElement | null>(null);

  const anomalyBlockIds = new Set(anomalies.map((a) => a.block_id).filter(Boolean) as string[]);

  const redraw = () => {
    const canvas = canvasRef.current;
    const scanImg = scanImgRef.current;
    const vecImg = vecImgRef.current;
    if (!canvas || !scanImg || !vecImg) return;

    const w = vecImg.naturalWidth || 1240;
    const h = vecImg.naturalHeight || 1754;
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext("2d", { willReadFrequently: true });
    if (!ctx) return;

    if (mode === "blend") {
      ctx.globalAlpha = 1.0;
      ctx.drawImage(scanImg, 0, 0, w, h);
      ctx.globalAlpha = opacity / 100;
      ctx.drawImage(vecImg, 0, 0, w, h);
      ctx.globalAlpha = 1.0;
      return;
    }

    // Red/Blue pixel diff:
    // - Original scan ink only -> Red
    // - Vector PDF ink only -> Blue
    // - Exact overlap -> Dark Black; white paper -> White
    const offA = document.createElement("canvas");
    offA.width = w;
    offA.height = h;
    const ctxA = offA.getContext("2d", { willReadFrequently: true });
    const offB = document.createElement("canvas");
    offB.width = w;
    offB.height = h;
    const ctxB = offB.getContext("2d", { willReadFrequently: true });
    if (!ctxA || !ctxB) return;

    ctxA.drawImage(scanImg, 0, 0, w, h);
    ctxB.drawImage(vecImg, 0, 0, w, h);
    const dataA = ctxA.getImageData(0, 0, w, h).data;
    const dataB = ctxB.getImageData(0, 0, w, h).data;

    const out = ctx.createImageData(w, h);
    const dst = out.data;
    for (let i = 0; i < dst.length; i += 4) {
      const gScan = (dataA[i] * 77 + dataA[i + 1] * 150 + dataA[i + 2] * 29) >> 8;
      const gVec = (dataB[i] * 77 + dataB[i + 1] * 150 + dataB[i + 2] * 29) >> 8;
      // Red channel keeps vector brightness (so scan-only ink turns RED: R high, G/B low)
      // Blue channel keeps scan brightness (so vector-only ink turns BLUE: B high, R/G low)
      dst[i] = gVec;
      dst[i + 1] = gScan < gVec ? gScan : gVec;
      dst[i + 2] = gScan;
      dst[i + 3] = 255;
    }
    ctx.putImageData(out, 0, 0);
  };

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    const scanUrl = api.pageImageUrl(projectId, pageIndex, "clean");
    const vecUrl = api.pagePreviewPngUrl(projectId, pageIndex, previewRev, forceRefresh);

    const loadImg = (url: string) =>
      new Promise<HTMLImageElement>((resolve, reject) => {
        const img = new Image();
        img.crossOrigin = "anonymous";
        img.onload = () => resolve(img);
        img.onerror = reject;
        img.src = url;
      });

    Promise.all([
      loadImg(scanUrl),
      fetch(vecUrl).then(async (resp) => {
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        const sc = resp.headers.get("X-PDF2R-Alignment-Score");
        if (!cancelled) setAlignScore(sc);
        const blob = await resp.blob();
        const objUrl = URL.createObjectURL(blob);
        try {
          return await loadImg(objUrl);
        } finally {
          URL.revokeObjectURL(objUrl);
        }
      }),
    ])
      .then(([sImg, vImg]) => {
        if (cancelled) return;
        scanImgRef.current = sImg;
        vecImgRef.current = vImg;
        setLoading(false);
        redraw();
      })
      .catch(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [projectId, pageIndex, previewRev, forceRefresh]);

  useEffect(() => {
    redraw();
  }, [mode, opacity]);

  const stageWidth = Math.round(760 * (zoom / 100));

  return (
    <div className="pane" style={{ gridColumn: "span 2", borderRight: "none" }}>
      <div className="pane-header">
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <strong>
            <Layers size={13} style={{ verticalAlign: -2 }} /> 叠图透视验收（原图 vs 重排矢量）
          </strong>
          <button
            className={`btn btn-sm ${mode === "diff" ? "btn-active" : ""}`}
            onClick={() => setMode("diff")}
          >
            红蓝差值（原图红 / 矢量蓝 / 重合黑）
          </button>
          <button
            className={`btn btn-sm ${mode === "blend" ? "btn-active" : ""}`}
            onClick={() => setMode("blend")}
          >
            半透明叠图
          </button>
          {mode === "blend" && (
            <label style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 12 }}>
              矢量透明度 {opacity}%
              <input
                type="range"
                min={0}
                max={100}
                value={opacity}
                onChange={(e) => setOpacity(Number(e.target.value))}
                style={{ width: 100 }}
              />
            </label>
          )}
          {alignScore && (
            <span className="status-tag status-ready">版面重合度 {Math.round(Number(alignScore) * 100)}%</span>
          )}
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
          <button
            className={`btn btn-sm ${showBoxes ? "btn-active" : ""}`}
            onClick={() => setShowBoxes((v) => !v)}
          >
            <Eye size={13} /> 红框
          </button>
          <button className="btn btn-sm" onClick={() => setZoom((z) => Math.max(55, z - 15))}>
            <ZoomOut size={13} />
          </button>
          <span style={{ minWidth: 38, textAlign: "center", fontSize: 12 }}>{zoom}%</span>
          <button className="btn btn-sm" onClick={() => setZoom((z) => Math.min(220, z + 15))}>
            <ZoomIn size={13} />
          </button>
          <button className="btn btn-sm" onClick={onRefreshPreview} title="刷新叠图">
            <RefreshCw size={13} />
          </button>
        </div>
      </div>

      <div className="scan-viewport">
        {loading ? (
          <div style={{ padding: 40, color: "var(--text-muted)" }}>正在生成同比例像素叠图...</div>
        ) : (
          <div className="scan-stage" style={{ width: stageWidth }}>
            <canvas ref={canvasRef} style={{ width: "100%", height: "auto", display: "block" }} />
            {showBoxes &&
              blocks.map((blk) => {
                const isSelected = blk.id === selectedBlockId;
                const isAnom = anomalyBlockIds.has(blk.id);
                return (
                  <div
                    key={blk.id}
                    className={`bbox-rect ${isSelected ? "selected" : ""} ${isAnom ? "anomaly" : ""}`}
                    style={{
                      left: `${blk.bbox.x0 * 100}%`,
                      top: `${blk.bbox.y0 * 100}%`,
                      width: `${Math.max(0.01, blk.bbox.x1 - blk.bbox.x0) * 100}%`,
                      height: `${Math.max(0.01, blk.bbox.y1 - blk.bbox.y0) * 100}%`,
                    }}
                    onClick={(e) => {
                      e.stopPropagation();
                      onSelectBlock(blk.id);
                    }}
                  />
                );
              })}
          </div>
        )}
      </div>
    </div>
  );
};
