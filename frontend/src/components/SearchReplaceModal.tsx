import React, { useState } from "react";
import { ArrowRight, Replace, Search, X } from "lucide-react";
import { api } from "../api/client";
import type { BlockType } from "../types/ir";

interface MatchItem {
  page_index: number;
  display_page_num: string | null;
  block_id: string;
  block_type: string;
  target: string;
  row: number | null;
  col: number | null;
  note_index: number | null;
  snippet: string;
  match_count: number;
}

interface Props {
  open: boolean;
  projectId: string;
  onClose: () => void;
  onJumpToMatch: (pageIndex: number, blockId: string) => void;
  onReplaced: (touchedPages: number[], message: string) => void;
}

const SCOPE_OPTIONS: { label: string; value: string; types: BlockType[] | null }[] = [
  { label: "全部内容", value: "all", types: null },
  { label: "仅正文与标题", value: "text", types: ["paragraph", "heading", "footnote", "toc_entry"] },
  { label: "仅表格", value: "table", types: ["table"] },
  { label: "仅公式", value: "formula", types: ["formula"] },
];

export const SearchReplaceModal: React.FC<Props> = ({
  open,
  projectId,
  onClose,
  onJumpToMatch,
  onReplaced,
}) => {
  const [query, setQuery] = useState("");
  const [replacement, setReplacement] = useState("");
  const [regex, setRegex] = useState(false);
  const [caseSensitive, setCaseSensitive] = useState(false);
  const [scope, setScope] = useState("all");
  const [loading, setLoading] = useState(false);
  const [replacing, setReplacing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [matches, setMatches] = useState<MatchItem[]>([]);
  const [stats, setStats] = useState<{ total: number; pages: number } | null>(null);

  if (!open) return null;

  const selectedTypes = SCOPE_OPTIONS.find((s) => s.value === scope)?.types ?? null;

  const runSearch = async () => {
    if (!query) return;
    setLoading(true);
    setError(null);
    try {
      const res = await api.searchProject(projectId, {
        query,
        regex,
        case_sensitive: caseSensitive,
        block_types: selectedTypes,
      });
      setMatches(res.matches);
      setStats({ total: res.total_matches, pages: res.matched_pages });
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  };

  const runReplaceAll = async (single?: MatchItem) => {
    if (!query) return;
    if (!single && !window.confirm(`确认将全书中所有匹配「${query}」的内容替换为「${replacement}」？`)) {
      return;
    }
    setReplacing(true);
    setError(null);
    try {
      const res = await api.replaceProject(projectId, {
        query,
        replacement,
        regex,
        case_sensitive: caseSensitive,
        block_types: selectedTypes,
        page_index: single ? single.page_index : null,
        block_id: single ? single.block_id : null,
      });
      onReplaced(
        res.pages,
        `已替换 ${res.replaced_count} 处（涉及 ${res.touched_pages} 页 / ${res.touched_blocks} 块）`
      );
      await runSearch();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setReplacing(false);
    }
  };

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-card" style={{ width: "min(720px, 95vw)" }} onClick={(e) => e.stopPropagation()}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
          <strong style={{ fontSize: 15, display: "flex", alignItems: "center", gap: 6 }}>
            <Search size={16} /> 全文检索与批量查找替换
          </strong>
          <button className="btn btn-sm" onClick={onClose}>
            <X size={14} />
          </button>
        </div>

        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
          <div>
            <label className="field-label">查找内容</label>
            <input
              className="input"
              autoFocus
              placeholder="如 °C / Mpa / um 或正则表达式"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") runSearch();
              }}
            />
          </div>
          <div>
            <label className="field-label">替换为</label>
            <input
              className="input"
              placeholder="如 ℃ / MPa / μm"
              value={replacement}
              onChange={(e) => setReplacement(e.target.value)}
            />
          </div>
        </div>

        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            flexWrap: "wrap",
            gap: 10,
            marginTop: 10,
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
            <label className="checkbox-row">
              <input type="checkbox" checked={regex} onChange={(e) => setRegex(e.target.checked)} />
              正则 (Regex)
            </label>
            <label className="checkbox-row">
              <input
                type="checkbox"
                checked={caseSensitive}
                onChange={(e) => setCaseSensitive(e.target.checked)}
              />
              区分大小写
            </label>
            <select
              className="select"
              style={{ width: 140, padding: "3px 6px", fontSize: 12.5 }}
              value={scope}
              onChange={(e) => setScope(e.target.value)}
            >
              {SCOPE_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </div>

          <div style={{ display: "flex", gap: 8 }}>
            <button className="btn btn-sm btn-primary" onClick={runSearch} disabled={loading || !query}>
              <Search size={13} /> {loading ? "查找中..." : "全书查找"}
            </button>
            <button
              className="btn btn-sm btn-warn"
              onClick={() => runReplaceAll()}
              disabled={replacing || !query || matches.length === 0}
            >
              <Replace size={13} /> {replacing ? "替换中..." : "全书批量替换"}
            </button>
          </div>
        </div>

        {error && (
          <div style={{ background: "#fef2f2", color: "#b91c1c", padding: "8px 10px", borderRadius: 6, marginTop: 10 }}>
            {error}
          </div>
        )}

        {stats && (
          <div style={{ marginTop: 12, fontSize: 12.5, color: "var(--text-muted)" }}>
            共命中 <strong>{stats.total}</strong> 处，分布在 <strong>{stats.pages}</strong> 页（点击条目直接跳转校对）
          </div>
        )}

        <div
          style={{
            marginTop: 8,
            maxHeight: 320,
            overflowY: "auto",
            border: "1px solid var(--border)",
            borderRadius: 6,
            background: "var(--surface-alt)",
          }}
        >
          {matches.length === 0 ? (
            <div style={{ padding: 24, textAlign: "center", color: "var(--text-muted)", fontSize: 12.5 }}>
              {stats ? "未找到匹配项" : "输入关键词并按回车开始全书查找"}
            </div>
          ) : (
            matches.map((m, idx) => (
              <div
                key={`${m.page_index}-${m.block_id}-${m.target}-${m.row}-${m.col}-${idx}`}
                style={{
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  gap: 10,
                  padding: "8px 10px",
                  borderBottom: "1px solid var(--border)",
                  background: "#fff",
                }}
              >
                <div
                  style={{ flex: 1, cursor: "pointer", minWidth: 0 }}
                  onClick={() => {
                    onJumpToMatch(m.page_index, m.block_id);
                    onClose();
                  }}
                >
                  <div style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 12 }}>
                    <span className="status-tag status-parsing">
                      P{m.page_index + 1}
                      {m.display_page_num ? ` (${m.display_page_num})` : ""}
                    </span>
                    <span style={{ color: "var(--text-muted)" }}>
                      {m.block_type}
                      {m.target === "cell" && m.row !== null && m.col !== null ? ` [${m.row + 1},${m.col + 1}]` : ""}
                      {" · "}
                      {m.match_count} 处
                    </span>
                  </div>
                  <div
                    style={{
                      marginTop: 3,
                      fontSize: 12.5,
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                      whiteSpace: "nowrap",
                    }}
                  >
                    {m.snippet}
                  </div>
                </div>
                <div style={{ display: "flex", gap: 5, flexShrink: 0 }}>
                  <button
                    className="btn btn-sm"
                    title="仅替换该块内的匹配项"
                    disabled={replacing}
                    onClick={() => runReplaceAll(m)}
                  >
                    单块替换
                  </button>
                  <button
                    className="btn btn-sm btn-primary"
                    onClick={() => {
                      onJumpToMatch(m.page_index, m.block_id);
                      onClose();
                    }}
                  >
                    <ArrowRight size={12} /> 跳转
                  </button>
                </div>
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
};
