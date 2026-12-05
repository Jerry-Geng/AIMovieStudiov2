"use client";

import { useEffect, useState } from "react";
import {
  BookOpen, Clock3, Edit3, History, Loader2, Save, X,
} from "lucide-react";
import {
  createWorldCard,
  fetchWorldCardHistory,
  fetchWorldCards,
  updateWorldCard,
  type AssetResponse,
  type WorldCard,
  type WorldCardKind,
  type WorldCardScope,
  type WorldCardState,
} from "@/lib/api";

type FormState = {
  kind: WorldCardKind;
  name: string;
  scope: WorldCardScope;
  summary: string;
  traits: string;
  wardrobeStates: string;
  relationships: string;
  timelineStates: string;
  styleBible: string;
  notes: string;
};

const CARD_KINDS: { value: WorldCardKind; label: string }[] = [
  { value: "character", label: "Character" },
  { value: "location", label: "Location" },
  { value: "prop", label: "Prop" },
  { value: "style", label: "Style" },
  { value: "vehicle", label: "Vehicle" },
  { value: "effect", label: "Effect" },
];

function cardKind(value: string): WorldCardKind {
  return CARD_KINDS.some((item) => item.value === value) ? value as WorldCardKind : "prop";
}

function statesToText(states: WorldCardState[] = []): string {
  return states.map((state) => `${state.name}${state.description ? ` | ${state.description}` : ""}`).join("\n");
}

function parseStates(value: string): WorldCardState[] {
  return value.split("\n").map((line) => line.trim()).filter(Boolean).map((line) => {
    const [name, ...description] = line.split("|");
    return { name: name.trim(), description: description.join("|").trim() };
  }).filter((state) => state.name);
}

function parseRelationships(value: string): { target_name: string; relation: string }[] {
  return value.split("\n").map((line) => line.trim()).filter(Boolean).map((line) => {
    const [target_name, ...relation] = line.split("|");
    return { target_name: target_name.trim(), relation: relation.join("|").trim() };
  }).filter((item) => item.target_name && item.relation);
}

function parseStyleBible(value: string): Record<string, string> {
  return Object.fromEntries(value.split("\n").map((line) => line.trim()).filter(Boolean).flatMap((line) => {
    const [key, ...rest] = line.split(":");
    const normalizedKey = key.trim();
    const normalizedValue = rest.join(":").trim();
    return normalizedKey && normalizedValue ? [[normalizedKey, normalizedValue]] : [];
  }));
}

function styleBibleToText(value: Record<string, string> = {}): string {
  return Object.entries(value).map(([key, item]) => `${key}: ${item}`).join("\n");
}

function emptyForm(asset: AssetResponse): FormState {
  return {
    kind: cardKind(asset.type), name: asset.name, scope: "project", summary: "", traits: "",
    wardrobeStates: "", relationships: "", timelineStates: "", styleBible: "", notes: "",
  };
}

function formFromCard(card: WorldCard): FormState {
  return {
    kind: card.kind, name: card.name, scope: card.scope, summary: card.summary || "",
    traits: (card.traits || []).join(", "), wardrobeStates: statesToText(card.wardrobe_states),
    relationships: (card.relationships || []).map((item) => `${item.target_name} | ${item.relation}`).join("\n"),
    timelineStates: statesToText(card.timeline_states), styleBible: styleBibleToText(card.style_bible), notes: card.notes || "",
  };
}

export function WorldCardPanel({ projectId, asset }: { projectId: string; asset: AssetResponse }) {
  const [card, setCard] = useState<WorldCard | null>(null);
  const [form, setForm] = useState<FormState>(() => emptyForm(asset));
  const [expanded, setExpanded] = useState(false);
  const [editing, setEditing] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [history, setHistory] = useState<WorldCard["revision"] extends number ? { revision: number; updated_at: string; snapshot: Record<string, any> }[] : never[]>([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    setLoading(true);
    fetchWorldCards(projectId).then((response) => {
      if (!active) return;
      const linked = response.cards.find((item) => item.linked_asset_id === asset.id) || null;
      setCard(linked);
      setForm(linked ? formFromCard(linked) : emptyForm(asset));
      setLoading(false);
    }).catch((reason) => {
      if (!active) return;
      setError(reason instanceof Error ? reason.message : "Failed to load world card");
      setLoading(false);
    });
    return () => { active = false; };
  }, [asset, asset.id, projectId]);

  const updateField = <K extends keyof FormState>(key: K, value: FormState[K]) => {
    setForm((current) => ({ ...current, [key]: value }));
    setError("");
  };

  const handleSave = async () => {
    if (!form.name.trim() || saving) return;
    setSaving(true);
    setError("");
    try {
      const payload = {
        kind: form.kind,
        name: form.name.trim(),
        scope: form.scope,
        linked_asset_id: asset.id,
        summary: form.summary,
        traits: form.traits.split(",").map((item) => item.trim()).filter(Boolean),
        wardrobe_states: parseStates(form.wardrobeStates),
        relationships: parseRelationships(form.relationships),
        timeline_states: parseStates(form.timelineStates),
        style_bible: parseStyleBible(form.styleBible),
        notes: form.notes,
      };
      const saved = card
        ? await updateWorldCard(projectId, card.id, { ...payload, expected_revision: card.revision })
        : await createWorldCard(projectId, payload);
      setCard(saved);
      setForm(formFromCard(saved));
      setEditing(false);
      setExpanded(true);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Failed to save world card");
    } finally {
      setSaving(false);
    }
  };

  const handleHistory = async () => {
    if (!card) return;
    setHistoryOpen((current) => !current);
    if (historyOpen) return;
    try {
      const response = await fetchWorldCardHistory(projectId, card.id);
      setHistory(response.versions);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Failed to load world card history");
    }
  };

  return (
    <div className="rounded-xl border border-studio-border bg-studio-bg/60">
      <button type="button" onClick={() => setExpanded((current) => !current)} className="flex w-full items-center gap-2 px-3 py-2 text-left">
        <BookOpen className="h-3.5 w-3.5 text-studio-accent" />
        <span className="flex-1 text-[10px] font-semibold uppercase tracking-wider text-studio-muted">Role &amp; World Card</span>
        {loading ? <Loader2 className="h-3 w-3 animate-spin text-studio-muted" /> : card ? <span className="text-[9px] text-emerald-300">v{card.revision} · {card.scope}</span> : <span className="text-[9px] text-studio-muted">not created</span>}
      </button>
      {expanded && <div className="space-y-2 border-t border-studio-border px-3 py-3">
        {!editing && card && <>
          <p className="text-xs font-medium text-studio-text">{card.name}</p>
          <p className="whitespace-pre-wrap text-[10px] leading-4 text-studio-muted">{card.summary || "No summary yet."}</p>
          {!!card.traits.length && <p className="text-[10px] text-studio-muted">Traits: {card.traits.join(", ")}</p>}
          <div className="flex gap-1.5">
            <button type="button" onClick={() => setEditing(true)} className="flex items-center gap-1 rounded border border-studio-border px-2 py-1 text-[10px] text-studio-muted hover:text-studio-text"><Edit3 className="h-3 w-3" />Edit card</button>
            <button type="button" onClick={() => void handleHistory()} className="flex items-center gap-1 rounded border border-studio-border px-2 py-1 text-[10px] text-studio-muted hover:text-studio-text"><History className="h-3 w-3" />History ({card.history_count})</button>
          </div>
        </>}
        {!editing && !card && !loading && <div className="flex items-center justify-between gap-2"><p className="text-[10px] text-studio-muted">Create a structured card to keep identity and continuity notes reusable across shots and projects.</p><button type="button" onClick={() => setEditing(true)} className="shrink-0 rounded bg-studio-accent/20 px-2 py-1 text-[10px] text-studio-accent hover:bg-studio-accent/30">Create card</button></div>}
        {editing && <div className="space-y-2">
          <div className="grid grid-cols-2 gap-2">
            <label className="text-[10px] text-studio-muted">Type<select value={form.kind} onChange={(event) => updateField("kind", event.target.value as WorldCardKind)} className="mt-1 w-full rounded border border-studio-border bg-studio-panel px-2 py-1.5 text-xs text-studio-text">{CARD_KINDS.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}</select></label>
            <label className="text-[10px] text-studio-muted">Scope<select value={form.scope} onChange={(event) => updateField("scope", event.target.value as WorldCardScope)} className="mt-1 w-full rounded border border-studio-border bg-studio-panel px-2 py-1.5 text-xs text-studio-text"><option value="project">This project</option><option value="shared">Shared across projects</option></select></label>
          </div>
          <label className="block text-[10px] text-studio-muted">Card name<input value={form.name} onChange={(event) => updateField("name", event.target.value)} className="mt-1 w-full rounded border border-studio-border bg-studio-panel px-2 py-1.5 text-xs text-studio-text" /></label>
          <label className="block text-[10px] text-studio-muted">Identity / world summary<textarea value={form.summary} onChange={(event) => updateField("summary", event.target.value)} rows={3} className="mt-1 w-full resize-y rounded border border-studio-border bg-studio-panel px-2 py-1.5 text-xs text-studio-text" placeholder="Stable appearance, role, environment, or visual identity..." /></label>
          <label className="block text-[10px] text-studio-muted">Traits, comma separated<input value={form.traits} onChange={(event) => updateField("traits", event.target.value)} className="mt-1 w-full rounded border border-studio-border bg-studio-panel px-2 py-1.5 text-xs text-studio-text" placeholder="hair, costume, palette, mannerism" /></label>
          <label className="block text-[10px] text-studio-muted">Wardrobe states, one per line: <code>state | description</code><textarea value={form.wardrobeStates} onChange={(event) => updateField("wardrobeStates", event.target.value)} rows={2} className="mt-1 w-full resize-y rounded border border-studio-border bg-studio-panel px-2 py-1.5 text-[10px] text-studio-text" /></label>
          <label className="block text-[10px] text-studio-muted">Relationships, one per line: <code>target | relation</code><textarea value={form.relationships} onChange={(event) => updateField("relationships", event.target.value)} rows={2} className="mt-1 w-full resize-y rounded border border-studio-border bg-studio-panel px-2 py-1.5 text-[10px] text-studio-text" /></label>
          <label className="block text-[10px] text-studio-muted">Timeline states, one per line: <code>state | description</code><textarea value={form.timelineStates} onChange={(event) => updateField("timelineStates", event.target.value)} rows={2} className="mt-1 w-full resize-y rounded border border-studio-border bg-studio-panel px-2 py-1.5 text-[10px] text-studio-text" /></label>
          <label className="block text-[10px] text-studio-muted">Style bible, one per line: <code>key: value</code><textarea value={form.styleBible} onChange={(event) => updateField("styleBible", event.target.value)} rows={2} className="mt-1 w-full resize-y rounded border border-studio-border bg-studio-panel px-2 py-1.5 text-[10px] text-studio-text" placeholder="palette: muted teal and warm amber" /></label>
          <label className="block text-[10px] text-studio-muted">Notes<textarea value={form.notes} onChange={(event) => updateField("notes", event.target.value)} rows={2} className="mt-1 w-full resize-y rounded border border-studio-border bg-studio-panel px-2 py-1.5 text-xs text-studio-text" /></label>
          <div className="flex gap-1.5"><button type="button" disabled={saving || !form.name.trim()} onClick={() => void handleSave()} className="flex items-center gap-1 rounded bg-studio-accent/20 px-2 py-1 text-[10px] text-studio-accent hover:bg-studio-accent/30 disabled:opacity-40">{saving ? <Loader2 className="h-3 w-3 animate-spin" /> : <Save className="h-3 w-3" />}Save card</button><button type="button" disabled={saving} onClick={() => { setEditing(false); setForm(card ? formFromCard(card) : emptyForm(asset)); }} className="flex items-center gap-1 rounded border border-studio-border px-2 py-1 text-[10px] text-studio-muted hover:text-studio-text"><X className="h-3 w-3" />Cancel</button></div>
        </div>}
        {historyOpen && card && <div className="space-y-1 rounded border border-studio-border bg-studio-panel/60 p-2"><p className="flex items-center gap-1 text-[10px] font-semibold text-studio-muted"><Clock3 className="h-3 w-3" />Version history</p>{history.slice().reverse().map((version) => <div key={version.revision} className="flex items-center justify-between text-[10px] text-studio-muted"><span>Revision {version.revision}</span><span>{new Date(version.updated_at).toLocaleString()}</span></div>)}</div>}
        {error && <p className="text-[10px] text-red-300">{error}</p>}
      </div>}
    </div>
  );
}
