"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { CheckCircle2, Info, TriangleAlert, X } from "lucide-react";

export type WorkspaceToastKind = "success" | "info" | "error";
export type WorkspaceNotify = (message: string, kind?: WorkspaceToastKind) => void;

type Toast = {
  id: number;
  message: string;
  kind: WorkspaceToastKind;
};

type WorkspaceFeedbackValue = {
  notify: WorkspaceNotify;
};

const WorkspaceFeedbackContext = createContext<WorkspaceFeedbackValue>({
  notify: () => undefined,
});

const TOAST_DURATION_MS = 3_500;

function ToastIcon({ kind }: { kind: WorkspaceToastKind }) {
  if (kind === "success") return <CheckCircle2 className="h-4 w-4 text-green-400" />;
  if (kind === "error") return <TriangleAlert className="h-4 w-4 text-red-400" />;
  return <Info className="h-4 w-4 text-cyan-300" />;
}

export function WorkspaceFeedbackProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([]);

  const dismiss = useCallback((id: number) => {
    setToasts((current) => current.filter((toast) => toast.id !== id));
  }, []);

  const notify = useCallback<WorkspaceNotify>((message, kind = "info") => {
    const id = Date.now() + Math.floor(Math.random() * 1_000);
    setToasts((current) => [...current.slice(-3), { id, message, kind }]);
    window.setTimeout(() => dismiss(id), TOAST_DURATION_MS);
  }, [dismiss]);

  const value = useMemo(() => ({ notify }), [notify]);

  return (
    <WorkspaceFeedbackContext.Provider value={value}>
      {children}
      <div className="pointer-events-none fixed inset-x-0 bottom-4 z-[100] flex flex-col items-center gap-2 px-4" aria-live="polite" aria-atomic="true">
        {toasts.map((toast) => (
          <div key={toast.id} role={toast.kind === "error" ? "alert" : "status"} className="pointer-events-auto flex max-w-xl items-center gap-2 rounded-lg border border-studio-border bg-studio-panel/95 px-3 py-2 text-xs text-studio-text shadow-xl backdrop-blur">
            <ToastIcon kind={toast.kind} />
            <span className="min-w-0 flex-1 break-words">{toast.message}</span>
            <button type="button" onClick={() => dismiss(toast.id)} className="rounded p-0.5 text-studio-muted hover:bg-studio-panelHover hover:text-studio-text" aria-label="关闭提示">
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        ))}
      </div>
    </WorkspaceFeedbackContext.Provider>
  );
}

export function useWorkspaceFeedback(): WorkspaceFeedbackValue {
  return useContext(WorkspaceFeedbackContext);
}
