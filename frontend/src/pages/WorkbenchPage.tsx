import React, { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  ArrowLeft,
  BookOpen,
  ChevronLeft,
  ChevronRight,
  Columns2,
  Download,
  Filter,
  Layers,
  Loader2,
  Sparkles,
} from "lucide-react";
import { api } from "../api/client";
import { BlockEditorDrawer } from "../components/BlockEditorDrawer";
import { OverlayDiffPane } from "../components/OverlayDiffPane";
import { PdfPreviewPane } from "../components/PdfPreviewPane";
import { ScanCanvas } from "../components/ScanCanvas";
import type { BBox, BlockIR, PageIR, PageLayoutMode, ProjectSummary, StandardMeta } from "../types/ir";

interface Props {
  projectId: string;
  onBack: () => void;
}

export const WorkbenchPage: React.FC<Props> = ({ projectId, onBack }) => {
  const [project, setProject] = useState<ProjectSummary | null>(null);
  const [pageIndex, setPageIndex] = useState<number>(0);
  const [pageIR, setPageIR] = useState<PageIR | null>(null);
  const [viewMode, setViewMode] = useState<"split" | "overlay">("split");
  const [availableFamilies, setAvailableFamilies] = useState<string[]>([]);
  const [selectedBlockId, setSelectedBlockId] = useState<string | null>(null);
  const [showCoverEditor, setShowCoverEditor] = useState<boolean>(false);
  const [onlyAnomalies, setOnlyAnomalies] = useState<boolean>(false);
  const [previewRev, setPreviewRev] = useState<number>(1);
  const [saving, setSaving] = useState(false);
  const [refining, setRefining] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [toast, setToast] = useState<string | null>(null);
  const [pendingDrawnBox, setPendingDrawnBox] = useState<BBox | null>(null);
  const [drawnTargetType, setDrawnTargetType] = useState<string>("paragraph");

  const notify = (msg: string) => {
    setToast(msg);
    window.setTimeout(() => setToast((curr) => (curr === msg ? null : curr)), 4500);
  };

  const loadProject = useCallback(async () => {
    const p = await api.getProject(projectId);
    setProject(p);
    return p;
  }, [projectId]);

  const loadPage = useCallback(
    async (idx: number) => {
      const ir = await api.getPageIR(projectId, idx);
      setPageIR(ir);
      setSelectedBlockId(null);
      setShowCoverEditor(ir.layout_mode === "cover");
      setPreviewRev((r) => r + 1);
    },
    [projectId]
  );

  useEffect(() => {
    api
      .getFonts()
      .then((res) => setAvailableFamilies(res.available_families))
      .catch(() => {});
    loadProject()
      .then((p) => {
        if (p.pages && p.pages.length > 0) {
          loadPage(0);
        }
      })
      .catch((e) => notify(`加载项目失败: ${e}`));
  }, [loadProject, loadPage]);

  const switchPage = (idx: number) => {
    if (!project?.pages) return;
    const clamped = Math.max(0, Math.min(project.pages.length - 1, idx));
    setPageIndex(clamped);
    loadPage(clamped).catch((e) => notify(`加载页面失败: ${e}`));
  };

  const persistPageIR = async (nextIR: PageIR, msg = "已保存并秒级刷新预览") => {
    setSaving(true);
    try {
      const saved = await api.savePageIR(projectId, pageIndex, nextIR);
      setPageIR(saved);
      setPreviewRev((r) => r + 1);
      await loadProject();
      notify(msg);
    } catch (e) {
      notify(`保存失败: ${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setSaving(false);
    }
  };

  const handleSaveBlock = async (updatedBlock: BlockIR) => {
    if (!pageIR) return;
    const blocks = pageIR.blocks.map((b) =>
      b.id === updatedBlock.id ? { ...updatedBlock, source: "manual" as const } : b
    );
    await persistPageIR({ ...pageIR, blocks });
  };

  const handleDeleteBlock = async (blockId: string) => {
    if (!pageIR) return;
    const blocks = pageIR.blocks.filter((b) => b.id !== blockId);
    setSelectedBlockId(null);
    await persistPageIR({ ...pageIR, blocks }, "已删除块并刷新预览");
  };

  const handleApplyStyleBrush = async (scope: "page" | "document", block: BlockIR) => {
    setSaving(true);
    try {
      const res = await api.applyStyleBrush(projectId, {
        scope,
        page_index: scope === "page" ? pageIndex : undefined,
        target_block_type: block.type,
        heading_level: block.type === "heading" ? block.heading_level : undefined,
        style: block.style,
      });
      await loadPage(pageIndex);
      notify(`样式刷已同步至 ${res.touched_pages} 页共 ${res.updated_blocks} 个同类块`);
    } catch (e) {
      notify(`样式刷执行失败: ${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setSaving(false);
    }
  };

  const handleLayoutModeChange = async (mode: PageLayoutMode) => {
    if (!pageIR) return;
    await persistPageIR(
      { ...pageIR, layout_mode: mode, show_header_footer: mode !== "cover" },
      `页面模式已切换为 ${mode}`
    );
    setShowCoverEditor(mode === "cover");
  };

  const handleRefineBlock = async (block: BlockIR) => {
    setRefining(true);
    try {
      const res = await api.refinePage(projectId, pageIndex, {
        mode: "region",
        block_id: block.id,
        target_type: block.type,
      });
      setPageIR(res.page);
      setPreviewRev((r) => r + 1);
      await loadProject();
      notify("云端 VLM 局部精修完成并已实时刷新预览");
    } catch (e) {
      notify(`云端精修失败: ${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setRefining(false);
    }
  };

  const handleRefineFullPage = async () => {
    setRefining(true);
    try {
      const res = await api.refinePage(projectId, pageIndex, { mode: "full_page" });
      setPageIR(res.page);
      if (res.meta && project) setProject({ ...project, meta: res.meta });
      setPreviewRev((r) => r + 1);
      await loadProject();
      notify("整页云端 VLM 重识别完成");
    } catch (e) {
      notify(`整页重识别失败: ${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setRefining(false);
    }
  };

  const handleRefineCover = async () => {
    setRefining(true);
    try {
      const res = await api.refinePage(projectId, pageIndex, {
        mode: "region",
        bbox: { x0: 0.02, y0: 0.02, x1: 0.98, y1: 0.98 },
        target_type: "cover",
      });
      setPageIR(res.page);
      if (res.meta && project) setProject({ ...project, meta: res.meta });
      setPreviewRev((r) => r + 1);
      notify("云端 VLM 封面元数据提取完成");
    } catch (e) {
      notify(`封面精修失败: ${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setRefining(false);
    }
  };

  const handleSubmitDrawnRegion = async () => {
    if (!pendingDrawnBox) return;
    setRefining(true);
    try {
      const res = await api.refinePage(projectId, pageIndex, {
        mode: "region",
        bbox: pendingDrawnBox,
        target_type: drawnTargetType,
      });
      setPageIR(res.page);
      setPendingDrawnBox(null);
      setPreviewRev((r) => r + 1);
      await loadProject();
      notify("框选区域云端精修已添加至本页");
    } catch (e) {
      notify(`框选区域识别失败: ${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setRefining(false);
    }
  };

  const handleReextractFigure = async (blockId: string, autoVectorize: boolean) => {
    setSaving(true);
    try {
      const res = await api.reextractFigure(projectId, pageIndex, blockId, autoVectorize);
      setPageIR(res.page);
      setPreviewRev((r) => r + 1);
      notify("插图已重新裁切增强与矢量化");
    } catch (e) {
      notify(`插图处理失败: ${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setSaving(false);
    }
  };

  const handleSaveMeta = async (updatedMeta: StandardMeta) => {
    setSaving(true);
    try {
      const res = await api.updateMeta(projectId, updatedMeta);
      if (project) setProject({ ...project, meta: res.meta });
      setPreviewRev((r) => r + 1);
      notify("标准封面与页眉元数据已更新");
    } catch (e) {
      notify(`保存元数据失败: ${e}`);
    } finally {
      setSaving(false);
    }
  };

  const handleExport = async () => {
    setExporting(true);
    try {
      const res = await api.exportPdf(projectId);
      notify(
        `整本导出成功：${res.actual_pages}/${res.expected_pages} 页（1:1 锁页${
          res.page_lock_verified ? "通过" : "异常"
        }，书签 ${res.bookmark_count} 条）`
      );
      window.open(res.download_url, "_blank");
    } catch (e) {
      notify(`导出失败: ${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setExporting(false);
    }
  };

  if (!project || !pageIR) {
    return (
      <div style={{ padding: 48, textAlign: "center", color: "var(--text-muted)" }}>
        <Loader2 size={22} /> 正在加载校对工作台...
      </div>
    );
  }

  const allPages = project.pages || [];
  const visiblePages = onlyAnomalies ? allPages.filter((p) => p.anomaly_count > 0 || p.has_overflow) : allPages;
  const selectedBlock = pageIR.blocks.find((b) => b.id === selectedBlockId) || null;
  const drawerOpen = Boolean(selectedBlock || showCoverEditor);

  return (
    <div className="workbench-root">
      <div className="wb-toolbar">
        <div className="wb-toolbar-group">
          <button className="btn btn-sm" onClick={onBack}>
            <ArrowLeft size={14} /> 返回列表
          </button>
          <strong style={{ maxWidth: 220, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
            {project.meta.standard_code || project.name}
          </strong>
          <button className="btn btn-sm" onClick={() => switchPage(pageIndex - 1)} disabled={pageIndex <= 0}>
            <ChevronLeft size={14} />
          </button>
          <span style={{ fontSize: 12.5, fontWeight: 600 }}>
            第 {pageIndex + 1} / {allPages.length} 页
            {pageIR.display_page_num ? `（标号 ${pageIR.display_page_num}）` : ""}
            {pageIR.orientation === "landscape" ? " · 横版" : ""}
          </span>
          <button
            className="btn btn-sm"
            onClick={() => switchPage(pageIndex + 1)}
            disabled={pageIndex >= allPages.length - 1}
          >
            <ChevronRight size={14} />
          </button>
        </div>

        <div className="wb-toolbar-group">
          <button
            className={`btn btn-sm ${viewMode === "split" ? "btn-active" : ""}`}
            onClick={() => setViewMode("split")}
            title="左右分屏：左侧原图 + 右侧矢量 PDF"
          >
            <Columns2 size={13} /> 左右对照
          </button>
          <button
            className={`btn btn-sm ${viewMode === "overlay" ? "btn-active" : ""}`}
            onClick={() => setViewMode("overlay")}
            title="叠图透视 / 红蓝像素差值验收对齐精度"
          >
            <Layers size={13} /> 叠图对比
          </button>

          <select
            className="select"
            style={{ width: 152, padding: "4px 6px", fontSize: 12.5 }}
            value={pageIR.layout_mode}
            onChange={(e) => handleLayoutModeChange(e.target.value as PageLayoutMode)}
            title="切换本页排版模式"
          >
            <option value="facsimile">原样行级复刻 (默认)</option>
            <option value="cover">标准封面模板</option>
            <option value="gbt_flow">GB/T 1.1 规范流式</option>
            <option value="anchored">块坐标定位兜底</option>
          </select>

          <button
            className="btn btn-sm"
            onClick={() => {
              setSelectedBlockId(null);
              setShowCoverEditor(true);
            }}
          >
            <BookOpen size={13} /> 封面/页眉
          </button>

          <button className="btn btn-sm btn-warn" onClick={handleRefineFullPage} disabled={refining}>
            {refining ? <Loader2 size={13} /> : <Sparkles size={13} />} 整页 AI
          </button>

          <button className="btn btn-sm btn-primary" onClick={handleExport} disabled={exporting}>
            <Download size={13} /> {exporting ? "整本编译中..." : "导出高清矢量 PDF"}
          </button>
        </div>
      </div>

      {toast && (
        <div
          style={{
            background: "#1e293b",
            color: "#f8fafc",
            padding: "6px 14px",
            fontSize: 12.5,
            textAlign: "center",
          }}
        >
          {toast}
        </div>
      )}

      <div className={`wb-main ${drawerOpen ? "with-drawer" : ""}`}>
        <div className="page-rail">
          <div className="page-rail-header">
            <button
              className={`btn btn-sm ${onlyAnomalies ? "btn-warn" : ""}`}
              style={{ width: "100%", justifyContent: "center" }}
              onClick={() => setOnlyAnomalies((v) => !v)}
            >
              <Filter size={12} /> {onlyAnomalies ? `仅看异常 (${visiblePages.length})` : `全部页面 (${allPages.length})`}
            </button>
          </div>
          <div className="page-rail-list">
            {visiblePages.map((p) => {
              const hasAnom = p.anomaly_count > 0 || p.has_overflow;
              return (
                <div
                  key={p.page_index}
                  className={`page-item ${p.page_index === pageIndex ? "active" : ""} ${hasAnom ? "has-anomaly" : ""}`}
                  onClick={() => switchPage(p.page_index)}
                >
                  <span>
                    P{p.page_index + 1}
                    {p.display_page_num ? ` (${p.display_page_num})` : ""}
                  </span>
                  {hasAnom && <AlertTriangle size={12} color="#b45309" />}
                </div>
              );
            })}
          </div>
        </div>

        {viewMode === "overlay" ? (
          <OverlayDiffPane
            projectId={projectId}
            pageIndex={pageIndex}
            previewRev={previewRev}
            blocks={pageIR.blocks}
            anomalies={pageIR.anomalies}
            selectedBlockId={selectedBlockId}
            onSelectBlock={(id) => {
              setSelectedBlockId(id);
              if (id) setShowCoverEditor(false);
            }}
            onRefreshPreview={() => setPreviewRev((r) => r + 1)}
          />
        ) : (
          <>
            <ScanCanvas
              projectId={projectId}
              pageIndex={pageIndex}
              blocks={pageIR.blocks}
              anomalies={pageIR.anomalies}
              selectedBlockId={selectedBlockId}
              onSelectBlock={(id) => {
                setSelectedBlockId(id);
                if (id) setShowCoverEditor(false);
              }}
              onDrawRegionComplete={(bbox) => setPendingDrawnBox(bbox)}
            />

            <PdfPreviewPane
              projectId={projectId}
              page={pageIR}
              previewRev={previewRev}
              onRefreshPreview={() => setPreviewRev((r) => r + 1)}
              onUpdatePageTuning={(patch) => persistPageIR({ ...pageIR, ...patch }, "已更新本页排版微调参数")}
            />
          </>
        )}

        {drawerOpen && (
          <BlockEditorDrawer
            page={pageIR}
            meta={project.meta}
            selectedBlock={selectedBlock}
            availableFamilies={availableFamilies}
            saving={saving}
            refining={refining}
            onClose={() => {
              setSelectedBlockId(null);
              setShowCoverEditor(false);
            }}
            onSaveBlock={handleSaveBlock}
            onDeleteBlock={handleDeleteBlock}
            onRefineBlock={handleRefineBlock}
            onReextractFigure={handleReextractFigure}
            onSaveMeta={handleSaveMeta}
            onRefineCover={handleRefineCover}
            onApplyStyleBrush={handleApplyStyleBrush}
          />
        )}
      </div>

      {pendingDrawnBox && (
        <div className="modal-backdrop" onClick={() => setPendingDrawnBox(null)}>
          <div className="modal-card" style={{ width: 400 }} onClick={(e) => e.stopPropagation()}>
            <h4 style={{ margin: "0 0 12px" }}>对框选区域执行云端 VLM 识别</h4>
            <label className="field-label">选择该区域的国标元素类型</label>
            <select
              className="select"
              value={drawnTargetType}
              onChange={(e) => setDrawnTargetType(e.target.value)}
            >
              <option value="paragraph">正文段落</option>
              <option value="table">复杂表格（保留合并单元格）</option>
              <option value="formula">数学 / 化学公式 (LaTeX)</option>
              <option value="heading">章节标题</option>
              <option value="code">代码 / 报文块</option>
              <option value="cover">标准封面元数据</option>
            </select>
            <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 16 }}>
              <button className="btn btn-sm" onClick={() => setPendingDrawnBox(null)}>
                取消
              </button>
              <button className="btn btn-sm btn-primary" onClick={handleSubmitDrawnRegion} disabled={refining}>
                <Sparkles size={13} /> {refining ? "识别中..." : "立即识别并插入本页"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
