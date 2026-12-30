import React, { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  AlignLeft,
  ArrowLeft,
  BookOpen,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Columns2,
  Download,
  Filter,
  Layers,
  Loader2,
  Redo2,
  RotateCw,
  Search,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  Undo2,
  X,
} from "lucide-react";
import { api } from "../api/client";
import { BlockEditorDrawer } from "../components/BlockEditorDrawer";
import { OutlinePanel } from "../components/OutlinePanel";
import { OverlayDiffPane } from "../components/OverlayDiffPane";
import { PdfPreviewPane } from "../components/PdfPreviewPane";
import { QADashboardModal } from "../components/QADashboardModal";
import { ScanCanvas } from "../components/ScanCanvas";
import { SearchReplaceModal } from "../components/SearchReplaceModal";
import type { BBox, BlockIR, BlockType, PageIR, PageLayoutMode, ProjectSummary, StandardMeta } from "../types/ir";

interface Props {
  projectId: string;
  onBack: () => void;
}

export const WorkbenchPage: React.FC<Props> = ({ projectId, onBack }) => {
  const [project, setProject] = useState<ProjectSummary | null>(null);
  const [pageIndex, setPageIndex] = useState<number>(0);
  const [pageIR, setPageIR] = useState<PageIR | null>(null);
  const [viewMode, setViewMode] = useState<"split" | "overlay">("split");
  const [railTab, setRailTab] = useState<"pages" | "outline">("pages");
  const [availableFamilies, setAvailableFamilies] = useState<string[]>([]);
  const [selectedBlockId, setSelectedBlockId] = useState<string | null>(null);
  const [showCoverEditor, setShowCoverEditor] = useState<boolean>(false);
  const [onlyAnomalies, setOnlyAnomalies] = useState<boolean>(false);
  const [previewRev, setPreviewRev] = useState<number>(1);
  const [previewForceRefresh, setPreviewForceRefresh] = useState<boolean>(false);
  const [imageRev, setImageRev] = useState<number>(1);
  const [outlineRev, setOutlineRev] = useState<number>(1);
  const [zoom, setZoom] = useState<number>(100);
  const [syncScrollRatio, setSyncScrollRatio] = useState<number>(0);

  const [saving, setSaving] = useState(false);
  const [refining, setRefining] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [exportFmt, setExportFmt] = useState<"pdf" | "docx" | "markdown" | "sandwich_pdf" | "typst_zip">("pdf");
  const [toast, setToast] = useState<string | null>(null);
  const [drawerDirty, setDrawerDirty] = useState<boolean>(false);

  // Undo / Redo stacks scoped to current page
  const [undoStack, setUndoStack] = useState<PageIR[]>([]);
  const [redoStack, setRedoStack] = useState<PageIR[]>([]);

  // Modals
  const [searchOpen, setSearchOpen] = useState<boolean>(false);
  const [qaOpen, setQaOpen] = useState<boolean>(false);
  const [pagePropsOpen, setPagePropsOpen] = useState<boolean>(false);
  const [reprepOpts, setReprepOpts] = useState({
    rotate_deg: 0 as 0 | 90 | 180 | 270,
    deskew: true,
    remove_gray_watermark: true,
    remove_red_stamp: true,
    photo_enhance: false,
    auto_reparse: false,
    effort: "xhigh" as "flash" | "medium" | "high" | "xhigh",
  });
  const [pendingDrawnBox, setPendingDrawnBox] = useState<BBox | null>(null);
  const [drawnAction, setDrawnAction] = useState<"offline_figure" | "offline_block" | "cloud_vlm">("offline_block");
  const [drawnTargetType, setDrawnTargetType] = useState<string>("paragraph");
  const [drawnText, setDrawnText] = useState<string>("");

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
    async (idx: number, focusBlockId: string | null = null) => {
      const ir = await api.getPageIR(projectId, idx);
      setPageIR(ir);
      setSelectedBlockId(focusBlockId);
      setShowCoverEditor(focusBlockId ? false : ir.layout_mode === "cover");
      setPreviewForceRefresh(false);
      setPreviewRev((r) => r + 1);
      setUndoStack([]);
      setRedoStack([]);
      setDrawerDirty(false);
    },
    [projectId]
  );

  const triggerManualRefresh = useCallback(() => {
    setPreviewForceRefresh(true);
    setPreviewRev((r) => r + 1);
  }, []);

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

  const confirmLeaveDirty = () => {
    if (!drawerDirty) return true;
    return window.confirm("当前块有未保存的修改，确定放弃修改并切换吗？");
  };

  const switchPage = useCallback(
    (idx: number, focusBlockId: string | null = null) => {
      if (!project?.pages) return;
      if (!confirmLeaveDirty()) return;
      const clamped = Math.max(0, Math.min(project.pages.length - 1, idx));
      setPageIndex(clamped);
      loadPage(clamped, focusBlockId).catch((e) => notify(`加载页面失败: ${e}`));
    },
    [project, drawerDirty, loadPage]
  );

  const persistPageIR = useCallback(
    async (nextIR: PageIR, msg = "已保存并秒级刷新预览", recordUndo = true) => {
      setSaving(true);
      try {
        if (recordUndo && pageIR) {
          const snapshot: PageIR = JSON.parse(JSON.stringify(pageIR));
          setUndoStack((prev) => [...prev.slice(-29), snapshot]);
          setRedoStack([]);
        }
        const saved = await api.savePageIR(projectId, pageIndex, nextIR);
        setPageIR(saved);
        setPreviewForceRefresh(false);
        setPreviewRev((r) => r + 1);
        setOutlineRev((r) => r + 1);
        setDrawerDirty(false);
        await loadProject();
        notify(msg);
      } catch (e) {
        notify(`保存失败: ${e instanceof Error ? e.message : String(e)}`);
      } finally {
        setSaving(false);
      }
    },
    [pageIR, projectId, pageIndex, loadProject]
  );

  const handleUndo = useCallback(async () => {
    if (!pageIR || undoStack.length === 0 || saving) return;
    const prevSnapshot = undoStack[undoStack.length - 1];
    const currSnapshot: PageIR = JSON.parse(JSON.stringify(pageIR));
    setUndoStack((s) => s.slice(0, -1));
    setRedoStack((s) => [...s.slice(-29), currSnapshot]);
    await persistPageIR(prevSnapshot, "已撤销上一步修改", false);
  }, [pageIR, undoStack, saving, persistPageIR]);

  const handleRedo = useCallback(async () => {
    if (!pageIR || redoStack.length === 0 || saving) return;
    const nextSnapshot = redoStack[redoStack.length - 1];
    const currSnapshot: PageIR = JSON.parse(JSON.stringify(pageIR));
    setRedoStack((s) => s.slice(0, -1));
    setUndoStack((s) => [...s.slice(-29), currSnapshot]);
    await persistPageIR(nextSnapshot, "已重做修改", false);
  }, [pageIR, redoStack, saving, persistPageIR]);

  // Global keyboard shortcuts
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      const inInput = Boolean(
        target && (target.tagName === "INPUT" || target.tagName === "TEXTAREA" || target.tagName === "SELECT")
      );

      if ((e.ctrlKey || e.metaKey) && (e.key.toLowerCase() === "f" || e.key.toLowerCase() === "h")) {
        e.preventDefault();
        setSearchOpen(true);
        return;
      }
      if (!inInput && (e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") {
        e.preventDefault();
        if (e.shiftKey) handleRedo();
        else handleUndo();
        return;
      }
      if (e.altKey && e.key === "ArrowLeft") {
        e.preventDefault();
        switchPage(pageIndex - 1);
        return;
      }
      if (e.altKey && e.key === "ArrowRight") {
        e.preventDefault();
        switchPage(pageIndex + 1);
        return;
      }
      if (e.key === "Escape") {
        if (searchOpen) setSearchOpen(false);
        else if (pagePropsOpen) setPagePropsOpen(false);
        else if (pendingDrawnBox) setPendingDrawnBox(null);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [pageIndex, searchOpen, pagePropsOpen, pendingDrawnBox, handleUndo, handleRedo, switchPage]);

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

  const handleMoveBlockOrder = async (blockId: string, delta: -1 | 1) => {
    if (!pageIR) return;
    const ordered = [...pageIR.blocks].sort((a, b) => a.order - b.order);
    const idx = ordered.findIndex((b) => b.id === blockId);
    const targetIdx = idx + delta;
    if (idx < 0 || targetIdx < 0 || targetIdx >= ordered.length) return;
    const swapped = [...ordered];
    [swapped[idx], swapped[targetIdx]] = [swapped[targetIdx], swapped[idx]];
    const reindexed = swapped.map((b, i) => ({ ...b, order: i }));
    await persistPageIR({ ...pageIR, blocks: reindexed }, "已调整块阅读顺序");
  };

  const handleUpdateBlockBBox = async (blockId: string, nextBBox: BBox) => {
    if (!pageIR) return;
    const blocks = pageIR.blocks.map((b) => {
      if (b.id !== blockId) return b;
      const dx = nextBBox.x0 - b.bbox.x0;
      const dy = nextBBox.y0 - b.bbox.y0;
      const sx = (nextBBox.x1 - nextBBox.x0) / Math.max(0.005, b.bbox.x1 - b.bbox.x0);
      const sy = (nextBBox.y1 - nextBBox.y0) / Math.max(0.005, b.bbox.y1 - b.bbox.y0);
      const movedLines = b.lines.map((ln) => ({
        ...ln,
        bbox: {
          x0: Math.max(0, Math.min(1, nextBBox.x0 + (ln.bbox.x0 - b.bbox.x0) * sx)),
          y0: Math.max(0, Math.min(1, nextBBox.y0 + (ln.bbox.y0 - b.bbox.y0) * sy)),
          x1: Math.max(0, Math.min(1, nextBBox.x0 + (ln.bbox.x1 - b.bbox.x0) * sx)),
          y1: Math.max(0, Math.min(1, nextBBox.y0 + (ln.bbox.y1 - b.bbox.y0) * sy)),
        },
      }));
      void dx;
      void dy;
      return { ...b, bbox: nextBBox, lines: movedLines, source: "manual" as const };
    });
    await persistPageIR({ ...pageIR, blocks }, "已微调红框位置并刷新预览");
  };

  const handleDeleteGraphic = async (graphicId: string) => {
    if (!pageIR) return;
    const graphics = pageIR.graphics.filter((g) => g.id !== graphicId);
    await persistPageIR({ ...pageIR, graphics }, "已删除装饰线条并刷新预览");
  };

  const handleMarkReviewedAndNext = async () => {
    if (!pageIR || !project?.pages) return;
    await persistPageIR({ ...pageIR, status: "reviewed" }, `P${pageIndex + 1} 已标记为已审阅`, false);
    const nextAnom =
      project.pages.find((p) => p.page_index > pageIndex && (p.anomaly_count > 0 || p.has_overflow)) ||
      project.pages.find((p) => p.page_index < pageIndex && (p.anomaly_count > 0 || p.has_overflow));
    if (nextAnom) {
      setPageIndex(nextAnom.page_index);
      loadPage(nextAnom.page_index).catch(() => {});
    } else {
      notify("恭喜！全书已无其他待核对异常页");
    }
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
      await loadPage(pageIndex, block.id);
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
      setPreviewForceRefresh(false);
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
      setPreviewForceRefresh(false);
      setPreviewRev((r) => r + 1);
      setOutlineRev((r) => r + 1);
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
      setPreviewForceRefresh(false);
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
      if (drawnAction === "cloud_vlm") {
        const res = await api.refinePage(projectId, pageIndex, {
          mode: "region",
          bbox: pendingDrawnBox,
          target_type: drawnTargetType,
        });
        setPageIR(res.page);
        notify("框选区域云端精修已添加至本页");
      } else if (drawnAction === "offline_figure") {
        const res = await api.createBlock(projectId, pageIndex, {
          type: "figure",
          bbox: pendingDrawnBox,
          caption: drawnText,
          auto_vectorize: false,
        });
        setPageIR(res.page);
        setSelectedBlockId(String(res.block.id || ""));
        notify("已离线裁切插图并添加至本页");
      } else {
        const res = await api.createBlock(projectId, pageIndex, {
          type: drawnTargetType as BlockType,
          bbox: pendingDrawnBox,
          text: drawnText,
          caption: drawnTargetType === "table" ? drawnText : "",
          heading_level: drawnTargetType === "heading" ? 1 : null,
        });
        setPageIR(res.page);
        setSelectedBlockId(String(res.block.id || ""));
        notify("已离线新增内容块，可在右侧抽屉继续编辑");
      }
      setPendingDrawnBox(null);
      setDrawnText("");
      setPreviewForceRefresh(false);
      setPreviewRev((r) => r + 1);
      setOutlineRev((r) => r + 1);
      await loadProject();
    } catch (e) {
      notify(`新增区域失败: ${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setRefining(false);
    }
  };

  const handleReextractFigure = async (blockId: string, autoVectorize: boolean) => {
    setSaving(true);
    try {
      const res = await api.reextractFigure(projectId, pageIndex, blockId, autoVectorize);
      setPageIR(res.page);
      setPreviewForceRefresh(false);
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
      setPreviewForceRefresh(false);
      setPreviewRev((r) => r + 1);
      setDrawerDirty(false);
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
      const res = await api.exportFormat(projectId, exportFmt);
      notify(
        exportFmt === "pdf"
          ? `整本导出成功：${res.actual_pages}/${res.expected_pages} 页（1:1 锁页${
              res.page_lock_verified ? "通过" : "异常"
            }，书签 ${res.bookmark_count ?? 0} 条）`
          : `导出成功：${res.filename}`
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
            <ArrowLeft size={14} /> 返回
          </button>
          <strong style={{ maxWidth: 185, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
            {project.meta.standard_code || project.name}
          </strong>
          <button
            className="btn btn-sm"
            onClick={() => switchPage(pageIndex - 1)}
            disabled={pageIndex <= 0}
            title="上一页 (Alt+←)"
          >
            <ChevronLeft size={14} />
          </button>
          <span style={{ fontSize: 12.5, fontWeight: 600 }}>
            P{pageIndex + 1}/{allPages.length}
            {pageIR.display_page_num ? `（${pageIR.display_page_num}）` : ""}
            {pageIR.orientation === "landscape" ? " · 横版" : ""}
          </span>
          <button
            className="btn btn-sm"
            onClick={() => switchPage(pageIndex + 1)}
            disabled={pageIndex >= allPages.length - 1}
            title="下一页 (Alt+→)"
          >
            <ChevronRight size={14} />
          </button>
          <button
            className="btn btn-sm"
            onClick={handleUndo}
            disabled={undoStack.length === 0 || saving}
            title="撤销 (Ctrl+Z)"
          >
            <Undo2 size={13} />
          </button>
          <button
            className="btn btn-sm"
            onClick={handleRedo}
            disabled={redoStack.length === 0 || saving}
            title="重做 (Ctrl+Shift+Z)"
          >
            <Redo2 size={13} />
          </button>
        </div>

        <div className="wb-toolbar-group" style={{ flexWrap: "wrap" }}>
          <button className="btn btn-sm" onClick={() => setSearchOpen(true)} title="全文查找与批量替换 (Ctrl+F)">
            <Search size={13} /> 查找替换
          </button>
          <button className="btn btn-sm" onClick={() => setQaOpen(true)} title="全本对齐度与国标规范体检、批量精修">
            <ShieldCheck size={13} color="#15803d" /> 全本质检
          </button>
          <button
            className="btn btn-sm"
            disabled={saving}
            title="一键执行全本列项破折号对齐、纵轨吸附与字体统一"
            onClick={async () => {
              setSaving(true);
              try {
                const res = await api.reharmonizeProject(projectId);
                setOutlineRev((r) => r + 1);
                await loadProject();
                await loadPage(pageIndex, selectedBlockId);
                notify(`全本 ${res.harmonized_pages} 页版面精对齐与字体统一完成`);
              } catch (e) {
                notify(`版面精对齐失败: ${e instanceof Error ? e.message : String(e)}`);
              } finally {
                setSaving(false);
              }
            }}
          >
            <AlignLeft size={13} /> 版面精对齐
          </button>
          <button
            className="btn btn-sm"
            onClick={handleMarkReviewedAndNext}
            disabled={saving}
            title="标记本页已校对并自动跳转到下一异常页"
          >
            <CheckCircle2 size={13} color="#15803d" /> 已审并跳异常
          </button>
          <button className="btn btn-sm" onClick={() => setPagePropsOpen(true)} title="编辑本页标号、页眉页脚与分区">
            <SlidersHorizontal size={13} /> 页属性
          </button>
          <button
            className={`btn btn-sm ${viewMode === "split" ? "btn-active" : ""}`}
            onClick={() => setViewMode("split")}
            title="左右分屏：左侧原图 + 右侧矢量预览"
          >
            <Columns2 size={13} /> 双栏
          </button>
          <button
            className={`btn btn-sm ${viewMode === "overlay" ? "btn-active" : ""}`}
            onClick={() => setViewMode("overlay")}
            title="叠图透视 / 红蓝像素差值验收对齐精度"
          >
            <Layers size={13} /> 叠图
          </button>

          <select
            className="select"
            style={{ width: 132, padding: "4px 6px", fontSize: 12 }}
            value={pageIR.layout_mode}
            onChange={(e) => handleLayoutModeChange(e.target.value as PageLayoutMode)}
            title="切换本页排版模式"
          >
            <option value="facsimile">原样行级复刻</option>
            <option value="cover">标准封面模板</option>
            <option value="gbt_flow">GB/T 1.1 流式</option>
            <option value="anchored">块坐标兜底</option>
          </select>

          <button
            className="btn btn-sm"
            onClick={() => {
              if (!confirmLeaveDirty()) return;
              setSelectedBlockId(null);
              setShowCoverEditor(true);
            }}
          >
            <BookOpen size={13} /> 封面
          </button>

          <button className="btn btn-sm btn-warn" onClick={handleRefineFullPage} disabled={refining}>
            {refining ? <Loader2 size={13} /> : <Sparkles size={13} />} 整页 AI
          </button>

          <select
            className="select"
            style={{ width: 118, padding: "4px 5px", fontSize: 12 }}
            value={exportFmt}
            onChange={(e) =>
              setExportFmt(e.target.value as "pdf" | "docx" | "markdown" | "sandwich_pdf" | "typst_zip")
            }
            title="选择导出格式"
          >
            <option value="pdf">矢量 PDF</option>
            <option value="docx">Word (.docx)</option>
            <option value="markdown">Markdown 包</option>
            <option value="sandwich_pdf">双层可检索 PDF</option>
            <option value="typst_zip">Typst 源码包</option>
          </select>

          <button className="btn btn-sm btn-primary" onClick={handleExport} disabled={exporting}>
            <Download size={13} /> {exporting ? "导出中..." : "导出"}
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
            <div className="rail-tabs">
              <button
                className={`btn btn-sm ${railTab === "pages" ? "btn-active" : ""}`}
                style={{ justifyContent: "center", padding: "3px 4px", fontSize: 12 }}
                onClick={() => setRailTab("pages")}
              >
                页码 ({allPages.length})
              </button>
              <button
                className={`btn btn-sm ${railTab === "outline" ? "btn-active" : ""}`}
                style={{ justifyContent: "center", padding: "3px 4px", fontSize: 12 }}
                onClick={() => setRailTab("outline")}
              >
                书签大纲
              </button>
            </div>
            {railTab === "pages" && (
              <button
                className={`btn btn-sm ${onlyAnomalies ? "btn-warn" : ""}`}
                style={{ width: "100%", justifyContent: "center" }}
                onClick={() => setOnlyAnomalies((v) => !v)}
              >
                <Filter size={12} /> {onlyAnomalies ? `仅看异常 (${visiblePages.length})` : `筛选异常页`}
              </button>
            )}
          </div>

          {railTab === "pages" ? (
            <div className="page-rail-list">
              {visiblePages.map((p) => {
                const hasAnom = p.anomaly_count > 0 || p.has_overflow;
                const isReviewed = p.status === "reviewed";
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
                    <span style={{ display: "inline-flex", alignItems: "center", gap: 3 }}>
                      {isReviewed && <CheckCircle2 size={12} color="#15803d" />}
                      {hasAnom && <AlertTriangle size={12} color="#b45309" />}
                    </span>
                  </div>
                );
              })}
            </div>
          ) : (
            <OutlinePanel
              projectId={projectId}
              currentPageIndex={pageIndex}
              refreshSignal={outlineRev}
              onJump={(pIdx, blkId) => switchPage(pIdx, blkId)}
            />
          )}
        </div>

        {viewMode === "overlay" ? (
          <OverlayDiffPane
            projectId={projectId}
            pageIndex={pageIndex}
            previewRev={previewRev}
            forceRefresh={previewForceRefresh}
            blocks={pageIR.blocks}
            anomalies={pageIR.anomalies}
            selectedBlockId={selectedBlockId}
            onSelectBlock={(id) => {
              if (!confirmLeaveDirty()) return;
              setSelectedBlockId(id);
              if (id) setShowCoverEditor(false);
            }}
            onRefreshPreview={triggerManualRefresh}
          />
        ) : (
          <>
            <ScanCanvas
              projectId={projectId}
              pageIndex={pageIndex}
              imageRev={imageRev}
              blocks={pageIR.blocks}
              graphics={pageIR.graphics}
              anomalies={pageIR.anomalies}
              selectedBlockId={selectedBlockId}
              zoom={zoom}
              onZoomChange={setZoom}
              syncScrollRatio={syncScrollRatio}
              onScrollRatioChange={setSyncScrollRatio}
              onSelectBlock={(id) => {
                if (!confirmLeaveDirty()) return;
                setSelectedBlockId(id);
                if (id) setShowCoverEditor(false);
              }}
              onDrawRegionComplete={(bbox) => {
                setPendingDrawnBox(bbox);
                setDrawnText("");
              }}
              onUpdateBlockBBox={handleUpdateBlockBBox}
              onDeleteGraphic={handleDeleteGraphic}
            />

            <PdfPreviewPane
              projectId={projectId}
              page={pageIR}
              previewRev={previewRev}
              forceRefresh={previewForceRefresh}
              zoom={zoom}
              syncScrollRatio={syncScrollRatio}
              onScrollRatioChange={setSyncScrollRatio}
              onRefreshPreview={triggerManualRefresh}
              onUpdatePageTuning={(patch) => persistPageIR({ ...pageIR, ...patch }, "已更新本页排版微调参数")}
            />
          </>
        )}

        {drawerOpen && (
          <BlockEditorDrawer
            projectId={projectId}
            page={pageIR}
            meta={project.meta}
            selectedBlock={selectedBlock}
            availableFamilies={availableFamilies}
            saving={saving}
            refining={refining}
            onClose={() => {
              if (!confirmLeaveDirty()) return;
              setSelectedBlockId(null);
              setShowCoverEditor(false);
              setDrawerDirty(false);
            }}
            onSaveBlock={handleSaveBlock}
            onDeleteBlock={handleDeleteBlock}
            onMoveBlockOrder={handleMoveBlockOrder}
            onRefineBlock={handleRefineBlock}
            onReextractFigure={handleReextractFigure}
            onSaveMeta={handleSaveMeta}
            onRefineCover={handleRefineCover}
            onApplyStyleBrush={handleApplyStyleBrush}
            onDirtyChange={setDrawerDirty}
          />
        )}
      </div>

      <SearchReplaceModal
        open={searchOpen}
        projectId={projectId}
        onClose={() => setSearchOpen(false)}
        onJumpToMatch={(pIdx, blkId) => switchPage(pIdx, blkId)}
        onReplaced={async (touchedPages, msg) => {
          notify(msg);
          setOutlineRev((r) => r + 1);
          await loadProject();
          if (touchedPages.includes(pageIndex)) {
            await loadPage(pageIndex, selectedBlockId);
          }
        }}
      />

      <QADashboardModal
        open={qaOpen}
        projectId={projectId}
        onClose={() => setQaOpen(false)}
        onJumpToPage={(pIdx, blkId) => switchPage(pIdx, blkId ?? null)}
        onProjectChanged={async (msg) => {
          notify(msg);
          setOutlineRev((r) => r + 1);
          await loadProject();
          await loadPage(pageIndex, selectedBlockId);
        }}
      />

      {pagePropsOpen && (
        <div className="modal-backdrop" onClick={() => setPagePropsOpen(false)}>
          <div className="modal-card" style={{ width: 470 }} onClick={(e) => e.stopPropagation()}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
              <h4 style={{ margin: 0 }}>第 {pageIndex + 1} 页页面属性与单页重处理</h4>
              <button className="btn btn-sm" onClick={() => setPagePropsOpen(false)}>
                <X size={14} />
              </button>
            </div>
            <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              <div>
                <label className="field-label">逻辑标号页码（如 Ⅰ、Ⅱ、1、2，留空隐藏）</label>
                <input
                  className="input"
                  value={pageIR.display_page_num || ""}
                  onChange={(e) => setPageIR({ ...pageIR, display_page_num: e.target.value.trim() || null })}
                />
              </div>
              <div>
                <label className="field-label">文档分区</label>
                <select
                  className="select"
                  value={pageIR.section_kind}
                  onChange={(e) =>
                    setPageIR({
                      ...pageIR,
                      section_kind: e.target.value as PageIR["section_kind"],
                    })
                  }
                >
                  <option value="cover">封面 (cover)</option>
                  <option value="front_matter">前置部分 / 目次前言 (front_matter)</option>
                  <option value="body">正文 (body)</option>
                  <option value="appendix">附录 (appendix)</option>
                  <option value="back_matter">后置部分 / 参考文献封底 (back_matter)</option>
                </select>
              </div>
              <label className="checkbox-row">
                <input
                  type="checkbox"
                  checked={pageIR.show_header_footer}
                  onChange={(e) => setPageIR({ ...pageIR, show_header_footer: e.target.checked })}
                />
                显示规范化运行页眉与页码（空白页或封底请取消勾选）
              </label>

              <div className="card" style={{ padding: 10, background: "var(--surface-alt)" }}>
                <div style={{ fontWeight: 700, fontSize: 12.5, marginBottom: 8 }}>
                  <RotateCw size={12} style={{ verticalAlign: -2 }} /> 单页重预处理 / 本地高精度重解析
                </div>
                <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8, marginBottom: 8 }}>
                  <div>
                    <label className="field-label">旋转角度</label>
                    <select
                      className="select"
                      value={reprepOpts.rotate_deg}
                      onChange={(e) =>
                        setReprepOpts({ ...reprepOpts, rotate_deg: Number(e.target.value) as 0 | 90 | 180 | 270 })
                      }
                    >
                      <option value={0}>不旋转 (0°)</option>
                      <option value={90}>顺时针 90°</option>
                      <option value={180}>翻转 180°</option>
                      <option value={270}>逆时针 90° (270°)</option>
                    </select>
                  </div>
                  <div>
                    <label className="field-label">本地重解析档位</label>
                    <select
                      className="select"
                      value={reprepOpts.effort}
                      onChange={(e) =>
                        setReprepOpts({
                          ...reprepOpts,
                          effort: e.target.value as "flash" | "medium" | "high" | "xhigh",
                        })
                      }
                    >
                      <option value="xhigh">xhigh (MinerU2.5-Pro)</option>
                      <option value="high">high (PyTorch 全管线)</option>
                      <option value="medium">medium</option>
                      <option value="flash">flash</option>
                    </select>
                  </div>
                </div>
                <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 6, marginBottom: 8 }}>
                  <label className="checkbox-row" style={{ fontSize: 12 }}>
                    <input
                      type="checkbox"
                      checked={reprepOpts.remove_gray_watermark}
                      onChange={(e) => setReprepOpts({ ...reprepOpts, remove_gray_watermark: e.target.checked })}
                    />
                    去除灰色水印
                  </label>
                  <label className="checkbox-row" style={{ fontSize: 12 }}>
                    <input
                      type="checkbox"
                      checked={reprepOpts.remove_red_stamp}
                      onChange={(e) => setReprepOpts({ ...reprepOpts, remove_red_stamp: e.target.checked })}
                    />
                    红通道去公章
                  </label>
                  <label className="checkbox-row" style={{ fontSize: 12 }}>
                    <input
                      type="checkbox"
                      checked={reprepOpts.photo_enhance}
                      onChange={(e) => setReprepOpts({ ...reprepOpts, photo_enhance: e.target.checked })}
                    />
                    拍照透视矫正+去阴影
                  </label>
                  <label className="checkbox-row" style={{ fontSize: 12 }}>
                    <input
                      type="checkbox"
                      checked={reprepOpts.auto_reparse}
                      onChange={(e) => setReprepOpts({ ...reprepOpts, auto_reparse: e.target.checked })}
                    />
                    重预处理后立即重解析
                  </label>
                </div>
                <div style={{ display: "flex", gap: 6 }}>
                  <button
                    className="btn btn-sm"
                    disabled={refining}
                    onClick={async () => {
                      setRefining(true);
                      try {
                        const res = await api.repreprocessPage(projectId, pageIndex, reprepOpts);
                        setPageIR(res.page);
                        setImageRev((r) => r + 1);
                        setPreviewForceRefresh(true);
                        setPreviewRev((r) => r + 1);
                        setPagePropsOpen(false);
                        notify(`单页重预处理完成（纠偏 ${res.skew_angle}°）`);
                      } catch (e) {
                        notify(`单页重预处理失败: ${e instanceof Error ? e.message : String(e)}`);
                      } finally {
                        setRefining(false);
                      }
                    }}
                  >
                    执行单页重预处理
                  </button>
                  <button
                    className="btn btn-sm btn-warn"
                    disabled={refining}
                    onClick={async () => {
                      setRefining(true);
                      try {
                        const res = await api.reparsePageLocal(projectId, pageIndex, reprepOpts.effort);
                        setPageIR(res.page);
                        setPreviewForceRefresh(false);
                        setPreviewRev((r) => r + 1);
                        setOutlineRev((r) => r + 1);
                        setPagePropsOpen(false);
                        await loadProject();
                        notify(`已用本地 ${res.effort} 档位重解析本页`);
                      } catch (e) {
                        notify(`本地重解析失败: ${e instanceof Error ? e.message : String(e)}`);
                      } finally {
                        setRefining(false);
                      }
                    }}
                  >
                    仅用本地 {reprepOpts.effort} 重解析本页
                  </button>
                </div>
              </div>

              <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 4 }}>
                <button className="btn btn-sm" onClick={() => setPagePropsOpen(false)}>
                  取消
                </button>
                <button
                  className="btn btn-sm btn-primary"
                  onClick={async () => {
                    await persistPageIR(pageIR, "已保存页面属性");
                    setPagePropsOpen(false);
                    setImageRev((r) => r + 1);
                  }}
                >
                  保存页面属性
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {pendingDrawnBox && (
        <div className="modal-backdrop" onClick={() => setPendingDrawnBox(null)}>
          <div className="modal-card" style={{ width: 440 }} onClick={(e) => e.stopPropagation()}>
            <h4 style={{ margin: "0 0 12px" }}>框选区域操作</h4>
            <div style={{ display: "flex", gap: 6, marginBottom: 12 }}>
              <button
                className={`btn btn-sm ${drawnAction === "offline_block" ? "btn-active" : ""}`}
                onClick={() => setDrawnAction("offline_block")}
              >
                离线手工建块
              </button>
              <button
                className={`btn btn-sm ${drawnAction === "offline_figure" ? "btn-active" : ""}`}
                onClick={() => setDrawnAction("offline_figure")}
              >
                离线直接裁插图
              </button>
              <button
                className={`btn btn-sm ${drawnAction === "cloud_vlm" ? "btn-active" : ""}`}
                onClick={() => setDrawnAction("cloud_vlm")}
              >
                <Sparkles size={12} /> 云端 AI 识别
              </button>
            </div>

            {drawnAction !== "offline_figure" && (
              <div style={{ marginBottom: 10 }}>
                <label className="field-label">元素类型</label>
                <select
                  className="select"
                  value={drawnTargetType}
                  onChange={(e) => setDrawnTargetType(e.target.value)}
                >
                  <option value="paragraph">正文段落</option>
                  <option value="heading">章节标题</option>
                  <option value="table">结构化表格</option>
                  <option value="formula">数学 / 化学公式 (LaTeX)</option>
                  <option value="code">代码 / 报文块</option>
                  {drawnAction === "cloud_vlm" && <option value="cover">标准封面元数据</option>}
                </select>
              </div>
            )}

            {drawnAction !== "cloud_vlm" && (
              <div>
                <label className="field-label">
                  {drawnAction === "offline_figure" ? "图题（可选）" : "初始内容（可选，支持后续抽屉细改）"}
                </label>
                <textarea
                  className="textarea"
                  style={{ minHeight: 72 }}
                  placeholder={
                    drawnAction === "offline_figure" ? "如 图 3 结构示意图" : "输入文字、LaTeX 公式或留空生成默认模板"
                  }
                  value={drawnText}
                  onChange={(e) => setDrawnText(e.target.value)}
                />
              </div>
            )}

            <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 14 }}>
              <button className="btn btn-sm" onClick={() => setPendingDrawnBox(null)}>
                取消
              </button>
              <button className="btn btn-sm btn-primary" onClick={handleSubmitDrawnRegion} disabled={refining}>
                {refining ? "处理中..." : drawnAction === "cloud_vlm" ? "调用云端 AI 识别" : "确认添加到本页"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
