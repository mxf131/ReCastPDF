import React, { useState } from "react";
import { Image as ImageIcon, Loader2, Paintbrush, Save, Sparkles, Trash2, X } from "lucide-react";
import type { BlockIR, BlockType, FontSlot, PageIR, StandardMeta, TableCell, TextStyle } from "../types/ir";

interface Props {
  page: PageIR;
  meta: StandardMeta;
  selectedBlock: BlockIR | null;
  availableFamilies: string[];
  saving: boolean;
  refining: boolean;
  onClose: () => void;
  onSaveBlock: (updatedBlock: BlockIR) => void;
  onDeleteBlock: (blockId: string) => void;
  onRefineBlock: (block: BlockIR) => void;
  onReextractFigure: (blockId: string, autoVectorize: boolean) => void;
  onSaveMeta: (updatedMeta: StandardMeta) => void;
  onRefineCover: () => void;
  onApplyStyleBrush: (scope: "page" | "document", block: BlockIR) => void;
}

const DEFAULT_STYLE: TextStyle = {
  font_slot: "songti",
  custom_font_family: null,
  font_size_pt: 10.5,
  bold: false,
  italic: false,
  underline: false,
  color_hex: "#000000",
  tracking_em: 0,
  leading_em: 0.65,
  align: "left",
};

const FONT_SLOT_OPTIONS: [FontSlot, string][] = [
  ["songti", "宋体（槽位）"],
  ["heiti", "黑体（槽位）"],
  ["fangsong", "仿宋（槽位）"],
  ["kaiti", "楷体（槽位）"],
  ["yahei", "雅黑/无衬线（槽位）"],
  ["serif_en", "西文衬线 Times"],
  ["sans_en", "西文无衬线 Arial"],
  ["mono", "等宽代码"],
];

export const BlockEditorDrawer: React.FC<Props> = ({
  page,
  meta,
  selectedBlock,
  availableFamilies,
  saving,
  refining,
  onClose,
  onSaveBlock,
  onDeleteBlock,
  onRefineBlock,
  onReextractFigure,
  onSaveMeta,
  onRefineCover,
  onApplyStyleBrush,
}) => {
  const [draftMeta, setDraftMeta] = useState<StandardMeta>(meta);
  const [draftBlock, setDraftBlock] = useState<BlockIR | null>(selectedBlock);
  const [tableEditMode, setTableEditMode] = useState<"grid" | "html">("grid");
  const [showLineDetails, setShowLineDetails] = useState<boolean>(false);

  React.useEffect(() => {
    if (selectedBlock) {
      const cloned: BlockIR = JSON.parse(JSON.stringify(selectedBlock));
      if (!cloned.style) cloned.style = { ...DEFAULT_STYLE };
      if (!cloned.lines) cloned.lines = [];
      if (!cloned.render_flow) cloned.render_flow = "line_locked";
      setDraftBlock(cloned);
    } else {
      setDraftBlock(null);
    }
  }, [selectedBlock]);

  React.useEffect(() => {
    setDraftMeta(meta);
  }, [meta]);

  // Cover / Header Metadata Mode when no specific block is selected
  if (!draftBlock) {
    return (
      <div className="editor-drawer">
        <div className="pane-header">
          <strong>标准封面与页眉元数据</strong>
          <div style={{ display: "flex", gap: 6 }}>
            <button className="btn btn-sm btn-warn" onClick={onRefineCover} disabled={refining}>
              {refining ? <Loader2 size={13} /> : <Sparkles size={13} />} AI 识封面
            </button>
            <button className="btn btn-sm" onClick={onClose}>
              <X size={13} />
            </button>
          </div>
        </div>
        <div className="editor-body">
          {(
            [
              ["banner_title", "标准刊头（如 中华人民共和国国家标准）"],
              ["standard_code", "标准编号（如 GB/T 1.1—2020）"],
              ["replaces_code", "代替标准号"],
              ["ics_code", "ICS 分类号"],
              ["ccs_code", "CCS / 中标分类号"],
              ["title_cn", "中文标准名称"],
              ["title_en", "英文标准名称"],
              ["issue_date", "发布日期"],
              ["implement_date", "实施日期"],
            ] as [keyof StandardMeta, string][]
          ).map(([field, label]) => (
            <div key={field}>
              <label className="field-label">{label}</label>
              <input
                className="input"
                value={draftMeta[field]}
                onChange={(e) => setDraftMeta({ ...draftMeta, [field]: e.target.value })}
              />
            </div>
          ))}
          <div>
            <label className="field-label">发布机构（支持换行）</label>
            <textarea
              className="textarea"
              style={{ minHeight: 68 }}
              value={draftMeta.issuing_body}
              onChange={(e) => setDraftMeta({ ...draftMeta, issuing_body: e.target.value })}
            />
          </div>
          <button className="btn btn-primary" onClick={() => onSaveMeta(draftMeta)} disabled={saving}>
            <Save size={14} /> {saving ? "保存中..." : "保存封面并刷新预览"}
          </button>
        </div>
      </div>
    );
  }

  const updateBlockStyle = (patch: Partial<TextStyle>) => {
    const nextStyle = { ...draftBlock.style, ...patch };
    // Propagate block-level style edits down to its constituent lines for immediate consistency
    const nextLines = draftBlock.lines.map((ln) => ({
      ...ln,
      style: { ...ln.style, ...patch },
    }));
    setDraftBlock({ ...draftBlock, style: nextStyle, lines: nextLines });
  };

  const updateLineText = (idx: number, newText: string) => {
    const nextLines = draftBlock.lines.map((ln, i) =>
      i === idx ? { ...ln, text: newText, spans: [] } : ln
    );
    const mergedText = nextLines.map((l) => l.text).join("\n");
    setDraftBlock({ ...draftBlock, lines: nextLines, text: mergedText });
  };

  const updateTableCell = (rIdx: number, cIdx: number, value: string) => {
    if (!draftBlock.table) return;
    const rows: TableCell[][] = draftBlock.table.rows.map((row, r) =>
      row.map((cell, c) => (r === rIdx && c === cIdx ? { ...cell, text: value } : cell))
    );
    setDraftBlock({
      ...draftBlock,
      table: { ...draftBlock.table, rows },
    });
  };

  const isTextBlock = !["table", "figure", "formula", "header_footer"].includes(draftBlock.type);

  return (
    <div className="editor-drawer">
      <div className="pane-header">
        <strong>块级修订 · {draftBlock.id}</strong>
        <div style={{ display: "flex", gap: 6 }}>
          <button
            className="btn btn-sm btn-warn"
            onClick={() => onRefineBlock(draftBlock)}
            disabled={refining}
            title="裁剪该红框发送给云端多模态 API 精修"
          >
            {refining ? <Loader2 size={13} /> : <Sparkles size={13} />} AI 精修此块
          </button>
          <button className="btn btn-sm" onClick={onClose}>
            <X size={13} />
          </button>
        </div>
      </div>

      <div className="editor-body">
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
          <div>
            <label className="field-label">块类型</label>
            <select
              className="select"
              value={draftBlock.type}
              onChange={(e) => setDraftBlock({ ...draftBlock, type: e.target.value as BlockType })}
            >
              <option value="heading">章节标题 (生成书签)</option>
              <option value="paragraph">正文段落</option>
              <option value="table">结构化表格</option>
              <option value="formula">数学/化学公式</option>
              <option value="figure">工程插图</option>
              <option value="code">代码/报文块</option>
              <option value="toc_entry">目次条目</option>
              <option value="footnote">页底脚注</option>
              <option value="header_footer">页眉页脚 (忽略正文)</option>
            </select>
          </div>
          <div>
            <label className="field-label">排版锁定模式</label>
            <select
              className="select"
              value={draftBlock.render_flow}
              onChange={(e) =>
                setDraftBlock({
                  ...draftBlock,
                  render_flow: e.target.value as "line_locked" | "block_flow",
                })
              }
            >
              <option value="line_locked">极致行级锁死（弹性行框）</option>
              <option value="block_flow">块内自然换行（大幅改字用）</option>
            </select>
          </div>
        </div>

        {/* V2 Typography & Style Panel */}
        {isTextBlock && (
          <div className="card" style={{ padding: 10, background: "var(--surface-alt)" }}>
            <div style={{ fontWeight: 700, fontSize: 12.5, marginBottom: 8 }}>字体与样式（与原文一致）</div>
            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 6, marginBottom: 6 }}>
              <div>
                <label className="field-label">印刷字体大类</label>
                <select
                  className="select"
                  value={draftBlock.style.font_slot}
                  onChange={(e) => updateBlockStyle({ font_slot: e.target.value as FontSlot, custom_font_family: null })}
                >
                  {FONT_SLOT_OPTIONS.map(([val, lbl]) => (
                    <option key={val} value={val}>
                      {lbl}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="field-label">指定具体字体（可选覆盖）</label>
                <select
                  className="select"
                  value={draftBlock.style.custom_font_family || ""}
                  onChange={(e) => updateBlockStyle({ custom_font_family: e.target.value || null })}
                >
                  <option value="">跟随槽位映射</option>
                  {availableFamilies.map((f) => (
                    <option key={f} value={f}>
                      {f}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <div style={{ display: "grid", gridTemplateColumns: "78px 1fr 54px", gap: 6, alignItems: "end", marginBottom: 8 }}>
              <div>
                <label className="field-label">字号 (pt)</label>
                <input
                  className="input"
                  type="number"
                  step={0.5}
                  min={5}
                  max={60}
                  value={draftBlock.style.font_size_pt}
                  onChange={(e) => updateBlockStyle({ font_size_pt: Number(e.target.value) || 10.5 })}
                />
              </div>
              <div>
                <label className="field-label">对齐</label>
                <select
                  className="select"
                  value={draftBlock.style.align}
                  onChange={(e) =>
                    updateBlockStyle({ align: e.target.value as "left" | "center" | "right" | "justify" })
                  }
                >
                  <option value="left">左对齐</option>
                  <option value="justify">两端对齐</option>
                  <option value="center">居中</option>
                  <option value="right">右对齐</option>
                </select>
              </div>
              <div>
                <label className="field-label">颜色</label>
                <input
                  type="color"
                  value={draftBlock.style.color_hex || "#000000"}
                  onChange={(e) => updateBlockStyle({ color_hex: e.target.value })}
                  style={{ width: "100%", height: 31, border: "1px solid var(--border-strong)", borderRadius: 6 }}
                />
              </div>
            </div>

            <div style={{ display: "flex", gap: 5, flexWrap: "wrap", alignItems: "center" }}>
              <button
                className={`btn btn-sm ${draftBlock.style.bold ? "btn-active" : ""}`}
                onClick={() => updateBlockStyle({ bold: !draftBlock.style.bold })}
              >
                <strong>B 加粗</strong>
              </button>
              <button
                className={`btn btn-sm ${draftBlock.style.italic ? "btn-active" : ""}`}
                onClick={() => updateBlockStyle({ italic: !draftBlock.style.italic })}
              >
                <em>I 斜体</em>
              </button>
              <button
                className={`btn btn-sm ${draftBlock.style.underline ? "btn-active" : ""}`}
                onClick={() => updateBlockStyle({ underline: !draftBlock.style.underline })}
              >
                <u>U 下划线</u>
              </button>
              <button
                className="btn btn-sm"
                title="把当前样式一键应用到本页所有同类块"
                onClick={() => onApplyStyleBrush("page", draftBlock)}
              >
                <Paintbrush size={12} /> 刷本页同类
              </button>
              <button
                className="btn btn-sm"
                title="把当前样式一键应用到整本所有同类块"
                onClick={() => onApplyStyleBrush("document", draftBlock)}
              >
                <Paintbrush size={12} /> 刷全文同类
              </button>
            </div>
          </div>
        )}

        {draftBlock.type === "heading" && (
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
            <div>
              <label className="field-label">书签层级 (1–4)</label>
              <select
                className="select"
                value={draftBlock.heading_level ?? 1}
                onChange={(e) => setDraftBlock({ ...draftBlock, heading_level: Number(e.target.value) })}
              >
                <option value={1}>1 级（章 / 附录）</option>
                <option value={2}>2 级（x.x）</option>
                <option value={3}>3 级（x.x.x）</option>
                <option value={4}>4 级（x.x.x.x）</option>
              </select>
            </div>
            <div>
              <label className="field-label">条款编号</label>
              <input
                className="input"
                value={draftBlock.clause_number || ""}
                onChange={(e) => setDraftBlock({ ...draftBlock, clause_number: e.target.value || null })}
              />
            </div>
          </div>
        )}

        {draftBlock.type === "formula" && (
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
            <div>
              <label className="field-label">公式类型</label>
              <select
                className="select"
                value={draftBlock.formula_kind}
                onChange={(e) =>
                  setDraftBlock({ ...draftBlock, formula_kind: e.target.value as "math" | "chemical" })
                }
              >
                <option value="math">数学 / 公差公式</option>
                <option value="chemical">化学方程式</option>
              </select>
            </div>
            <div>
              <label className="field-label">右侧公式编号</label>
              <input
                className="input"
                placeholder="如 (1)"
                value={draftBlock.formula_number || ""}
                onChange={(e) => setDraftBlock({ ...draftBlock, formula_number: e.target.value || null })}
              />
            </div>
          </div>
        )}

        {draftBlock.type === "table" && draftBlock.table && (
          <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            <div>
              <label className="field-label">表题（如 表 1 或 表 1（续））</label>
              <input
                className="input"
                value={draftBlock.table.caption}
                onChange={(e) =>
                  setDraftBlock({ ...draftBlock, table: { ...draftBlock.table!, caption: e.target.value } })
                }
              />
            </div>

            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 6 }}>
              <div>
                <label className="field-label">表格渲染方式</label>
                <select
                  className="select"
                  value={draftBlock.table.render_as_figure ? "figure" : "vector"}
                  onChange={(e) =>
                    setDraftBlock({
                      ...draftBlock,
                      table: { ...draftBlock.table!, render_as_figure: e.target.value === "figure" },
                    })
                  }
                >
                  <option value="vector">视觉几何矢量表格（默认）</option>
                  <option value="figure" disabled={!draftBlock.table.fallback_figure}>
                    异形表清洗底图/SVG 兜底
                  </option>
                </select>
              </div>
              <div>
                <label className="field-label">边框线型基调</label>
                <select
                  className="select"
                  value={draftBlock.table.style}
                  onChange={(e) =>
                    setDraftBlock({
                      ...draftBlock,
                      table: { ...draftBlock.table!, style: e.target.value as "grid" | "three_line" },
                    })
                  }
                >
                  <option value="grid">全框线表</option>
                  <option value="three_line">三线表/开放侧边</option>
                </select>
              </div>
            </div>

            <div style={{ display: "flex", justifyContent: "flex-end", gap: 4 }}>
              <button
                className={`btn btn-sm ${tableEditMode === "grid" ? "btn-active" : ""}`}
                onClick={() => setTableEditMode("grid")}
              >
                表格网格
              </button>
              <button
                className={`btn btn-sm ${tableEditMode === "html" ? "btn-active" : ""}`}
                onClick={() => setTableEditMode("html")}
              >
                HTML 源码
              </button>
            </div>

            {tableEditMode === "grid" && draftBlock.table.rows.length > 0 ? (
              <div style={{ overflowX: "auto", maxHeight: 220, border: "1px solid var(--border)", borderRadius: 6 }}>
                <table className="mini-table-editor">
                  <tbody>
                    {draftBlock.table.rows.map((row, rIdx) => (
                      <tr key={rIdx}>
                        {row.map((cell, cIdx) => (
                          <td
                            key={cIdx}
                            rowSpan={cell.rowspan}
                            colSpan={cell.colspan}
                            style={{ background: cell.bg_color_hex || (cell.is_header ? "#f1f5f9" : "#fff") }}
                          >
                            <input
                              value={cell.text}
                              onChange={(e) => updateTableCell(rIdx, cIdx, e.target.value)}
                            />
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <textarea
                className="textarea mono"
                style={{ minHeight: 150 }}
                value={draftBlock.table.html}
                onChange={(e) =>
                  setDraftBlock({
                    ...draftBlock,
                    table: { ...draftBlock.table!, html: e.target.value, rows: [] },
                  })
                }
              />
            )}

            <div>
              <label className="field-label">表注（每行一条）</label>
              <textarea
                className="textarea"
                style={{ minHeight: 50 }}
                value={draftBlock.table.notes.join("\n")}
                onChange={(e) =>
                  setDraftBlock({
                    ...draftBlock,
                    table: {
                      ...draftBlock.table!,
                      notes: e.target.value
                        .split("\n")
                        .map((s) => s.trim())
                        .filter(Boolean),
                    },
                  })
                }
              />
            </div>
          </div>
        )}

        {draftBlock.type === "figure" && draftBlock.figure && (
          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            <div>
              <label className="field-label">图题</label>
              <input
                className="input"
                value={draftBlock.figure.caption}
                onChange={(e) =>
                  setDraftBlock({
                    ...draftBlock,
                    text: e.target.value,
                    figure: { ...draftBlock.figure!, caption: e.target.value },
                  })
                }
              />
            </div>
            <div>
              <label className="field-label">插图渲染模式</label>
              <select
                className="select"
                value={draftBlock.figure.render_mode}
                onChange={(e) =>
                  setDraftBlock({
                    ...draftBlock,
                    figure: {
                      ...draftBlock.figure!,
                      render_mode: e.target.value as "clean_png" | "svg" | "raw_png",
                    },
                  })
                }
              >
                <option value="clean_png">清洗增强透明底 PNG</option>
                <option value="svg" disabled={!draftBlock.figure.svg_path}>
                  VTracer 矢量 SVG {draftBlock.figure.svg_path ? "（已生成）" : "（请先点击矢量化）"}
                </option>
                <option value="raw_png">原始扫描裁图</option>
              </select>
            </div>
            <button
              className="btn btn-sm"
              onClick={() => onReextractFigure(draftBlock.id, true)}
              disabled={saving}
            >
              <ImageIcon size={13} /> 重新裁切清洗并尝试生成 SVG
            </button>
          </div>
        )}

        {/* Line-by-Line Editing vs Full Block Text */}
        {draftBlock.type !== "table" && draftBlock.type !== "figure" && (
          <div>
            {draftBlock.lines.length > 0 && draftBlock.render_flow === "line_locked" && (
              <div style={{ marginBottom: 8 }}>
                <button
                  className="btn btn-sm"
                  style={{ width: "100%", justifyContent: "center" }}
                  onClick={() => setShowLineDetails((v) => !v)}
                >
                  {showLineDetails ? "收起逐行坐标编辑" : `展开逐行编辑（共 ${draftBlock.lines.length} 锁定行）`}
                </button>
                {showLineDetails && (
                  <div style={{ display: "flex", flexDirection: "column", gap: 6, marginTop: 8 }}>
                    {draftBlock.lines.map((ln, idx) => (
                      <div key={ln.id} style={{ border: "1px solid var(--border)", borderRadius: 6, padding: 6 }}>
                        <div style={{ fontSize: 11, color: "var(--text-muted)", marginBottom: 3 }}>
                          第 {idx + 1} 行 · {ln.style.font_slot} · {ln.style.font_size_pt}pt
                          {ln.style.bold ? " · 粗体" : ""}
                          {ln.style.italic ? " · 斜体" : ""}
                        </div>
                        <input
                          className="input"
                          value={ln.text}
                          onChange={(e) => updateLineText(idx, e.target.value)}
                        />
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}

            <label className="field-label">
              {draftBlock.type === "formula"
                ? "LaTeX / 化学式源码（支持 \\ce{...} 自动转 MiTeX）"
                : "完整文本内容（若需大幅改写，建议上方切为“块内自然换行”）"}
            </label>
            <textarea
              className={`textarea ${draftBlock.type === "formula" || draftBlock.type === "code" ? "mono" : ""}`}
              style={{ minHeight: 110 }}
              value={draftBlock.text}
              onChange={(e) => {
                const nextText = e.target.value;
                // Keep single-line LineIR synchronized on simple text edits
                const nextLines =
                  draftBlock.lines.length === 1
                    ? [{ ...draftBlock.lines[0], text: nextText, spans: [] }]
                    : draftBlock.lines;
                setDraftBlock({ ...draftBlock, text: nextText, lines: nextLines });
              }}
            />
          </div>
        )}

        <div style={{ display: "flex", justifyContent: "space-between", paddingTop: 6, borderTop: "1px solid var(--border)" }}>
          <button className="btn btn-sm btn-danger" onClick={() => onDeleteBlock(draftBlock.id)}>
            <Trash2 size={13} /> 删除此块
          </button>
          <button className="btn btn-primary" onClick={() => onSaveBlock(draftBlock)} disabled={saving}>
            <Save size={14} /> {saving ? "保存并重编译..." : "保存并秒级预览"}
          </button>
        </div>
      </div>
    </div>
  );
};
