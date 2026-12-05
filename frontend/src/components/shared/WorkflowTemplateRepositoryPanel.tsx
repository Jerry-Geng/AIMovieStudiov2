"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  Archive,
  CheckCircle2,
  Download,
  Link2,
  Loader2,
  Plus,
  RefreshCw,
  Trash2,
  Upload,
} from "lucide-react";
import {
  bindWorkflowTemplate,
  createWorkflowTemplateVersion,
  deleteWorkflowTemplate,
  exportWorkflowTemplate,
  importWorkflowTemplate,
  listProjects,
  listWorkflowTemplates,
  type ProjectResponse,
  type WorkflowTemplateKind,
  type WorkflowTemplateSummary,
  type WorkflowTemplateValidation,
} from "@/lib/api";

const KINDS: { value: WorkflowTemplateKind; label: string }[] = [
  { value: "workflow", label: "ComfyUI workflow" },
  { value: "prompt", label: "Prompt template" },
  { value: "node_config", label: "Node configuration" },
  { value: "generator_group", label: "Generator group" },
];

function validationLabel(validation: WorkflowTemplateValidation | undefined): string {
  if (!validation) return "No validation";
  if (validation.status === "valid") return "Ready";
  if (validation.status === "incomplete") return "Needs resources";
  if (validation.status === "unchecked") return "Not checked";
  return "Invalid";
}

function parsePayload(kind: WorkflowTemplateKind, text: string): unknown {
  if (kind === "prompt") {
    try {
      return JSON.parse(text);
    } catch {
      return text;
    }
  }
  return JSON.parse(text);
}

function ResourceValidation({ validation }: { validation: WorkflowTemplateValidation | null }) {
  if (!validation) return null;
  const missingCount = validation.missing_nodes.length + validation.missing_models.length + validation.missing_generators.length;
  return (
    <div className={`rounded-lg border p-2.5 text-[10px] ${missingCount > 0 ? "border-yellow-500/30 bg-yellow-500/5" : "border-green-500/20 bg-green-500/5"}`}>
      <div className="flex items-center gap-1.5 font-medium">
        {missingCount > 0 ? <AlertTriangle className="w-3 h-3 text-yellow-400" /> : <CheckCircle2 className="w-3 h-3 text-green-400" />}
        {validationLabel(validation)}
        {missingCount > 0 && <span className="text-studio-muted">({missingCount} missing)</span>}
      </div>
      {validation.missing_nodes.length > 0 && (
        <p className="mt-1 text-yellow-300/90">Nodes: {validation.missing_nodes.join(", ")}</p>
      )}
      {validation.missing_models.length > 0 && (
        <p className="mt-1 text-yellow-300/90">Models: {validation.missing_models.map((item) => item.filename).join(", ")}</p>
      )}
      {validation.missing_generators.length > 0 && (
        <p className="mt-1 text-yellow-300/90">Generators: {validation.missing_generators.join(", ")}</p>
      )}
      {validation.warnings.length > 0 && <p className="mt-1 text-studio-muted">{validation.warnings[0]}</p>}
    </div>
  );
}

export function WorkflowTemplateRepositoryPanel() {
  const [templates, setTemplates] = useState<WorkflowTemplateSummary[]>([]);
  const [projects, setProjects] = useState<ProjectResponse[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [templateId, setTemplateId] = useState("");
  const [kind, setKind] = useState<WorkflowTemplateKind>("workflow");
  const [payloadText, setPayloadText] = useState("");
  const [projectId, setProjectId] = useState("");
  const [selectedTemplateId, setSelectedTemplateId] = useState("");
  const [alias, setAlias] = useState("");
  const [lastValidation, setLastValidation] = useState<WorkflowTemplateValidation | null>(null);
  const fileRef = useRef<HTMLInputElement | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [templateResponse, projectResponse] = await Promise.all([listWorkflowTemplates(), listProjects()]);
      setTemplates(templateResponse.templates);
      setProjects(projectResponse);
      if (!projectId && projectResponse.length > 0) setProjectId(projectResponse[0].id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load workflow templates");
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => { void load(); }, [load]);

  const handleFile = (file: File) => {
    const reader = new FileReader();
    reader.onload = (event) => {
      const text = String(event.target?.result || "");
      try {
        const parsed = JSON.parse(text);
        const packaged = parsed?.template;
        if (parsed?.format === "ai-movie-studio-template" && packaged) {
          setName(packaged.name || file.name.replace(/\.json$/i, ""));
          setTemplateId(packaged.id || "");
          setKind(packaged.kind || "workflow");
          setPayloadText(typeof packaged.payload === "string" ? packaged.payload : JSON.stringify(packaged.payload, null, 2));
        } else {
          setPayloadText(JSON.stringify(parsed, null, 2));
          if (!name) setName(file.name.replace(/\.json$/i, ""));
        }
      } catch {
        setPayloadText(text);
        if (!name) setName(file.name.replace(/\.json$/i, ""));
      }
    };
    reader.readAsText(file);
  };

  const handleImport = async () => {
    if (!name.trim() || !payloadText.trim()) return;
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const payload = parsePayload(kind, payloadText);
      const result = await importWorkflowTemplate({
        name: name.trim(),
        kind,
        payload,
        ...(templateId.trim() ? { template_id: templateId.trim() } : {}),
        ...(projectId ? { project_id: projectId } : {}),
      });
      setLastValidation(result.validation);
      setSelectedTemplateId(result.template.id);
      setMessage(result.created ? `Imported ${result.template.name}` : `Added version ${result.template.current_version} to ${result.template.name}`);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to import workflow template");
    } finally {
      setBusy(false);
    }
  };

  const handleNewVersion = async () => {
    if (!selectedTemplateId || !payloadText.trim()) return;
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const template = templates.find((item) => item.id === selectedTemplateId);
      if (!template) throw new Error("Select a template first");
      const payload = parsePayload(template.kind, payloadText);
      const result = await createWorkflowTemplateVersion(selectedTemplateId, payload);
      setLastValidation(result.validation);
      setMessage(`Created version ${result.version}`);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create template version");
    } finally {
      setBusy(false);
    }
  };

  const handleExport = async (id: string) => {
    setBusy(true);
    setError(null);
    try {
      const exported = await exportWorkflowTemplate(id);
      const blob = new Blob([JSON.stringify(exported, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = `${id}.template.json`;
      anchor.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to export template");
    } finally {
      setBusy(false);
    }
  };

  const handleBind = async () => {
    if (!selectedTemplateId || !projectId) return;
    setBusy(true);
    setError(null);
    try {
      await bindWorkflowTemplate(selectedTemplateId, projectId, alias);
      setMessage("Template binding saved");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to bind template");
    } finally {
      setBusy(false);
    }
  };

  const handleDelete = async (id: string) => {
    if (!window.confirm(`Delete template '${id}'?`)) return;
    setBusy(true);
    setError(null);
    try {
      await deleteWorkflowTemplate(id);
      if (selectedTemplateId === id) setSelectedTemplateId("");
      setMessage("Template deleted");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to delete template");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-3">
      <div className="flex items-start gap-2">
        <p className="flex-1 text-[11px] text-studio-muted leading-relaxed">
          Versioned repository for ComfyUI workflows, prompt templates, node configs, and generator groups. Imports keep incomplete templates visible and list missing nodes/models explicitly.
        </p>
        <button type="button" onClick={() => void load()} disabled={loading || busy} className="p-1.5 rounded-lg border border-studio-border text-studio-muted hover:text-studio-text disabled:opacity-40" title="Refresh templates">
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
        </button>
      </div>

      {message && <p className="text-[10px] text-green-500">{message}</p>}
      {error && <p className="text-[10px] text-studio-danger">{error}</p>}

      <div className="space-y-2">
        {loading ? (
          <div className="flex items-center gap-2 text-xs text-studio-muted"><Loader2 className="w-3.5 h-3.5 animate-spin" />Loading templates...</div>
        ) : templates.length === 0 ? (
          <p className="text-[10px] text-studio-muted">No versioned templates yet.</p>
        ) : templates.map((template) => (
          <div key={template.id} className={`p-2.5 rounded-lg border ${selectedTemplateId === template.id ? "border-studio-accent/60 bg-studio-accent/5" : "border-studio-border bg-studio-bg"}`}>
            <div className="flex items-start gap-2">
              <Archive className="w-3.5 h-3.5 text-studio-accent/70 mt-0.5 shrink-0" />
              <button type="button" onClick={() => { setSelectedTemplateId(template.id); setKind(template.kind); setName(template.name); }} className="min-w-0 flex-1 text-left">
                <div className="text-xs font-medium truncate">{template.name}</div>
                <div className="text-[9px] text-studio-muted font-mono truncate">{template.id} · {template.kind} · v{template.current_version} ({template.version_count} versions)</div>
              </button>
              <span className={`text-[9px] shrink-0 ${template.validation.status === "valid" ? "text-green-400" : template.validation.status === "incomplete" ? "text-yellow-400" : "text-studio-muted"}`}>
                {validationLabel(template.validation)}
              </span>
              <button type="button" onClick={() => void handleExport(template.id)} disabled={busy} className="p-1 text-studio-muted hover:text-studio-accent disabled:opacity-40" title="Export template"><Download className="w-3 h-3" /></button>
              <button type="button" onClick={() => void handleDelete(template.id)} disabled={busy} className="p-1 text-studio-muted hover:text-studio-danger disabled:opacity-40" title="Delete template"><Trash2 className="w-3 h-3" /></button>
            </div>
            {template.validation.missing_nodes.length > 0 && <p className="mt-1 pl-5 text-[9px] text-yellow-300/90 truncate">Missing nodes: {template.validation.missing_nodes.join(", ")}</p>}
            {template.validation.missing_models.length > 0 && <p className="mt-1 pl-5 text-[9px] text-yellow-300/90 truncate">Missing models: {template.validation.missing_models.map((item) => item.filename).join(", ")}</p>}
            {template.project_bindings.length > 0 && <p className="mt-1 pl-5 text-[9px] text-studio-muted truncate">Projects: {template.project_bindings.map((item) => item.alias || item.project_id).join(", ")}</p>}
          </div>
        ))}
      </div>

      <div className="p-3 bg-studio-bg rounded-lg border border-studio-border space-y-2.5">
        <div className="flex items-center gap-1.5 text-[10px] font-semibold text-studio-muted uppercase tracking-wider"><Plus className="w-3 h-3" />Import or create version</div>
        <div className="grid grid-cols-2 gap-2">
          <input value={name} onChange={(event) => setName(event.target.value)} placeholder="Template name" className="bg-studio-panel border border-studio-border rounded-lg px-2.5 py-1.5 text-xs focus:border-studio-accent focus:outline-none" />
          <input value={templateId} onChange={(event) => setTemplateId(event.target.value.replace(/[^a-zA-Z0-9_-]/g, "_").toLowerCase())} placeholder="Template ID (optional)" className="bg-studio-panel border border-studio-border rounded-lg px-2.5 py-1.5 text-xs font-mono focus:border-studio-accent focus:outline-none" />
        </div>
        <select value={kind} onChange={(event) => setKind(event.target.value as WorkflowTemplateKind)} className="w-full bg-studio-panel border border-studio-border rounded-lg px-2.5 py-1.5 text-xs focus:border-studio-accent focus:outline-none">
          {KINDS.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}
        </select>
        <div className="flex items-center justify-between">
          <label className="text-[10px] font-semibold text-studio-muted uppercase tracking-wider">Payload</label>
          <button type="button" onClick={() => fileRef.current?.click()} className="flex items-center gap-1 text-[10px] text-studio-accent hover:underline"><Upload className="w-3 h-3" />Load JSON / template file</button>
          <input ref={fileRef} type="file" accept=".json,.txt" className="hidden" onChange={(event) => { const file = event.target.files?.[0]; if (file) handleFile(file); event.target.value = ""; }} />
        </div>
        <textarea value={payloadText} onChange={(event) => setPayloadText(event.target.value)} placeholder={kind === "prompt" ? "Prompt text or JSON string..." : "Paste JSON payload..."} className="w-full h-28 bg-studio-panel border border-studio-border rounded-lg px-2.5 py-1.5 text-[10px] font-mono focus:border-studio-accent focus:outline-none resize-y" />
        <div className="grid grid-cols-[1fr_auto] gap-2">
          <select value={projectId} onChange={(event) => setProjectId(event.target.value)} className="bg-studio-panel border border-studio-border rounded-lg px-2.5 py-1.5 text-xs focus:border-studio-accent focus:outline-none">
            <option value="">No project binding</option>
            {projects.map((project) => <option key={project.id} value={project.id}>{project.name}</option>)}
          </select>
          <button type="button" onClick={() => void handleImport()} disabled={busy || !name.trim() || !payloadText.trim()} className="flex items-center gap-1.5 px-3 py-1.5 bg-studio-accent hover:bg-studio-accentHover disabled:opacity-40 text-white text-xs rounded-lg font-medium"><Upload className="w-3 h-3" />Import</button>
        </div>
        {selectedTemplateId && (
          <div className="grid grid-cols-[1fr_auto] gap-2">
            <input value={alias} onChange={(event) => setAlias(event.target.value)} placeholder="Project binding alias (optional)" className="bg-studio-panel border border-studio-border rounded-lg px-2.5 py-1.5 text-xs focus:border-studio-accent focus:outline-none" />
            <div className="flex gap-1.5">
              <button type="button" onClick={() => void handleNewVersion()} disabled={busy || !payloadText.trim()} className="flex items-center gap-1 px-2.5 py-1.5 bg-studio-panel border border-studio-border hover:border-studio-accent/50 text-xs rounded-lg disabled:opacity-40"><Plus className="w-3 h-3" />Version</button>
              <button type="button" onClick={() => void handleBind()} disabled={busy || !projectId} className="flex items-center gap-1 px-2.5 py-1.5 bg-studio-panel border border-studio-border hover:border-studio-accent/50 text-xs rounded-lg disabled:opacity-40"><Link2 className="w-3 h-3" />Bind</button>
            </div>
          </div>
        )}
        <ResourceValidation validation={lastValidation} />
      </div>
    </div>
  );
}
