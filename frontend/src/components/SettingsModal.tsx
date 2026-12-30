import React, { useEffect, useRef, useState } from "react";
import { CheckCircle2, Cpu, HardDrive, Loader2, PlugZap, Trash2, Type, Upload, X } from "lucide-react";
import { api } from "../api/client";
import type { CloudPreset, FontSlotMapping, FontsInfo, RuntimeSettings } from "../types/ir";

interface Props {
  open: boolean;
  onClose: () => void;
}

export const SettingsModal: React.FC<Props> = ({ open, onClose }) => {
  const [tab, setTab] = useState<"engine" | "fonts" | "storage">("engine");
  const [settings, setSettings] = useState<RuntimeSettings | null>(null);
  const [presets, setPresets] = useState<CloudPreset[]>([]);
  const [fontsInfo, setFontsInfo] = useState<FontsInfo | null>(null);
  const [slotDraft, setSlotDraft] = useState<FontSlotMapping | null>(null);
  const [storageInfo, setStorageInfo] = useState<Awaited<ReturnType<typeof api.getStorageStats>> | null>(null);
  const [cleanOpts, setCleanOpts] = useState({ clean_work: true, clean_previews: false, clean_tmp_cache: true });
  const [cleaning, setCleaning] = useState(false);
  const [cleanMsg, setCleanMsg] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [uploadingFont, setUploadingFont] = useState(false);
  const [testMsg, setTestMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const fontInputRef = useRef<HTMLInputElement>(null);

  const loadFonts = async () => {
    const info = await api.getFonts();
    setFontsInfo(info);
    setSlotDraft(info.slot_mapping);
  };

  const loadStorage = async () => {
    const info = await api.getStorageStats();
    setStorageInfo(info);
  };

  useEffect(() => {
    if (!open) return;
    setTestMsg(null);
    setCleanMsg(null);
    setError(null);
    api
      .getSettings()
      .then((res) => {
        setSettings(res.settings);
        setPresets(res.presets);
      })
      .catch((e) => setError(String(e)));
    loadFonts().catch((e) => setError(String(e)));
    loadStorage().catch(() => {});
  }, [open]);

  useEffect(() => {
    if (!open || !fontsInfo?.classifier.retraining) return;
    const timer = window.setInterval(() => {
      loadFonts().catch(() => {});
    }, 2000);
    return () => window.clearInterval(timer);
  }, [open, fontsInfo?.classifier.retraining]);

  if (!open) return null;

  const handleSave = async () => {
    setSaving(true);
    setError(null);
    try {
      if (settings) await api.saveSettings(settings);
      if (slotDraft) await api.saveFontSlots(slotDraft);
      onClose();
    } catch (e) {
      setError(String(e));
    } finally {
      setSaving(false);
    }
  };

  const handleTest = async () => {
    if (!settings) return;
    setTesting(true);
    setTestMsg(null);
    try {
      const res = await api.testCloud(settings.cloud_vlm);
      setTestMsg({ ok: true, text: `连通成功 (${res.latency_ms} ms) — 模型回复: ${res.reply}` });
    } catch (e) {
      setTestMsg({ ok: false, text: e instanceof Error ? e.message : String(e) });
    } finally {
      setTesting(false);
    }
  };

  const handleUploadFont = async (file: File) => {
    setUploadingFont(true);
    setError(null);
    try {
      await api.uploadFont(file);
      await loadFonts();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setUploadingFont(false);
    }
  };

  const handleRetrain = async () => {
    try {
      const res = await api.retrainFontClassifier();
      setTestMsg({ ok: true, text: res.message });
      await loadFonts();
    } catch (e) {
      setError(String(e));
    }
  };

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-card" style={{ width: "min(700px, 95vw)" }} onClick={(e) => e.stopPropagation()}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
          <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
            <button
              className={`btn btn-sm ${tab === "engine" ? "btn-active" : ""}`}
              onClick={() => setTab("engine")}
            >
              <Cpu size={14} /> 引擎与云端 API
            </button>
            <button
              className={`btn btn-sm ${tab === "fonts" ? "btn-active" : ""}`}
              onClick={() => setTab("fonts")}
            >
              <Type size={14} /> 字体库与印刷槽位映射
            </button>
            <button
              className={`btn btn-sm ${tab === "storage" ? "btn-active" : ""}`}
              onClick={() => {
                setTab("storage");
                loadStorage().catch(() => {});
              }}
            >
              <HardDrive size={14} /> 磁盘空间与维护
            </button>
          </div>
          <button className="btn btn-sm" onClick={onClose}>
            <X size={15} />
          </button>
        </div>

        {error && (
          <div style={{ background: "#fef2f2", color: "#b91c1c", padding: "8px 10px", borderRadius: 6, marginBottom: 12 }}>
            {error}
          </div>
        )}

        {tab === "engine" && settings && (
          <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
            <div className="card" style={{ padding: 12 }}>
              <div style={{ fontWeight: 700, marginBottom: 10 }}>本地 GPU 解析引擎（默认优先）</div>
              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: 10 }}>
                <div>
                  <label className="field-label">默认解析引擎</label>
                  <select
                    className="select"
                    value={settings.default_parser}
                    onChange={(e) => setSettings({ ...settings, default_parser: e.target.value })}
                  >
                    <option value="mineru">MinerU (本地 RTX GPU)</option>
                    <option value="mock">Mock 调试适配器</option>
                  </select>
                </div>
                <div>
                  <label className="field-label">MinerU 解析档位</label>
                  <select
                    className="select"
                    value={settings.mineru_backend}
                    onChange={(e) => setSettings({ ...settings, mineru_backend: e.target.value })}
                  >
                    <option value="high">high (PyTorch 全管线)</option>
                    <option value="xhigh">xhigh (MinerU2.5-Pro VLM)</option>
                    <option value="medium">medium (平衡)</option>
                    <option value="flash">flash (极速)</option>
                  </select>
                </div>
                <div>
                  <label className="field-label">断点批次页数</label>
                  <input
                    className="input"
                    type="number"
                    min={1}
                    max={50}
                    value={settings.mineru_batch_pages}
                    onChange={(e) =>
                      setSettings({ ...settings, mineru_batch_pages: Math.max(1, Number(e.target.value) || 10) })
                    }
                  />
                </div>
              </div>
            </div>

            <div className="card" style={{ padding: 12 }}>
              <div style={{ fontWeight: 700, marginBottom: 8 }}>云端多模态 API（OpenAI 兼容，按需局部/整页精修）</div>
              <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginBottom: 10 }}>
                {presets.map((p) => (
                  <button
                    key={p.id}
                    className={`btn btn-sm ${settings.cloud_vlm.api_base === p.api_base ? "btn-active" : ""}`}
                    onClick={() =>
                      setSettings({
                        ...settings,
                        cloud_vlm: { ...settings.cloud_vlm, api_base: p.api_base, model: p.default_model },
                      })
                    }
                  >
                    {p.label}
                  </button>
                ))}
              </div>

              <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                <div>
                  <label className="field-label">API Base URL</label>
                  <input
                    className="input mono"
                    value={settings.cloud_vlm.api_base}
                    onChange={(e) =>
                      setSettings({
                        ...settings,
                        cloud_vlm: { ...settings.cloud_vlm, api_base: e.target.value },
                      })
                    }
                  />
                </div>
                <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
                  <div>
                    <label className="field-label">模型名称 (Model)</label>
                    <input
                      className="input mono"
                      value={settings.cloud_vlm.model}
                      onChange={(e) =>
                        setSettings({
                          ...settings,
                          cloud_vlm: { ...settings.cloud_vlm, model: e.target.value },
                        })
                      }
                    />
                  </div>
                  <div>
                    <label className="field-label">超时时间 (秒)</label>
                    <input
                      className="input"
                      type="number"
                      min={10}
                      max={600}
                      value={settings.cloud_vlm.timeout_sec}
                      onChange={(e) =>
                        setSettings({
                          ...settings,
                          cloud_vlm: { ...settings.cloud_vlm, timeout_sec: Number(e.target.value) || 120 },
                        })
                      }
                    />
                  </div>
                </div>
                <div>
                  <label className="field-label">API Key（仅保存在本机 SQLite）</label>
                  <input
                    className="input mono"
                    type="password"
                    placeholder="sk-..."
                    value={settings.cloud_vlm.api_key}
                    onChange={(e) =>
                      setSettings({
                        ...settings,
                        cloud_vlm: { ...settings.cloud_vlm, api_key: e.target.value },
                      })
                    }
                  />
                </div>
              </div>

              <div style={{ display: "flex", alignItems: "center", gap: 10, marginTop: 12 }}>
                <button className="btn btn-sm" onClick={handleTest} disabled={testing}>
                  {testing ? <Loader2 size={14} /> : <PlugZap size={14} />} 测试连通性
                </button>
                {testMsg && (
                  <span style={{ fontSize: 12, color: testMsg.ok ? "var(--success)" : "var(--danger)" }}>
                    {testMsg.text}
                  </span>
                )}
              </div>
            </div>
          </div>
        )}

        {tab === "fonts" && fontsInfo && slotDraft && (
          <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            <div className="card" style={{ padding: 12 }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 8 }}>
                <strong>自定义印刷字库（data/fonts）</strong>
                <div>
                  <input
                    ref={fontInputRef}
                    type="file"
                    accept=".ttf,.otf,.ttc"
                    style={{ display: "none" }}
                    onChange={(e) => {
                      const f = e.target.files?.[0];
                      if (f) handleUploadFont(f);
                      e.target.value = "";
                    }}
                  />
                  <button
                    className="btn btn-sm btn-primary"
                    onClick={() => fontInputRef.current?.click()}
                    disabled={uploadingFont}
                  >
                    <Upload size={13} /> {uploadingFont ? "上传中..." : "上传方正 / GB2312 等字体"}
                  </button>
                </div>
              </div>
              {fontsInfo.custom_fonts.length === 0 ? (
                <div style={{ fontSize: 12.5, color: "var(--text-muted)" }}>
                  暂未上传额外字体，当前直接使用本机已安装的 {fontsInfo.available_families.length} 个字体族。
                </div>
              ) : (
                <div style={{ display: "flex", flexDirection: "column", gap: 5 }}>
                  {fontsInfo.custom_fonts.map((cf) => (
                    <div
                      key={cf.filename}
                      style={{
                        display: "flex",
                        justifyContent: "space-between",
                        alignItems: "center",
                        padding: "5px 8px",
                        background: "var(--surface-alt)",
                        borderRadius: 6,
                        fontSize: 12.5,
                      }}
                    >
                      <span>
                        <strong>{cf.filename}</strong> ({cf.size_kb} KB) — 识别字体族：
                        {cf.families.join(", ") || "自动加载"}
                      </span>
                      <button
                        className="btn btn-sm btn-danger"
                        onClick={async () => {
                          await api.deleteFont(cf.filename);
                          loadFonts();
                        }}
                      >
                        <Trash2 size={12} />
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div className="card" style={{ padding: 12 }}>
              <div style={{ fontWeight: 700, marginBottom: 8 }}>8 大印刷字体槽位首选映射</div>
              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
                {(Object.keys(slotDraft) as (keyof FontSlotMapping)[]).map((slotKey) => (
                  <div key={slotKey}>
                    <label className="field-label">{fontsInfo.slot_labels[slotKey] || slotKey}</label>
                    <select
                      className="select"
                      value={slotDraft[slotKey]}
                      onChange={(e) => setSlotDraft({ ...slotDraft, [slotKey]: e.target.value })}
                    >
                      {!fontsInfo.available_families.includes(slotDraft[slotKey]) && (
                        <option value={slotDraft[slotKey]}>{slotDraft[slotKey]}</option>
                      )}
                      {fontsInfo.available_families.map((fam) => (
                        <option key={fam} value={fam}>
                          {fam}
                        </option>
                      ))}
                    </select>
                  </div>
                ))}
              </div>
            </div>

            <div className="card" style={{ padding: 12, display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <div style={{ fontSize: 12.5 }}>
                <strong>本地 PyTorch 印刷字体分类器：</strong>
                {fontsInfo.classifier.retraining ? (
                  <span style={{ color: "var(--primary)" }}>
                    正在微调中 · Epoch {fontsInfo.classifier.epoch ?? 0}/{fontsInfo.classifier.total_epochs ?? 16}
                    {fontsInfo.classifier.current_metrics?.val_family_acc
                      ? ` · 当前字体准确率 ${Math.round(fontsInfo.classifier.current_metrics.val_family_acc * 100)}%`
                      : ""}
                  </span>
                ) : fontsInfo.classifier.trained ? (
                  <span style={{ color: "var(--success)" }}>
                    已就绪 ({fontsInfo.classifier.size_mb} MB · {fontsInfo.classifier.device})
                    {fontsInfo.classifier.metrics?.val_family_acc
                      ? ` · 字体 ${Math.round(Number(fontsInfo.classifier.metrics.val_family_acc) * 100)}% / 粗体 ${Math.round(
                          Number(fontsInfo.classifier.metrics.val_bold_acc) * 100
                        )}% / 斜体 ${Math.round(Number(fontsInfo.classifier.metrics.val_italic_acc) * 100)}%`
                      : ""}
                  </span>
                ) : (
                  <span style={{ color: "var(--warn)" }}>尚未训练（当前使用启发式回退）</span>
                )}
                {fontsInfo.classifier.last_error && (
                  <div style={{ color: "var(--danger)", marginTop: 4 }}>
                    上次训练出错：{fontsInfo.classifier.last_error}
                  </div>
                )}
              </div>
              <button
                className="btn btn-sm"
                onClick={handleRetrain}
                disabled={fontsInfo.classifier.retraining}
              >
                {fontsInfo.classifier.retraining ? "GPU 训练中..." : "用当前字库重新微调"}
              </button>
            </div>
          </div>
        )}

        {tab === "storage" && storageInfo && (
          <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: 10 }}>
              <div className="card" style={{ padding: 10, textAlign: "center" }}>
                <div style={{ fontSize: 12, color: "var(--text-muted)" }}>运行期缓存 (.cache)</div>
                <div style={{ fontSize: 18, fontWeight: 700 }}>{storageInfo.cache_total_mb} MB</div>
              </div>
              <div className="card" style={{ padding: 10, textAlign: "center" }}>
                <div style={{ fontSize: 12, color: "var(--text-muted)" }}>项目总占用 (data/projects)</div>
                <div style={{ fontSize: 18, fontWeight: 700 }}>{storageInfo.projects_total_mb} MB</div>
              </div>
              <div className="card" style={{ padding: 10, textAlign: "center" }}>
                <div style={{ fontSize: 12, color: "var(--text-muted)" }}>可安全释放临时文件</div>
                <div style={{ fontSize: 18, fontWeight: 700, color: "var(--success)" }}>
                  {storageInfo.reclaimable_mb} MB
                </div>
              </div>
            </div>

            <div className="card" style={{ padding: 12 }}>
              <div style={{ fontWeight: 700, marginBottom: 8 }}>一键安全清理</div>
              <div style={{ display: "flex", gap: 14, flexWrap: "wrap", marginBottom: 10 }}>
                <label className="checkbox-row">
                  <input
                    type="checkbox"
                    checked={cleanOpts.clean_work}
                    onChange={(e) => setCleanOpts({ ...cleanOpts, clean_work: e.target.checked })}
                  />
                  清理已完成项目的临时批次文件 (work/)
                </label>
                <label className="checkbox-row">
                  <input
                    type="checkbox"
                    checked={cleanOpts.clean_tmp_cache}
                    onChange={(e) => setCleanOpts({ ...cleanOpts, clean_tmp_cache: e.target.checked })}
                  />
                  清理 .cache/tmp 临时目录
                </label>
                <label className="checkbox-row">
                  <input
                    type="checkbox"
                    checked={cleanOpts.clean_previews}
                    onChange={(e) => setCleanOpts({ ...cleanOpts, clean_previews: e.target.checked })}
                  />
                  清空单页预览缓存 (preview/)
                </label>
              </div>
              <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                <button
                  className="btn btn-sm btn-warn"
                  disabled={cleaning}
                  onClick={async () => {
                    setCleaning(true);
                    setCleanMsg(null);
                    try {
                      const res = await api.runStorageCleanup(cleanOpts);
                      setCleanMsg(`清理完成：共释放 ${res.freed_mb} MB（涉及 ${res.cleaned_projects} 个项目）`);
                      await loadStorage();
                    } catch (e) {
                      setError(e instanceof Error ? e.message : String(e));
                    } finally {
                      setCleaning(false);
                    }
                  }}
                >
                  <Trash2 size={13} /> {cleaning ? "清理中..." : "立即执行清理"}
                </button>
                {cleanMsg && <span style={{ fontSize: 12.5, color: "var(--success)" }}>{cleanMsg}</span>}
              </div>
            </div>

            {storageInfo.projects.length > 0 && (
              <div className="card" style={{ padding: 10, maxHeight: 190, overflowY: "auto" }}>
                <div style={{ fontWeight: 700, fontSize: 12.5, marginBottom: 6 }}>各项目空间分布</div>
                {storageInfo.projects.map((p) => (
                  <div
                    key={p.id}
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      fontSize: 12,
                      padding: "4px 0",
                      borderBottom: "1px solid var(--border)",
                    }}
                  >
                    <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", maxWidth: 260 }}>
                      {p.name}
                    </span>
                    <span style={{ color: "var(--text-muted)" }}>
                      总计 <strong>{p.total_mb} MB</strong>（work {p.work_mb} / pages {p.pages_mb} / preview {p.preview_mb}）
                    </span>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 14 }}>
          <button className="btn" onClick={onClose}>
            取消
          </button>
          <button className="btn btn-primary" onClick={handleSave} disabled={saving}>
            <CheckCircle2 size={15} /> {saving ? "保存中..." : "保存设置"}
          </button>
        </div>
      </div>
    </div>
  );
};
