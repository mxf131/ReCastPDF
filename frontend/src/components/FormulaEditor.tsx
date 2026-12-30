import React, { useEffect, useRef, useState } from "react";
import { api } from "../api/client";

interface Props {
  projectId: string;
  value: string;
  onChange: (nextLatex: string) => void;
}

const QUICK_SYMBOLS: { label: string; snippet: string }[] = [
  { label: "±", snippet: "\\pm " },
  { label: "≤", snippet: "\\le " },
  { label: "≥", snippet: "\\ge " },
  { label: "×", snippet: "\\times " },
  { label: "÷", snippet: "\\div " },
  { label: "℃", snippet: "^{\\circ}\\mathrm{C}" },
  { label: "μ", snippet: "\\mu " },
  { label: "Ω", snippet: "\\Omega " },
  { label: "分式", snippet: "\\frac{a}{b}" },
  { label: "根号", snippet: "\\sqrt{x}" },
  { label: "上标", snippet: "^{2}" },
  { label: "下标", snippet: "_{i}" },
  { label: "求和", snippet: "\\sum_{i=1}^{n}" },
  { label: "反应箭头", snippet: "\\xrightarrow{\\mathrm{条件}}" },
  { label: "化学式", snippet: "\\ce{2H2O2 ->[MnO2] 2H2O + O2 ^}" },
];

export const FormulaEditor: React.FC<Props> = ({ projectId, value, onChange }) => {
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);
  const [previewErr, setPreviewErr] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const taRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    const trimmed = value.trim();
    if (!trimmed) {
      setPreviewUrl(null);
      setPreviewErr(null);
      return;
    }

    let cancelled = false;
    let createdUrl: string | null = null;
    const timer = window.setTimeout(async () => {
      setLoading(true);
      setPreviewErr(null);
      try {
        const blob = await api.formulaPreviewBlob(projectId, trimmed);
        if (cancelled) return;
        createdUrl = URL.createObjectURL(blob);
        setPreviewUrl((prev) => {
          if (prev) URL.revokeObjectURL(prev);
          return createdUrl;
        });
      } catch (e) {
        if (!cancelled) {
          setPreviewErr(e instanceof Error ? e.message : String(e));
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    }, 420);

    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [projectId, value]);

  const insertSnippet = (snippet: string) => {
    const ta = taRef.current;
    if (!ta) {
      onChange(value + snippet);
      return;
    }
    const start = ta.selectionStart ?? value.length;
    const end = ta.selectionEnd ?? value.length;
    const next = value.slice(0, start) + snippet + value.slice(end);
    onChange(next);
    window.requestAnimationFrame(() => {
      ta.focus();
      const pos = start + snippet.length;
      ta.setSelectionRange(pos, pos);
    });
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
      <div
        style={{
          minHeight: 54,
          border: "1px solid var(--border)",
          borderRadius: 6,
          background: "#fff",
          padding: 8,
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          overflowX: "auto",
        }}
      >
        {loading ? (
          <span style={{ fontSize: 12, color: "var(--text-muted)" }}>实时渲染公式中...</span>
        ) : previewErr ? (
          <span style={{ fontSize: 11.5, color: "var(--danger)" }}>{previewErr}</span>
        ) : previewUrl ? (
          <img src={previewUrl} alt="Formula preview" style={{ maxHeight: 84, maxWidth: "100%" }} />
        ) : (
          <span style={{ fontSize: 12, color: "var(--text-muted)" }}>输入 LaTeX 或化学式即可实时预览</span>
        )}
      </div>

      <div style={{ display: "flex", flexWrap: "wrap", gap: 4 }}>
        {QUICK_SYMBOLS.map((sym) => (
          <button
            key={sym.label}
            type="button"
            className="btn btn-sm"
            style={{ padding: "2px 6px", fontSize: 11.5 }}
            onClick={() => insertSnippet(sym.snippet)}
          >
            {sym.label}
          </button>
        ))}
      </div>

      <div>
        <label className="field-label">LaTeX / 化学式源码（支持 \ce&#123;...&#125; 自动转 MiTeX）</label>
        <textarea
          ref={taRef}
          className="textarea mono"
          style={{ minHeight: 95 }}
          value={value}
          onChange={(e) => onChange(e.target.value)}
        />
      </div>
    </div>
  );
};
