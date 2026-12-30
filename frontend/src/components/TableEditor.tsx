import React, { useState } from "react";
import { Minus, Plus } from "lucide-react";
import type { BorderStyle, TableCell, TableData } from "../types/ir";

interface Props {
  table: TableData;
  onChange: (next: TableData) => void;
}

const BORDER_OPTIONS: [BorderStyle, string][] = [
  ["thin", "细线"],
  ["thick", "粗线"],
  ["dashed", "虚线"],
  ["none", "无"],
];

function makeDefaultCell(isHeader = false): TableCell {
  return {
    text: "",
    rowspan: 1,
    colspan: 1,
    is_header: isHeader,
    align: isHeader ? "center" : "left",
    valign: "horizon",
    bold: isHeader,
    bg_color_hex: null,
    border_top: "thin",
    border_bottom: "thin",
    border_left: "thin",
    border_right: "thin",
    diagonal_slash: false,
    diagonal_top_text: "",
    diagonal_bottom_text: "",
  };
}

export const TableEditor: React.FC<Props> = ({ table, onChange }) => {
  const [editMode, setEditMode] = useState<"grid" | "html">("grid");
  const [sel, setSel] = useState<{ r: number; c: number } | null>(null);

  const numCols = Math.max(
    1,
    ...table.rows.map((row) => row.reduce((acc, cell) => acc + Math.max(1, cell.colspan || 1), 0))
  );

  const selectedCell =
    sel && table.rows[sel.r] && table.rows[sel.r][sel.c] ? table.rows[sel.r][sel.c] : null;

  const updateCell = (rIdx: number, cIdx: number, patch: Partial<TableCell>) => {
    const rows = table.rows.map((row, r) =>
      row.map((cell, c) => (r === rIdx && c === cIdx ? { ...cell, ...patch } : cell))
    );
    onChange({ ...table, rows });
  };

  const addRow = () => {
    const newRow = Array.from({ length: numCols }, () => makeDefaultCell(table.rows.length === 0));
    onChange({ ...table, rows: [...table.rows, newRow] });
  };

  const removeLastRow = () => {
    if (table.rows.length <= 1) return;
    const rows = table.rows.slice(0, -1);
    if (sel && sel.r >= rows.length) setSel(null);
    onChange({ ...table, rows });
  };

  const addColumn = () => {
    const rows = table.rows.map((row, rIdx) => [...row, makeDefaultCell(rIdx === 0)]);
    const nextCols = numCols + 1;
    const eq = Number((1 / nextCols).toFixed(4));
    const colWidths = Array.from({ length: nextCols }, () => eq);
    onChange({ ...table, rows, col_widths: colWidths });
  };

  const removeLastColumn = () => {
    if (numCols <= 1) return;
    const rows = table.rows.map((row) => (row.length > 1 ? row.slice(0, -1) : row));
    const nextCols = Math.max(1, numCols - 1);
    const eq = Number((1 / nextCols).toFixed(4));
    const colWidths = Array.from({ length: nextCols }, () => eq);
    setSel(null);
    onChange({ ...table, rows, col_widths: colWidths });
  };

  const updateColWidthPct = (colIdx: number, pct: number) => {
    const base =
      table.col_widths && table.col_widths.length === numCols
        ? [...table.col_widths]
        : Array.from({ length: numCols }, () => 1 / numCols);
    base[colIdx] = Math.max(0.05, Math.min(0.9, pct / 100));
    const sum = base.reduce((a, b) => a + b, 0) || 1;
    onChange({ ...table, col_widths: base.map((v) => Number((v / sum).toFixed(4))) });
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
      <div>
        <label className="field-label">表题（如 表 1 或 表 1（续））</label>
        <input
          className="input"
          value={table.caption}
          onChange={(e) => onChange({ ...table, caption: e.target.value })}
        />
      </div>

      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 6 }}>
        <div>
          <label className="field-label">表格渲染方式</label>
          <select
            className="select"
            value={table.render_as_figure ? "figure" : "vector"}
            onChange={(e) => onChange({ ...table, render_as_figure: e.target.value === "figure" })}
          >
            <option value="vector">视觉几何矢量表格（默认）</option>
            <option value="figure" disabled={!table.fallback_figure}>
              异形表清洗底图/SVG 兜底
            </option>
          </select>
        </div>
        <div>
          <label className="field-label">边框线型基调</label>
          <select
            className="select"
            value={table.style}
            onChange={(e) => onChange({ ...table, style: e.target.value as "grid" | "three_line" })}
          >
            <option value="grid">全框线表</option>
            <option value="three_line">三线表/开放侧边</option>
          </select>
        </div>
      </div>

      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 4 }}>
        <div style={{ display: "flex", gap: 4 }}>
          <button className="btn btn-sm" onClick={addRow} title="在末尾增加一行">
            <Plus size={11} /> 行
          </button>
          <button className="btn btn-sm" onClick={removeLastRow} disabled={table.rows.length <= 1} title="删除最后一行">
            <Minus size={11} /> 行
          </button>
          <button className="btn btn-sm" onClick={addColumn} title="在右侧增加一列">
            <Plus size={11} /> 列
          </button>
          <button className="btn btn-sm" onClick={removeLastColumn} disabled={numCols <= 1} title="删除最后一列">
            <Minus size={11} /> 列
          </button>
        </div>
        <div style={{ display: "flex", gap: 4 }}>
          <button
            className={`btn btn-sm ${editMode === "grid" ? "btn-active" : ""}`}
            onClick={() => setEditMode("grid")}
          >
            可视化网格
          </button>
          <button
            className={`btn btn-sm ${editMode === "html" ? "btn-active" : ""}`}
            onClick={() => setEditMode("html")}
          >
            HTML 源码
          </button>
        </div>
      </div>

      {editMode === "grid" && table.rows.length > 0 ? (
        <>
          <div style={{ overflowX: "auto", maxHeight: 220, border: "1px solid var(--border)", borderRadius: 6 }}>
            <table className="mini-table-editor">
              <tbody>
                {table.rows.map((row, rIdx) => (
                  <tr key={rIdx}>
                    {row.map((cell, cIdx) => {
                      const isSel = sel?.r === rIdx && sel?.c === cIdx;
                      return (
                        <td
                          key={cIdx}
                          rowSpan={cell.rowspan}
                          colSpan={cell.colspan}
                          style={{
                            background: cell.bg_color_hex || (cell.is_header ? "#f1f5f9" : "#fff"),
                            outline: isSel ? "2px solid var(--primary)" : undefined,
                            outlineOffset: -2,
                          }}
                          onClick={() => setSel({ r: rIdx, c: cIdx })}
                        >
                          <input
                            value={cell.text}
                            style={{
                              fontWeight: cell.bold || cell.is_header ? 700 : 400,
                              textAlign: cell.align,
                            }}
                            onFocus={() => setSel({ r: rIdx, c: cIdx })}
                            onChange={(e) => updateCell(rIdx, cIdx, { text: e.target.value })}
                          />
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {selectedCell && sel && (
            <div className="card" style={{ padding: 9, background: "var(--surface-alt)", fontSize: 12 }}>
              <div style={{ fontWeight: 700, marginBottom: 6 }}>
                当前单元格属性（第 {sel.r + 1} 行，第 {sel.c + 1} 列）
              </div>
              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: 6 }}>
                <div>
                  <label className="field-label">跨行 rowspan</label>
                  <input
                    className="input"
                    type="number"
                    min={1}
                    max={20}
                    value={selectedCell.rowspan}
                    onChange={(e) => updateCell(sel.r, sel.c, { rowspan: Math.max(1, Number(e.target.value) || 1) })}
                  />
                </div>
                <div>
                  <label className="field-label">跨列 colspan</label>
                  <input
                    className="input"
                    type="number"
                    min={1}
                    max={20}
                    value={selectedCell.colspan}
                    onChange={(e) => updateCell(sel.r, sel.c, { colspan: Math.max(1, Number(e.target.value) || 1) })}
                  />
                </div>
                <div>
                  <label className="field-label">水平对齐</label>
                  <select
                    className="select"
                    value={selectedCell.align}
                    onChange={(e) =>
                      updateCell(sel.r, sel.c, { align: e.target.value as "left" | "center" | "right" })
                    }
                  >
                    <option value="left">左对齐</option>
                    <option value="center">居中</option>
                    <option value="right">右对齐</option>
                  </select>
                </div>
              </div>

              <div style={{ display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap", marginTop: 6 }}>
                <label className="checkbox-row" style={{ fontSize: 12 }}>
                  <input
                    type="checkbox"
                    checked={Boolean(selectedCell.bold || selectedCell.is_header)}
                    onChange={(e) => updateCell(sel.r, sel.c, { bold: e.target.checked, is_header: e.target.checked })}
                  />
                  表头/加粗
                </label>
                <label className="checkbox-row" style={{ fontSize: 12 }}>
                  <input
                    type="checkbox"
                    checked={Boolean(selectedCell.bg_color_hex)}
                    onChange={(e) =>
                      updateCell(sel.r, sel.c, { bg_color_hex: e.target.checked ? "#e5e7eb" : null })
                    }
                  />
                  灰底纹
                </label>
                {selectedCell.bg_color_hex && (
                  <input
                    type="color"
                    value={selectedCell.bg_color_hex}
                    onChange={(e) => updateCell(sel.r, sel.c, { bg_color_hex: e.target.value })}
                    style={{ width: 28, height: 22, border: "1px solid var(--border)" }}
                  />
                )}
                <label className="checkbox-row" style={{ fontSize: 12 }}>
                  <input
                    type="checkbox"
                    checked={Boolean(selectedCell.diagonal_slash)}
                    onChange={(e) => updateCell(sel.r, sel.c, { diagonal_slash: e.target.checked })}
                  />
                  斜线表头
                </label>
              </div>

              {selectedCell.diagonal_slash && (
                <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 6, marginTop: 6 }}>
                  <div>
                    <label className="field-label">右上文字</label>
                    <input
                      className="input"
                      value={selectedCell.diagonal_top_text || ""}
                      onChange={(e) => updateCell(sel.r, sel.c, { diagonal_top_text: e.target.value })}
                    />
                  </div>
                  <div>
                    <label className="field-label">左下文字</label>
                    <input
                      className="input"
                      value={selectedCell.diagonal_bottom_text || ""}
                      onChange={(e) => updateCell(sel.r, sel.c, { diagonal_bottom_text: e.target.value })}
                    />
                  </div>
                </div>
              )}

              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr 1fr", gap: 4, marginTop: 6 }}>
                {(
                  [
                    ["border_top", "上边"],
                    ["border_bottom", "下边"],
                    ["border_left", "左边"],
                    ["border_right", "右边"],
                  ] as const
                ).map(([k, lbl]) => (
                  <div key={k}>
                    <label className="field-label">{lbl}</label>
                    <select
                      className="select"
                      style={{ padding: "2px 4px", fontSize: 11.5 }}
                      value={selectedCell[k] || "thin"}
                      onChange={(e) => updateCell(sel.r, sel.c, { [k]: e.target.value as BorderStyle })}
                    >
                      {BORDER_OPTIONS.map(([bv, bl]) => (
                        <option key={bv} value={bv}>
                          {bl}
                        </option>
                      ))}
                    </select>
                  </div>
                ))}
              </div>
            </div>
          )}

          {numCols <= 8 && (
            <div style={{ fontSize: 11.5 }}>
              <div style={{ color: "var(--text-muted)", marginBottom: 4 }}>列宽比例 (%)</div>
              <div style={{ display: "grid", gridTemplateColumns: `repeat(${numCols}, 1fr)`, gap: 4 }}>
                {Array.from({ length: numCols }).map((_, cIdx) => {
                  const raw =
                    table.col_widths && table.col_widths.length === numCols
                      ? table.col_widths[cIdx]
                      : 1 / numCols;
                  return (
                    <input
                      key={cIdx}
                      className="input"
                      style={{ padding: "3px 4px", fontSize: 11.5, textAlign: "center" }}
                      type="number"
                      min={5}
                      max={90}
                      value={Math.round(raw * 100)}
                      onChange={(e) => updateColWidthPct(cIdx, Number(e.target.value) || 10)}
                    />
                  );
                })}
              </div>
            </div>
          )}
        </>
      ) : (
        <textarea
          className="textarea mono"
          style={{ minHeight: 150 }}
          value={table.html}
          onChange={(e) => onChange({ ...table, html: e.target.value, rows: [] })}
        />
      )}

      <div>
        <label className="field-label">表注（每行一条）</label>
        <textarea
          className="textarea"
          style={{ minHeight: 50 }}
          value={table.notes.join("\n")}
          onChange={(e) =>
            onChange({
              ...table,
              notes: e.target.value
                .split("\n")
                .map((s) => s.trim())
                .filter(Boolean),
            })
          }
        />
      </div>
    </div>
  );
};
