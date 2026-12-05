const STORAGE_KEY = "aims2.recent-projects.v1";
const MAX_RECENT_PROJECTS = 12;
const RECENT_PROJECTS_CHANGED = "aims2:recent-projects-changed";

export interface RecentProjectRecord {
  project_id: string;
  name: string;
  opened_at: string;
}

function isRecord(value: unknown): value is RecentProjectRecord {
  if (!value || typeof value !== "object") return false;
  const item = value as Record<string, unknown>;
  return typeof item.project_id === "string"
    && typeof item.name === "string"
    && typeof item.opened_at === "string";
}

export function readRecentProjects(): RecentProjectRecord[] {
  if (typeof window === "undefined") return [];
  try {
    const parsed: unknown = JSON.parse(window.localStorage.getItem(STORAGE_KEY) || "[]");
    if (!Array.isArray(parsed)) return [];
    return parsed.filter(isRecord).slice(0, MAX_RECENT_PROJECTS);
  } catch {
    return [];
  }
}

export function touchRecentProject(projectId: string, name: string): void {
  if (typeof window === "undefined" || !projectId) return;
  const current = readRecentProjects().filter((item) => item.project_id !== projectId);
  const next: RecentProjectRecord[] = [
    { project_id: projectId, name: name || projectId, opened_at: new Date().toISOString() },
    ...current,
  ].slice(0, MAX_RECENT_PROJECTS);
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
    window.dispatchEvent(new Event(RECENT_PROJECTS_CHANGED));
  } catch {
    // Private browsing or a full storage quota must not block the workspace.
  }
}

export function subscribeRecentProjects(listener: () => void): () => void {
  if (typeof window === "undefined") return () => undefined;
  const handleChange = () => listener();
  window.addEventListener(RECENT_PROJECTS_CHANGED, handleChange);
  window.addEventListener("storage", handleChange);
  return () => {
    window.removeEventListener(RECENT_PROJECTS_CHANGED, handleChange);
    window.removeEventListener("storage", handleChange);
  };
}
