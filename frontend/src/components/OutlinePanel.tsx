import React, { useCallback, useEffect, useState } from "react";
import { AlertTriangle, BookMarked, RefreshCw } from "lucide-react";
import { api } from "../api/client";

interface HeadingItem {
  page_index: number;
  display_page_num: string | null;
  block_id: string;
  text: string;
  level: number;
  clause_number: string | null;
  warnings: string[];
}

interface TocItem {
  page_index: number;
  block_id: string;
  text: string;
  toc_page_ref: string | null;
  matched_page_index: number | null;
  actual_page_num: string | null;
  mismatch: boolean;
}

interface Props {
  projectId: string;
  currentPageIndex: number;
  refreshSignal: number;
  onJump: (pageIndex: number, blockId: string) => void;
}

export const OutlinePanel: React.FC<Props> = ({ projectId, currentPageIndex, refreshSignal, onJump }) => {
  const [headings, setHeadings] = useState<HeadingItem[]>([]);
  const [tocEntries, setTocEntries] = useState<TocItem[]>([]);
  const [warningsCount, setWarningsCount] = useState(0);
  const [loading, setLoading] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await api.getOutline(projectId);
      setHeadings(res.headings);
      setTocEntries(res.toc_entries);
      setWarningsCount(res.warnings_count);
    } catch {
      // ignore transient errors
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => {
    load();
  }, [load, refreshSignal]);

  const mismatchedToc = tocEntries.filter((t) => t.mismatch);

  return (
    <div style={{ display: "flex", flexDirection: "column", height: "100%", overflow: "hidden" }}>
      <div
        style={{
          padding: "6px 8px",
          borderBottom: "1px solid var(--border)",
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          fontSize: 11.5,
          color: "var(--text-muted)",
        }}
      >
        <span>
          <BookMarked size={12} style={{ verticalAlign: -2 }} /> {headings.length} 条书签
          {warningsCount > 0 ? ` · ${warningsCount} 告警` : ""}
        </span>
        <button className="btn btn-sm" style={{ padding: "2px 5px" }} onClick={load} disabled={loading} title="刷新大纲">
          <RefreshCw size={11} />
        </button>
      </div>

      <div className="page-rail-list">
        {mismatchedToc.length > 0 && (
          <div
            style={{
              background: "var(--warn-bg)",
              border: "1px solid #fcd34d",
              borderRadius: 6,
              padding: "6px 7px",
              marginBottom: 6,
              fontSize: 11.5,
              color: "#92400e",
            }}
          >
            <div style={{ fontWeight: 700, display: "flex", alignItems: "center", gap: 4 }}>
              <AlertTriangle size={11} /> 目次页码不一致 ({mismatchedToc.length})
            </div>
            {mismatchedToc.slice(0, 6).map((t) => (
              <div
                key={t.block_id}
                style={{ marginTop: 3, cursor: "pointer", textDecoration: "underline" }}
                onClick={() => onJump(t.page_index, t.block_id)}
              >
                {t.text.slice(0, 14)}：目次 {t.toc_page_ref} ≠ 实际 {t.actual_page_num}
              </div>
            ))}
          </div>
        )}

        {headings.length === 0 ? (
          <div style={{ padding: 14, textAlign: "center", fontSize: 12, color: "var(--text-muted)" }}>
            暂未识别到书签标题
          </div>
        ) : (
          headings.map((h) => {
            const hasWarn = h.warnings.length > 0;
            return (
              <div
                key={`${h.page_index}-${h.block_id}`}
                className={`page-item ${h.page_index === currentPageIndex ? "active" : ""} ${hasWarn ? "has-anomaly" : ""}`}
                style={{
                  paddingLeft: 6 + (Math.min(4, Math.max(1, h.level)) - 1) * 10,
                  flexDirection: "column",
                  alignItems: "stretch",
                  gap: 2,
                }}
                title={hasWarn ? h.warnings.join("；") : `${h.text} (P${h.page_index + 1})`}
                onClick={() => onJump(h.page_index, h.block_id)}
              >
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 4 }}>
                  <span
                    style={{
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                      whiteSpace: "nowrap",
                      fontSize: 12,
                    }}
                  >
                    {h.text}
                  </span>
                  <span style={{ fontSize: 10.5, color: "var(--text-muted)", flexShrink: 0 }}>
                    {h.display_page_num || `P${h.page_index + 1}`}
                  </span>
                </div>
                {hasWarn && (
                  <div style={{ fontSize: 10.5, color: "#b45309", display: "flex", alignItems: "center", gap: 3 }}>
                    <AlertTriangle size={10} /> {h.warnings[0]}
                  </div>
                )}
              </div>
            );
          })
        )}
      </div>
    </div>
  );
};
