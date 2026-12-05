"use client";

import { useCallback, useEffect, useState } from "react";
import { Copy, Loader2, Play, RefreshCw, Save, X } from "lucide-react";
import {
  addDirectorTemplateVersion,
  createDirectorTemplate,
  instantiateDirectorTemplate,
  listDirectorTemplates,
  listProjects,
  type DirectorTemplateSummary,
  type ProjectResponse,
} from "@/lib/api";

type Props = {
  projectId: string;
  hasNodes: boolean;
};

function parseMapping(value: string): Record<string, string> {
  const parsed: unknown = JSON.parse(value || "{}");
  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) throw new Error("映射必须是 JSON 对象");
  const result: Record<string, string> = {};
  Object.entries(parsed).forEach(([key, item]) => {
    if (typeof item !== "string") throw new Error(`映射值必须是字符串：${key}`);
    result[key] = item;
  });
  return result;
}

export function DirectorTemplateControls({ projectId, hasNodes }: Props) {
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [templates, setTemplates] = useState<DirectorTemplateSummary[]>([]);
  const [projects, setProjects] = useState<ProjectResponse[]>([]);
  const [selectedTemplateId, setSelectedTemplateId] = useState("");
  const [targetProjectId, setTargetProjectId] = useState("");
  const [name, setName] = useState("可复用导演模板");
  const [description, setDescription] = useState("");
  const [assetMapping, setAssetMapping] = useState("{}");
  const [shotMapping, setShotMapping] = useState("{}");
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const [templateResponse, projectResponse] = await Promise.all([listDirectorTemplates(), listProjects()]);
      setTemplates(templateResponse.templates);
      setProjects(projectResponse);
      if (!targetProjectId) {
        setTargetProjectId(projectResponse.find((project) => project.id !== projectId)?.id || projectId);
      }
      if (!selectedTemplateId && templateResponse.templates.length > 0) setSelectedTemplateId(templateResponse.templates[0].id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "导演模板加载失败");
    } finally {
      setLoading(false);
    }
  }, [projectId, selectedTemplateId, targetProjectId]);

  useEffect(() => {
    if (open) void load();
  }, [load, open]);

  const run = async (operation: () => Promise<void>) => {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      await operation();
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "导演模板操作失败");
    } finally {
      setBusy(false);
    }
  };

  const saveTemplate = () => {
    if (!hasNodes) {
      setError("当前项目没有工作节点");
      return;
    }
    void run(async () => {
      const result = await createDirectorTemplate(name.trim() || "可复用导演模板", projectId, description.trim());
      setSelectedTemplateId(result.template.id);
      setMessage(`已保存模板 v${result.template.current_version}`);
    });
  };

  const updateTemplate = () => {
    if (!selectedTemplateId) {
      setError("请先选择模板");
      return;
    }
    void run(async () => {
      const result = await addDirectorTemplateVersion(selectedTemplateId, projectId, description.trim());
      setMessage(`已创建模板 v${result.version}；已有项目不会被覆盖`);
    });
  };

  const instantiate = () => {
    if (!selectedTemplateId || !targetProjectId) {
      setError("请选择模板和目标项目");
      return;
    }
    void run(async () => {
      const result = await instantiateDirectorTemplate(
        selectedTemplateId,
        targetProjectId,
        parseMapping(assetMapping),
        parseMapping(shotMapping),
      );
      setMessage(`已复制 ${result.summary.nodes_added} 个节点到 ${targetProjectId}；待绑定引用 ${result.summary.unresolved_references} 个`);
    });
  };

  return (
    <div className="relative">
      <button type="button" onClick={() => setOpen((current) => !current)} className="flex items-center gap-1 rounded-md border border-violet-400/30 px-2 py-1 text-[10px] text-violet-200 hover:border-violet-300/60 hover:text-violet-100">
        <Copy className="h-3 w-3" />导演模板
      </button>
      {open && (
        <div className="absolute left-0 top-8 z-30 w-[390px] rounded-xl border border-violet-400/30 bg-studio-panel/95 p-3 shadow-2xl backdrop-blur">
          <div className="flex items-center gap-2">
            <div className="flex-1">
              <p className="text-xs font-semibold text-studio-text">可复用导演模板</p>
              <p className="mt-1 text-[9px] text-studio-muted">保存的是快照；实例化后节点和引用拥有独立 ID。</p>
            </div>
            <button type="button" onClick={() => setOpen(false)} className="p-1 text-studio-muted hover:text-studio-text"><X className="h-3.5 w-3.5" /></button>
          </div>
          <div className="mt-3 space-y-2">
            <div className="grid grid-cols-2 gap-2">
              <input value={name} onChange={(event) => setName(event.target.value)} placeholder="模板名称" className="rounded-md border border-studio-border bg-studio-bg px-2 py-1.5 text-[10px] text-studio-text outline-none focus:border-violet-300" />
              <input value={description} onChange={(event) => setDescription(event.target.value)} placeholder="说明（可选）" className="rounded-md border border-studio-border bg-studio-bg px-2 py-1.5 text-[10px] text-studio-text outline-none focus:border-violet-300" />
            </div>
            <div className="flex gap-1.5">
              <button type="button" onClick={saveTemplate} disabled={busy || loading || !hasNodes} className="flex items-center gap-1 rounded-md bg-violet-500/20 px-2 py-1.5 text-[10px] text-violet-100 hover:bg-violet-500/30 disabled:opacity-40"><Save className="h-3 w-3" />保存当前项目</button>
              <button type="button" onClick={updateTemplate} disabled={busy || loading || !selectedTemplateId || !hasNodes} className="flex items-center gap-1 rounded-md border border-studio-border px-2 py-1.5 text-[10px] text-studio-muted hover:border-violet-300/50 hover:text-violet-100 disabled:opacity-40"><RefreshCw className="h-3 w-3" />更新为新版本</button>
            </div>
            <div className="flex items-center gap-1.5">
              <select value={selectedTemplateId} onChange={(event) => setSelectedTemplateId(event.target.value)} className="min-w-0 flex-1 rounded-md border border-studio-border bg-studio-bg px-2 py-1.5 text-[10px] text-studio-text outline-none">
                <option value="">选择模板</option>
                {templates.map((template) => <option key={template.id} value={template.id}>{template.name} · v{template.current_version}</option>)}
              </select>
              <button type="button" onClick={() => void load()} disabled={loading || busy} className="p-1.5 text-studio-muted hover:text-violet-100 disabled:opacity-40"><RefreshCw className={`h-3 w-3 ${loading ? "animate-spin" : ""}`} /></button>
            </div>
            <select value={targetProjectId} onChange={(event) => setTargetProjectId(event.target.value)} className="w-full rounded-md border border-studio-border bg-studio-bg px-2 py-1.5 text-[10px] text-studio-text outline-none">
              <option value="">选择目标项目</option>
              {projects.map((project) => <option key={project.id} value={project.id}>{project.name} ({project.id})</option>)}
            </select>
            <div className="grid grid-cols-2 gap-2">
              <textarea value={assetMapping} onChange={(event) => setAssetMapping(event.target.value)} rows={3} className="rounded-md border border-studio-border bg-studio-bg px-2 py-1.5 font-mono text-[9px] text-studio-text outline-none" placeholder='资产映射 {"源ID":"目标ID"}' />
              <textarea value={shotMapping} onChange={(event) => setShotMapping(event.target.value)} rows={3} className="rounded-md border border-studio-border bg-studio-bg px-2 py-1.5 font-mono text-[9px] text-studio-text outline-none" placeholder='镜头映射 {"源ID":"目标ID"}' />
            </div>
            <button type="button" onClick={instantiate} disabled={busy || loading || !selectedTemplateId || !targetProjectId} className="flex items-center gap-1 rounded-md border border-emerald-400/30 px-2 py-1.5 text-[10px] text-emerald-100 hover:border-emerald-300/60 disabled:opacity-40"><Play className="h-3 w-3" />实例化到目标项目</button>
            {busy && <p className="flex items-center gap-1 text-[9px] text-studio-muted"><Loader2 className="h-3 w-3 animate-spin" />处理中…</p>}
            {message && <p className="text-[9px] text-green-400">{message}</p>}
            {error && <p className="text-[9px] text-studio-danger">{error}</p>}
            <p className="text-[9px] leading-4 text-studio-muted">不填写映射时，资产/镜头会保留为模板占位符，不会继续引用源项目文件。</p>
          </div>
        </div>
      )}
    </div>
  );
}
