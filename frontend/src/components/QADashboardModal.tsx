import React, { useEffect, useState } from "react";
import { AlertTriangle, ArrowRight, Cpu, Loader2, ShieldCheck, Sparkles, X } from "lucide-react";
import { api } from "../api/client";

interface Props {
  open: boolean;
  projectId: string;
  onClose: () => void;
  onJumpToPage: (pageIndex: number, blockId?: string | null) => void;
  onProjectChanged: (message: string) => void;
}

export const QADashboardModal: React.FC<Props> = ({
  open,
  projectId,
  onClose,
  onJumpToPage,
  onProjectChanged,
}) => {
  const [report, setReport] = useState<Awaited<ReturnType<typeof api.getQaAudit>> | null>(null);
  const [loading, setLoading] = useState(false);
  const [runningBatch, setRunningBatch] = useState(false);
  const [batchMsg, setBatchMsg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setError(null);
    setBatchMsg(null);
    setLoading(true);
    api
      .getQaAudit(projectId)
      .then(setReport)
      .catch((e) => setError(String(e)))
      .finally(() => setLoading(false));
  }, [open, projectId]);

  if (!open) return null;

  const runFullAudit = async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.runQaAudit(projectId, true);
      setReport(res);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  };

  const triggerBatchRefine = async (engine: "local_xhigh" | "cloud_vlm") => {
    setRunningBatch(true);
    setError(null);
    setBatchMsg(null);
    try {
      const est = await api.batchRefine(projectId, { engine, dry_run: true, max_items: 30 });
      const count = est.candidate_count ?? 0;
      if (count === 0) {
        setBatchMsg("当前未发现需要批量精修的异常页/异常块。");
        return;
      }
      const label = engine === "local_xhigh" ? `本地 xhigh 重解析 ${count} 个异常页（免费）` : `云端 VLM 精修 ${count} 个异常块`;
      if (!window.confirm(`预计执行：${label}，是否立即开始？`)) return;

      const res = await api.batchRefine(projectId, { engine, dry_run: false, max_items: 30 });
      const summary =
        engine === "local_xhigh"
          ? `本地 xhigh 精修完成：共重解析 ${res.refined_count ?? 0} 页`
          : `云端批量精修完成：成功 ${res.refined_count ?? 0} 块，失败 ${res.failed_count ?? 0} 块（消耗 ${res.total_tokens ?? 0} tokens）`;
      setBatchMsg(summary);
      onProjectChanged(summary);
      await runFullAudit();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setRunningBatch(false);
    }
  };

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-card" style={{ width: "min(780px, 95vw)" }} onClick={(e) => e.stopPropagation()}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
          <strong style={{ fontSize: 15, display: "flex", alignItems: "center", gap: 6 }}>
            <ShieldCheck size={17} color="#15803d" /> 全本质量体检与批量精修台
          </strong>
          <button className="btn btn-sm" onClick={onClose}>
            <X size={14} />
          </button>
        </div>

        <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginBottom: 12 }}>
          <button className="btn btn-sm btn-primary" onClick={runFullAudit} disabled={loading}>
            {loading ? <Loader2 size={13} /> : <ShieldCheck size={13} />} 重新计算全本对齐度与质检
          </button>
          <button
            className="btn btn-sm"
            onClick={() => triggerBatchRefine("local_xhigh")}
            disabled={runningBatch || loading}
            title="使用本地 MinerU xhigh 对异常页免费二次重解析"
          >
            <Cpu size={13} /> 本地 xhigh 批量精修异常页（免费）
          </button>
          <button
            className="btn btn-sm btn-warn"
            onClick={() => triggerBatchRefine("cloud_vlm")}
            disabled={runningBatch || loading}
            title="仅对全书异常块/合并表/降级公式调用云端多模态精修"
          >
            <Sparkles size={13} /> 云端 AI 批量精修异常块
          </button>
        </div>

        {error && (
          <div style={{ background: "#fef2f2", color: "#b91c1c", padding: "8px 10px", borderRadius: 6, marginBottom: 10 }}>
            {error}
          </div>
        )}
        {batchMsg && (
          <div style={{ background: "var(--success-soft)", color: "var(--success)", padding: "8px 10px", borderRadius: 6, marginBottom: 10 }}>
            {batchMsg}
          </div>
        )}

        {report && (
          <>
            <div style={{ display: "grid", gridTemplateColumns: "repeat(5, 1fr)", gap: 8, marginBottom: 12 }}>
              <div className="card" style={{ padding: 10, textAlign: "center" }}>
                <div style={{ fontSize: 11.5, color: "var(--text-muted)" }}>综合健康分</div>
                <div
                  style={{
                    fontSize: 22,
                    fontWeight: 800,
                    color: report.health_score >= 85 ? "var(--success)" : report.health_score >= 65 ? "var(--warn)" : "var(--danger)",
                  }}
                >
                  {report.health_score}
                </div>
              </div>
              <div className="card" style={{ padding: 10, textAlign: "center" }}>
                <div style={{ fontSize: 11.5, color: "var(--text-muted)" }}>平均版面重合度</div>
                <div style={{ fontSize: 20, fontWeight: 700 }}>
                  {report.avg_alignment_score !== null ? `${Math.round(report.avg_alignment_score * 100)}%` : "待计算"}
                </div>
              </div>
              <div className="card" style={{ padding: 10, textAlign: "center" }}>
                <div style={{ fontSize: 11.5, color: "var(--text-muted)" }}>异常页数</div>
                <div style={{ fontSize: 20, fontWeight: 700 }}>{report.anomaly_pages}</div>
              </div>
              <div className="card" style={{ padding: 10, textAlign: "center" }}>
                <div style={{ fontSize: 11.5, color: "var(--text-muted)" }}>溢出微缩页</div>
                <div style={{ fontSize: 20, fontWeight: 700 }}>{report.overflow_pages}</div>
              </div>
              <div className="card" style={{ padding: 10, textAlign: "center" }}>
                <div style={{ fontSize: 11.5, color: "var(--text-muted)" }}>降级公式</div>
                <div style={{ fontSize: 20, fontWeight: 700 }}>{report.fallback_formulas}</div>
              </div>
            </div>

            {report.global_issues.length > 0 && (
              <div
                style={{
                  background: "var(--warn-bg)",
                  border: "1px solid #fcd34d",
                  borderRadius: 6,
                  padding: "8px 10px",
                  marginBottom: 12,
                  fontSize: 12.5,
                }}
              >
                <strong style={{ display: "flex", alignItems: "center", gap: 5, color: "#92400e", marginBottom: 4 }}>
                  <AlertTriangle size={13} /> 跨页规范一致性告警（{report.global_issues.length}）
                </strong>
                {report.global_issues.map((gi, idx) => (
                  <div
                    key={idx}
                    style={{ display: "flex", justifyContent: "space-between", alignItems: "center", padding: "3px 0" }}
                  >
                    <span>{gi.message}</span>
                    <button
                      className="btn btn-sm"
                      style={{ padding: "2px 6px", fontSize: 11.5 }}
                      onClick={() => {
                        onJumpToPage(gi.page_index, gi.block_id);
                        onClose();
                      }}
                    >
                      跳至 P{gi.page_index + 1}
                    </button>
                  </div>
                ))}
              </div>
            )}

            <div style={{ fontWeight: 700, fontSize: 13, marginBottom: 6 }}>按优先级排序的逐页体检清单</div>
            <div style={{ maxHeight: 280, overflowY: "auto", border: "1px solid var(--border)", borderRadius: 6 }}>
              {report.pages.map((p) => (
                <div
                  key={p.page_index}
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                    gap: 10,
                    padding: "7px 10px",
                    borderBottom: "1px solid var(--border)",
                    background: p.issues.length > 0 ? "#fffbeb" : "#fff",
                  }}
                >
                  <div style={{ minWidth: 0, flex: 1 }}>
                    <div style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 12.5 }}>
                      <strong>
                        P{p.page_index + 1}
                        {p.display_page_num ? ` (${p.display_page_num})` : ""}
                      </strong>
                      {p.alignment_score !== null && (
                        <span
                          className={`status-tag ${
                            p.alignment_score >= 0.65 ? "status-ready" : p.alignment_score >= 0.45 ? "status-paused" : "status-error"
                          }`}
                        >
                          重合度 {Math.round(p.alignment_score * 100)}%
                        </span>
                      )}
                      {p.issues.length === 0 ? (
                        <span style={{ color: "var(--success)", fontSize: 12 }}>无异常</span>
                      ) : (
                        <span style={{ color: "#92400e", fontSize: 12 }}>{p.issues[0]}</span>
                      )}
                    </div>
                  </div>
                  <button
                    className="btn btn-sm"
                    onClick={() => {
                      onJumpToPage(p.page_index);
                      onClose();
                    }}
                  >
                    定位校对 <ArrowRight size={12} />
                  </button>
                </div>
              ))}
            </div>
          </>
        )}
      </div>
    </div>
  );
};
