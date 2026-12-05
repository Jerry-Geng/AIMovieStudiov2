"use client";

import { useRef, useState } from "react";
import {
  exportWorkflowSharePackage,
  importWorkflowSharePackage,
  previewWorkflowSharePackage,
  type WorkflowSharePackage,
  type WorkflowSharePreview,
} from "@/lib/api";
import { AlertTriangle, CheckCircle2, Download, FileCheck2, Loader2, PackageOpen, Upload, X } from "lucide-react";

interface WorkflowSharePanelProps {
  projectId: string;
  onClose: () => void;
}

export function WorkflowSharePanel({ projectId, onClose }: WorkflowSharePanelProps) {
  const [templateId, setTemplateId] = useState("");
  const [name, setName] = useState("");
  const [packageData, setPackageData] = useState<WorkflowSharePackage | null>(null);
  const [preview, setPreview] = useState<WorkflowSharePreview | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const fileRef = useRef<HTMLInputElement | null>(null);

  const handleExport = async () => {
    if (!templateId.trim()) return;
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const exported = await exportWorkflowSharePackage(templateId.trim());
      const blob = new Blob([JSON.stringify(exported, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = `${exported.template.name || exported.template.id || "workflow"}.share.json`;
      anchor.click();
      URL.revokeObjectURL(url);
      setMessage("已导出脱敏分享包；未包含项目绑定、媒体文件或凭据。");
    } catch (err) {
      setError(err instanceof Error ? err.message : "分享包导出失败");
    } finally {
      setBusy(false);
    }
  };

  const loadPackage = (file: File) => {
    const reader = new FileReader();
    reader.onload = (event) => {
      try {
        const parsed = JSON.parse(String(event.target?.result || "")) as WorkflowSharePackage;
        setPackageData(parsed);
        setName(parsed.template?.name || file.name.replace(/\.json$/i, ""));
        setPreview(null);
        setError(null);
        setMessage("分享包已载入，请先执行预览校验。");
      } catch {
        setError("文件不是有效的 JSON 分享包");
      }
    };
    reader.readAsText(file);
  };

  const handlePreview = async () => {
    if (!packageData) return;
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      setPreview(await previewWorkflowSharePackage(packageData));
    } catch (err) {
      setError(err instanceof Error ? err.message : "分享包预览失败");
    } finally {
      setBusy(false);
    }
  };

  const handleImport = async () => {
    if (!packageData || !preview?.importable) return;
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const result = await importWorkflowSharePackage(packageData, {
        name: name.trim() || preview.template.name,
        ...(templateId.trim() ? { template_id: templateId.trim() } : {}),
        project_id: projectId,
      });
      setMessage(`已导入“${result.template.name}” v${result.template.current_version}；项目绑定已限定为 ${projectId}。`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "分享包导入失败");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-center justify-center p-6" onClick={onClose}>
      <div className="bg-studio-panel border border-studio-border rounded-xl w-full max-w-3xl max-h-[90vh] overflow-hidden shadow-2xl" onClick={(event) => event.stopPropagation()}>
        <div className="flex items-center justify-between px-5 py-3 border-b border-studio-border"><div className="flex items-center gap-2"><PackageOpen className="w-4 h-4 text-studio-accent" /><div><h2 className="text-sm font-semibold">工作流分享与导入</h2><p className="text-[10px] text-studio-muted">脱敏 JSON 包 · 不含媒体、项目绑定和凭据 · 当前项目：{projectId}</p></div></div><button onClick={onClose} className="p-1.5 rounded hover:bg-studio-panelHover text-studio-muted hover:text-white"><X className="w-4 h-4" /></button></div>
        <div className="overflow-auto max-h-[calc(90vh-56px)] p-5 space-y-4">
          {error && <div className="p-2 rounded bg-studio-danger/10 border border-studio-danger/30 text-xs text-studio-danger">{error}</div>}
          {message && <div className="p-2 rounded bg-green-500/10 border border-green-500/20 text-xs text-green-300">{message}</div>}
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <section className="border border-studio-border rounded-lg p-3 space-y-2.5">
              <h3 className="text-xs font-semibold flex items-center gap-1.5"><Download className="w-3.5 h-3.5 text-studio-accent" />导出分享包</h3>
              <p className="text-[10px] text-studio-muted">填写模板仓库中的 template ID。导出会重新脱敏 payload，且不带出原项目绑定。</p>
              <input value={templateId} onChange={(event) => setTemplateId(event.target.value.replace(/[^a-zA-Z0-9_-]/g, "_"))} placeholder="Template ID，例如 story-workflow" className="w-full bg-studio-bg border border-studio-border rounded px-2 py-1.5 text-xs font-mono focus:outline-none focus:border-studio-accent" />
              <button onClick={() => void handleExport()} disabled={busy || !templateId.trim()} className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded bg-studio-accent text-white text-xs disabled:opacity-40"><Download className="w-3 h-3" />导出脱敏包</button>
            </section>
            <section className="border border-studio-border rounded-lg p-3 space-y-2.5">
              <h3 className="text-xs font-semibold flex items-center gap-1.5"><Upload className="w-3.5 h-3.5 text-studio-accent" />导入分享包</h3>
              <p className="text-[10px] text-studio-muted">先载入 JSON，再预览依赖和版本兼容性；预览不会写入模板仓库。</p>
              <button onClick={() => fileRef.current?.click()} className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded border border-studio-border text-xs text-studio-muted hover:text-studio-text"><Upload className="w-3 h-3" />选择 .share.json</button>
              <input ref={fileRef} type="file" accept=".json" className="hidden" onChange={(event) => { const file = event.target.files?.[0]; if (file) loadPackage(file); event.target.value = ""; }} />
              <input value={name} onChange={(event) => setName(event.target.value)} placeholder="导入后的模板名称" disabled={!packageData} className="w-full bg-studio-bg border border-studio-border rounded px-2 py-1.5 text-xs focus:outline-none focus:border-studio-accent disabled:opacity-40" />
              <div className="flex gap-1.5"><button onClick={() => void handlePreview()} disabled={busy || !packageData} className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded border border-studio-border text-xs disabled:opacity-40"><FileCheck2 className="w-3 h-3" />预览校验</button><button onClick={() => void handleImport()} disabled={busy || !preview?.importable} className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded bg-emerald-600 text-white text-xs disabled:opacity-40"><CheckCircle2 className="w-3 h-3" />确认导入</button></div>
            </section>
          </div>
          {busy && <div className="flex items-center gap-2 text-xs text-studio-muted"><Loader2 className="w-3.5 h-3.5 animate-spin" />处理中…</div>}
          {preview && <section className="border border-studio-border rounded-lg p-3 space-y-2"><div className="flex items-center justify-between"><h3 className="text-xs font-semibold">预览结果</h3><span className={`text-[10px] ${preview.importable ? "text-green-400" : "text-amber-300"}`}>{preview.status} · {preview.importable ? "可导入" : "不可导入"}</span></div>{preview.errors.length > 0 && <div className="text-[10px] text-red-300 space-y-0.5">{preview.errors.map((item) => <p key={item}>• {item}</p>)}</div>}{preview.warnings.length > 0 && <div className="text-[10px] text-amber-200 space-y-0.5">{preview.warnings.map((item) => <p key={item}>• {item}</p>)}</div>}<div className="grid grid-cols-2 md:grid-cols-4 gap-2 text-[10px]"><div>节点：{preview.dependencies.node_types.length}</div><div>模型：{preview.dependencies.models.length}</div><div>生成器：{preview.dependencies.generators.length}</div><div>负载：{preview.payload_bytes} B</div></div>{preview.validation.missing_nodes.length > 0 && <p className="text-[10px] text-amber-300">缺少节点：{preview.validation.missing_nodes.join(", ")}</p>}{preview.validation.missing_models.length > 0 && <p className="text-[10px] text-amber-300">缺少模型：{preview.validation.missing_models.map((item) => item.filename).join(", ")}</p>}<p className="text-[9px] text-studio-muted">包哈希：{preview.package_hash.slice(0, 16)}… · 路径脱敏 {preview.redaction.paths} 项 · 嵌入数据脱敏 {preview.redaction.embedded_blobs} 项</p></section>}
          <div className="flex items-start gap-2 p-2.5 rounded border border-amber-500/30 bg-amber-500/10 text-[10px] text-amber-200"><AlertTriangle className="w-3.5 h-3.5 shrink-0 mt-0.5" /><span>分享包只携带工作流结构、提示词模板和模型/节点依赖名称；缺少依赖时允许作为 incomplete 模板保存，但不会伪装成可直接运行。</span></div>
        </div>
      </div>
    </div>
  );
}
