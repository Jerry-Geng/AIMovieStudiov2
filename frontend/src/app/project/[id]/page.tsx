"use client";

import { useCallback, useEffect, useState, useRef } from "react";
import { useParams, useSearchParams } from "next/navigation";
import { useStudioStore } from "@/lib/store";
import { getDrivers, fetchAssets, fetchShots, fetchScenes, type AssetUsageTarget, type DiscoveryResult, type ProjectTask } from "@/lib/api";
import { AssetLibrary } from "@/components/library/MediaLibrary";
import { ShotComposer } from "@/components/shots/ShotComposer";
import { ScenePanel } from "@/components/shots/ScenePanel";
import { InspectorPanel } from "@/components/studio/InspectorPanel";
import { TimelineEditor } from "@/components/timeline/TimelineEditor";
import { PrevisStage } from "@/components/previs/PrevisStage";
import { UserMenu } from "@/components/UserMenu";
import { LocaleSwitcher } from "@/components/LocaleProvider";
import { Clapperboard, Film, FolderSearch, Image, Loader2, ListTodo, MessagesSquare, Network, PanelLeftClose, PanelLeftOpen, Sparkles, Video, ChevronDown, ChevronUp, Settings, Upload, Move3d, History, CloudCog, BarChart3, PackageOpen, Archive, MoreHorizontal, BookOpen, X } from "lucide-react";
import Link from "next/link";
import { useAuth } from "@/lib/useAuth";
import { useRouter } from "next/navigation";
import { SettingsPanel } from "@/components/shared/SettingsPanel";
import { ScreenplayImportModal } from "@/components/studio/ScreenplayImportModal";
import { ProductionCanvas } from "@/components/canvas/ProductionCanvas";
import { AIDirectorPanel } from "@/components/director/AIDirectorPanel";
import { SourceTextPanel } from "@/components/source/SourceTextPanel";
import { CreationWorkspacePanel } from "@/components/creation/CreationWorkspacePanel";
import { ProjectHistoryPanel } from "@/components/shared/ProjectHistoryPanel";
import { SyncPanel } from "@/components/shared/SyncPanel";
import { UsagePanel } from "@/components/shared/UsagePanel";
import { WorkflowSharePanel } from "@/components/shared/WorkflowSharePanel";
import { ProjectSyncControl } from "@/components/shared/ProjectSyncControl";
import { ProjectBackupPanel } from "@/components/shared/ProjectBackupPanel";
import { TaskCenterPanel } from "@/components/shared/TaskCenterPanel";
import { DiscoveryPanel } from "@/components/shared/DiscoveryPanel";
import { useWorkspaceFeedback } from "@/components/shared/WorkspaceFeedback";
import { normalizeWorkspaceStage, WorkspaceStageNav, type WorkspaceStage } from "@/components/workspace/WorkspaceStageNav";
import { touchRecentProject } from "@/lib/recentProjects";
import { WorkflowGuide } from "@/components/onboarding/WorkflowGuide";

export default function ProjectWorkspacePage() {
  const params = useParams();
  const projectId = (params.id as string) || "default";
  const router = useRouter();
  const searchParams = useSearchParams();
  const activeStage = normalizeWorkspaceStage(searchParams.get("stage"));
  const { user, loading: authLoading } = useAuth();
  const { notify } = useWorkspaceFeedback();
  const {
    setDrivers, setAssets, setShots, setScenes,
    setTimelineProjectId,
    timelineDockOpen, setTimelineDockOpen,
    activeInspector, setSidebarMode, sidebarMode,
    shots, assets, scenes, selectedSceneId, selectedShotId, setSelectedShotId, setActiveInspector,
    setSelectedAssetId, setSelectedSceneId,
  } = useStudioStore();

  const [loaded, setLoaded] = useState(false);
  const [connected, setConnected] = useState(true);
  const [reloadAttempt, setReloadAttempt] = useState(0);
  const [retrying, setRetrying] = useState(false);
  const [showSettings, setShowSettings] = useState(false);
  const [showScreenplayImport, setShowScreenplayImport] = useState(false);
  const [showSourceText, setShowSourceText] = useState(false);
  const [showDirector, setShowDirector] = useState(false);
  const [showCreation, setShowCreation] = useState(false);
  const [showTasks, setShowTasks] = useState(false);
  const [showDiscovery, setShowDiscovery] = useState(false);
  const [showHistory, setShowHistory] = useState(false);
  const [showSync, setShowSync] = useState(false);
  const [showUsage, setShowUsage] = useState(false);
  const [showWorkflowShare, setShowWorkflowShare] = useState(false);
  const [showBackups, setShowBackups] = useState(false);
  const [showMoreMenu, setShowMoreMenu] = useState(false);
  const [mobilePanel, setMobilePanel] = useState<"assets" | "scenes" | "inspector" | null>(null);
  const [canvasMode, setCanvasMode] = useState(false);
  const [canvasOpened, setCanvasOpened] = useState(false);
  const [canvasDirty, setCanvasDirty] = useState(false);
  const [assetPanelCollapsed, setAssetPanelCollapsed] = useState(false);
  const [inspectorCollapsed, setInspectorCollapsed] = useState(false);
  const [storyboardCollapsed, setStoryboardCollapsed] = useState(false);
  const [planRequest, setPlanRequest] = useState<{ sceneId: string; index: number } | null>(null);
  const [timelineDockHeight, setTimelineDockHeight] = useState(45); // percentage
  const [dockTab, setDockTab] = useState<"timeline" | "previs">("timeline");
  const dragRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    touchRecentProject(projectId, projectId);
  }, [projectId]);

  // Derive sidebar mode from inspector + dock state
  useEffect(() => {
    if (activeInspector === "camera") setSidebarMode("camera");
    else if (timelineDockOpen) setSidebarMode("timeline");
    else setSidebarMode("default");
  }, [activeInspector, timelineDockOpen, setSidebarMode]);

  // Reset maximize when timeline dock closes
  // Reset storyboard collapse when timeline dock closes
  useEffect(() => {
    if (!timelineDockOpen && storyboardCollapsed) setStoryboardCollapsed(false);
  }, [timelineDockOpen, storyboardCollapsed]);

  // Open the bottom dock to a specific tab (timeline or previs).
  // Collapse the storyboard to a thumbnail strip so the dock gets full height
  // (matches the original timeline dock open behavior).
  const openDock = (tab: "timeline" | "previs") => {
    setDockTab(tab);
    setTimelineDockOpen(true);
    setStoryboardCollapsed(true);
  };

  // Toggle timeline dock — closes if already on the timeline tab, else opens to it
  const handleTimelineToggle = () => {
    setMobilePanel(null);
    if (timelineDockOpen && dockTab === "timeline") {
      setTimelineDockOpen(false);
      setStoryboardCollapsed(false);
    } else {
      openDock("timeline");
    }
  };

  // Toggle previs dock — closes if already on the previs tab, else opens to it
  const handlePrevisToggle = () => {
    setMobilePanel(null);
    if (timelineDockOpen && dockTab === "previs") {
      setTimelineDockOpen(false);
      setStoryboardCollapsed(false);
    } else {
      openDock("previs");
    }
  };

  const openCanvasNode = useCallback((kind: "asset" | "scene" | "shot", id: string, sceneId?: string | null) => {
    setCanvasMode(false);
    if (kind === "shot") {
      setSelectedSceneId(sceneId || null);
      setSelectedShotId(id);
      setActiveInspector("shot");
      setMobilePanel("inspector");
    } else if (kind === "scene") {
      setSelectedSceneId(id);
      setSelectedShotId(null);
      setActiveInspector("generate");
      setMobilePanel("inspector");
    } else {
      setSelectedAssetId(id);
      setActiveInspector("generate");
      setMobilePanel("inspector");
    }
  }, [setActiveInspector, setSelectedAssetId, setSelectedSceneId, setSelectedShotId]);

  const clearPlanRequest = useCallback(() => setPlanRequest(null), []);

  const openPlanEntry = useCallback((sceneId: string, index: number) => {
    setSelectedSceneId(sceneId);
    setPlanRequest({ sceneId, index });
  }, [setSelectedSceneId]);

  const openAssetUsage = useCallback((target: AssetUsageTarget) => {
    setSelectedAssetId(null);
    setStoryboardCollapsed(false);
    if (target.kind === "plan") {
      openCanvasNode("scene", target.sceneId);
      openPlanEntry(target.sceneId, target.index);
      return;
    }
    if (target.kind === "shot") {
      setInspectorCollapsed(false);
      openCanvasNode("shot", target.shotId, target.sceneId);
    } else {
      openCanvasNode("scene", target.sceneId);
    }
  }, [openCanvasNode, openPlanEntry, setSelectedAssetId]);

  // Drag-to-resize for timeline dock
  useEffect(() => {
    if (!timelineDockOpen || storyboardCollapsed) return;
    const el = dragRef.current;
    if (!el) return;

    let startY = 0;
    let startPct = 45;
    // Track the current height in a ref-like local so the effect does not
    // need to re-run on every drag movement — re-running mid-drag would tear
    // down the in-flight window listeners and freeze the drag.
    let currentPct = timelineDockHeight;

    const onMouseMove = (e: MouseEvent) => {
      const container = el.parentElement;
      if (!container) return;
      const rect = container.getBoundingClientRect();
      const deltaPx = e.clientY - startY;
      const deltaPct = (deltaPx / rect.height) * 100;
      const newPct = Math.max(20, Math.min(80, startPct - deltaPct));
      currentPct = newPct;
      setTimelineDockHeight(newPct);
    };

    const onMouseUp = () => {
      document.body.style.cursor = "";
      document.body.style.userSelect = "";
      window.removeEventListener("mousemove", onMouseMove);
      window.removeEventListener("mouseup", onMouseUp);
    };

    const onMouseDown = (e: MouseEvent) => {
      e.preventDefault();
      startY = e.clientY;
      startPct = currentPct;
      document.body.style.cursor = "row-resize";
      document.body.style.userSelect = "none";
      window.addEventListener("mousemove", onMouseMove);
      window.addEventListener("mouseup", onMouseUp);
    };

    el.addEventListener("mousedown", onMouseDown);
    return () => {
      el.removeEventListener("mousedown", onMouseDown);
      window.removeEventListener("mousemove", onMouseMove);
      window.removeEventListener("mouseup", onMouseUp);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [timelineDockOpen, storyboardCollapsed]);

  useEffect(() => {
    if (!authLoading && !user) {
      router.replace("/");
    }
  }, [user, authLoading, router]);

  useEffect(() => {
    // Keep timeline.projectId in sync with the URL so components that read
    // from the store (e.g. PrevisInspector) use the correct project.
    setTimelineProjectId(projectId);
    const init = async () => {
      if (reloadAttempt > 0) setRetrying(true);
      try {
        const [drivers, assets, shots, scenes] = await Promise.all([
          getDrivers(),
          fetchAssets(projectId),
          fetchShots(projectId),
          fetchScenes(projectId),
        ]);
        setDrivers(drivers.image, drivers.video, drivers.audio);
        setAssets(assets);
        setShots(shots);
        setScenes(scenes);
        setConnected(true);
      } catch (e) {
        console.error("Failed to load project data:", e);
        setConnected(false);
        notify("项目数据加载失败；请检查后端连接后重试", "error");
      }
      setLoaded(true);
      setRetrying(false);
    };
    init();
  }, [notify, projectId, reloadAttempt, setAssets, setDrivers, setScenes, setShots, setTimelineProjectId]);

  const refreshProject = useCallback(async () => {
    const [nextAssets, nextShots, nextScenes] = await Promise.all([fetchAssets(projectId), fetchShots(projectId), fetchScenes(projectId)]);
    setAssets(nextAssets);
    setShots(nextShots);
    setScenes(nextScenes);
  }, [projectId, setAssets, setScenes, setShots]);

  const openGuideFirstShot = useCallback(() => {
    const firstShot = [...shots].sort((a, b) => (a.sequence_order ?? 0) - (b.sequence_order ?? 0))[0];
    if (!firstShot) return;
    setTimelineDockOpen(false);
    setStoryboardCollapsed(false);
    setSelectedSceneId(firstShot.scene_id);
    setSelectedShotId(firstShot.id);
    setActiveInspector("shot");
    setInspectorCollapsed(false);
  }, [setActiveInspector, setInspectorCollapsed, setSelectedSceneId, setSelectedShotId, setStoryboardCollapsed, setTimelineDockOpen, shots]);

  const openGuideVideoQueue = useCallback(() => {
    setTimelineDockOpen(false);
    setStoryboardCollapsed(false);
  }, [setDockTab, setStoryboardCollapsed, setTimelineDockOpen]);

  const openGuideTimeline = useCallback(() => {
    setDockTab("timeline");
    setTimelineDockOpen(true);
    setStoryboardCollapsed(true);
  }, [setStoryboardCollapsed, setTimelineDockOpen]);

  const selectStage = useCallback((stage: WorkspaceStage) => {
    if (canvasDirty && stage !== activeStage && !window.confirm("画布仍有未保存更改，确认离开当前阶段吗？")) {
      notify("已取消离开，未保存更改仍保留", "info");
      return;
    }
    const nextParams = new URLSearchParams(searchParams.toString());
    nextParams.set("stage", stage);
    router.replace(`/project/${encodeURIComponent(projectId)}?${nextParams.toString()}`, { scroll: false });
  }, [activeStage, canvasDirty, notify, projectId, router, searchParams]);

  const openTaskSource = useCallback((task: ProjectTask) => {
    setShowTasks(false);
    if (task.source.stage === "canvas") {
      selectStage("canvas");
      notify("已回到画布来源", "success");
      return;
    }
    if (task.source.stage === "timeline") {
      selectStage("timeline");
      notify("已回到时间线来源", "success");
      return;
    }
    if (task.source.stage === "delivery") {
      selectStage("delivery");
      notify("已回到交付来源", "success");
      return;
    }
    if (task.shot_id) {
      setSelectedSceneId(task.scene_id);
      setSelectedShotId(task.shot_id);
      setInspectorCollapsed(false);
      setActiveInspector("shot");
    }
    selectStage("generate");
    notify("已回到镜头生成来源", "success");
  }, [notify, selectStage, setActiveInspector, setSelectedSceneId, setSelectedShotId]);

  const openDiscoverySource = useCallback((item: DiscoveryResult) => {
    setShowDiscovery(false);
    if (item.kind === "asset" || item.kind === "world_card") {
      const assetId = typeof item.reference.asset_id === "string"
        ? item.reference.asset_id
        : typeof item.reference.linked_asset_id === "string" ? item.reference.linked_asset_id : null;
      if (assetId) setSelectedAssetId(assetId);
      setAssetPanelCollapsed(false);
      setActiveInspector("library");
      selectStage("assets");
      notify(`已回到素材来源：${item.title}`, "success");
      return;
    }
    if (item.kind === "workflow_template") {
      setShowSettings(true);
      notify(`已打开模板仓库：${item.title}`, "success");
      return;
    }
    setShowSync(true);
    notify(`已打开映射来源：${item.title}`, "success");
  }, [notify, selectStage, setActiveInspector, setSelectedAssetId]);

  useEffect(() => {
    const handleBeforeUnload = (event: BeforeUnloadEvent) => {
      if (!canvasDirty) return;
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", handleBeforeUnload);
    return () => window.removeEventListener("beforeunload", handleBeforeUnload);
  }, [canvasDirty]);

  useEffect(() => {
    const handleShortcut = (event: KeyboardEvent) => {
      const modifier = event.ctrlKey || event.metaKey;
      if (modifier && !event.shiftKey && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setShowDiscovery(true);
        return;
      }
      if (modifier && event.shiftKey && event.key.toLowerCase() === "t") {
        event.preventDefault();
        setShowTasks(true);
        return;
      }
      if (event.key !== "Escape") return;
      if (showMoreMenu) setShowMoreMenu(false);
      else if (showDiscovery) setShowDiscovery(false);
      else if (showTasks) setShowTasks(false);
      else if (showDirector) setShowDirector(false);
      else if (showCreation) setShowCreation(false);
      else if (showSourceText) setShowSourceText(false);
      else if (showScreenplayImport) setShowScreenplayImport(false);
      else if (showSettings) setShowSettings(false);
      else if (showSync) setShowSync(false);
      else if (showUsage) setShowUsage(false);
      else if (showWorkflowShare) setShowWorkflowShare(false);
      else if (showBackups) setShowBackups(false);
      else if (showHistory) setShowHistory(false);
      else if (mobilePanel) setMobilePanel(null);
    };
    window.addEventListener("keydown", handleShortcut);
    return () => window.removeEventListener("keydown", handleShortcut);
  }, [mobilePanel, showBackups, showCreation, showDirector, showDiscovery, showHistory, showMoreMenu, showScreenplayImport, showSettings, showSourceText, showSync, showTasks, showUsage, showWorkflowShare]);

  useEffect(() => {
    setShowScreenplayImport(activeStage === "script");
    if (activeStage === "canvas") {
      setMobilePanel(null);
      setCanvasOpened(true);
      setCanvasMode(true);
      setTimelineDockOpen(false);
      setStoryboardCollapsed(false);
      return;
    }

    setCanvasMode(false);
    if (activeStage === "timeline" || activeStage === "delivery") {
      setMobilePanel(null);
      setCanvasOpened(false);
      openDock("timeline");
      return;
    }

    setCanvasOpened(false);
    setTimelineDockOpen(false);
    setStoryboardCollapsed(false);
    if (activeStage === "assets") {
      setAssetPanelCollapsed(false);
      setActiveInspector("library");
      setMobilePanel("assets");
    } else if (activeStage === "generate") {
      setInspectorCollapsed(false);
      setActiveInspector("generate");
      setMobilePanel("inspector");
    } else {
      setMobilePanel(null);
    }
  }, [activeStage, setActiveInspector, setTimelineDockOpen]);

  return (
    <div className="flex h-[100dvh] w-screen flex-col overflow-hidden">
      {/* Header */}
      <header className="flex h-14 shrink-0 items-center gap-2 overflow-visible border-b border-studio-border bg-studio-panel/80 px-3 backdrop-blur-md sm:px-4">
        {/* Logo + project name */}
        <Link href="/" className="flex min-w-0 shrink-0 items-center gap-2.5 group">
          <div className="flex items-center justify-center w-7 h-7 rounded-lg bg-studio-accent/10 border border-studio-accent/20 group-hover:bg-studio-accent/20 transition-colors">
            <Film className="w-4 h-4 text-studio-accent" />
          </div>
          <span className="max-w-[42vw] truncate text-sm font-semibold sm:max-w-[240px]">{projectId}</span>
        </Link>

        {/* Right side */}
        <div className="ml-auto flex min-w-0 items-center justify-end gap-1 sm:gap-2">
          {/* Connection status */}
          <div className="flex items-center gap-1.5 text-xs">
            <div className={`w-2 h-2 rounded-full ${connected ? "bg-studio-success" : "bg-studio-danger"} ${connected ? "animate-pulse" : ""}`} />
            <span className="text-studio-muted hidden sm:inline">{connected ? "Connected" : "Offline"}</span>
          </div>

          <div className="hidden h-5 w-px bg-studio-border sm:block" />

          {/* Production canvas toggle */}
          <button
            onClick={() => {
              setCanvasOpened(true);
              setCanvasMode((current) => !current);
            }}
            className={`min-h-10 min-w-10 shrink-0 rounded-lg px-2 py-1.5 text-xs font-medium transition-all touch-manipulation sm:px-3 ${canvasMode ? "bg-studio-accent text-white" : "text-studio-muted hover:bg-studio-panelHover hover:text-studio-text"}`}
          >
            {canvasMode ? "返回分镜" : "画布"}
          </button>

          {/* Project AI director */}
          <button
            onClick={() => setShowDirector(true)}
            className="hidden items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium text-studio-muted transition-all hover:bg-studio-panelHover hover:text-studio-text lg:flex"
          >
            <MessagesSquare className="h-3.5 w-3.5" />
            <span className="hidden sm:inline">导演</span>
          </button>

          <button
            onClick={() => setShowCreation(true)}
            className="hidden items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium text-studio-muted transition-all hover:bg-studio-panelHover hover:text-studio-text lg:flex"
            title="对话创作：原文上下文与本地模型"
          >
            <Sparkles className="h-3.5 w-3.5" />
            <span className="hidden sm:inline">创作</span>
          </button>

          {/* Unified task center */}
          <button
            onClick={() => setShowTasks(true)}
            className="hidden items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium text-studio-muted transition-all hover:bg-studio-panelHover hover:text-studio-text lg:flex"
            title="统一任务中心（Ctrl/Cmd+Shift+T）"
          >
            <ListTodo className="h-3.5 w-3.5" />
            <span className="hidden sm:inline">任务</span>
          </button>

          {/* Local material and workflow discovery */}
          <button
            onClick={() => setShowDiscovery(true)}
            className="hidden items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium text-studio-muted transition-all hover:bg-studio-panelHover hover:text-studio-text lg:flex"
            title="本地素材与工作流发现（Ctrl/Cmd+K）"
          >
            <FolderSearch className="h-3.5 w-3.5" />
            <span className="hidden sm:inline">发现</span>
          </button>

          {/* Timeline dock toggle */}
          <button
            onClick={handleTimelineToggle}
            data-guide="timeline-toggle"
            className={`hidden items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition-all lg:flex ${
              timelineDockOpen && dockTab === "timeline"
                ? "bg-studio-accent text-white"
                : "text-studio-muted hover:text-studio-text hover:bg-studio-panelHover"
            }`}
          >
            <Video className="w-3.5 h-3.5" />
            <span className="hidden sm:inline">Timeline</span>
            {timelineDockOpen && dockTab === "timeline" ? <ChevronDown className="w-3 h-3" /> : <ChevronUp className="w-3 h-3" />}
          </button>

          {/* Previs dock toggle */}
          <button
            onClick={handlePrevisToggle}
            className={`hidden items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition-all lg:flex ${
              timelineDockOpen && dockTab === "previs"
                ? "bg-studio-accent text-white"
                : "text-studio-muted hover:text-studio-text hover:bg-studio-panelHover"
            }`}
          >
            <Move3d className="w-3.5 h-3.5" />
            <span className="hidden sm:inline">Previs</span>
            {timelineDockOpen && dockTab === "previs" ? <ChevronDown className="w-3 h-3" /> : <ChevronUp className="w-3 h-3" />}
          </button>

          <div className="hidden h-5 w-px bg-studio-border lg:block" />

          {/* Screenplay import */}
          <button
            onClick={() => setShowScreenplayImport(true)}
            data-guide="screenplay-import"
            className="hidden items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium text-studio-muted transition-colors hover:bg-studio-panelHover hover:text-studio-text lg:flex"
            title="Import Fountain screenplay"
          >
            <Upload className="w-3.5 h-3.5" />
            <span className="hidden sm:inline">Screenplay</span>
          </button>

          <button
            onClick={() => setShowSourceText(true)}
            className="hidden items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium text-studio-muted transition-colors hover:bg-studio-panelHover hover:text-studio-text lg:flex"
            title="原文源库与章节上下文"
          >
            <BookOpen className="w-3.5 h-3.5" />
            <span className="hidden sm:inline">原文</span>
          </button>

          <div className="hidden h-5 w-px bg-studio-border lg:block" />

          <ProjectSyncControl projectId={projectId} onRefresh={refreshProject} />

          {/* Settings */}
          <button
            onClick={() => setShowHistory(true)}
            className="hidden rounded-lg p-1.5 text-studio-muted transition-colors hover:bg-studio-panelHover hover:text-studio-text lg:block"
            title="Project versions and audit"
          >
            <History className="w-4 h-4" />
          </button>

          <button
            onClick={() => setShowSync(true)}
            className="hidden rounded-lg p-1.5 text-studio-muted transition-colors hover:bg-studio-panelHover hover:text-studio-text lg:block"
            title="Local / NAS material sync"
          >
            <CloudCog className="w-4 h-4" />
          </button>

          <button
            onClick={() => setShowUsage(true)}
            className="hidden rounded-lg p-1.5 text-studio-muted transition-colors hover:bg-studio-panelHover hover:text-studio-text lg:block"
            title="Usage and cost statistics"
          >
            <BarChart3 className="w-4 h-4" />
          </button>

          <button
            onClick={() => setShowWorkflowShare(true)}
            className="hidden rounded-lg p-1.5 text-studio-muted transition-colors hover:bg-studio-panelHover hover:text-studio-text lg:block"
            title="Workflow sharing and import"
          >
            <PackageOpen className="w-4 h-4" />
          </button>

          <button
            onClick={() => setShowBackups(true)}
            className="hidden rounded-lg p-1.5 text-studio-muted transition-colors hover:bg-studio-panelHover hover:text-studio-text lg:block"
            title="Project backups and restore"
          >
            <Archive className="w-4 h-4" />
          </button>

          <button
            onClick={() => setShowSettings(true)}
            className="hidden rounded-lg p-1.5 text-studio-muted transition-colors hover:bg-studio-panelHover hover:text-studio-text lg:block"
            title="Settings & API Keys"
          >
            <Settings className="w-4 h-4" />
          </button>

          <div className="hidden lg:block"><LocaleSwitcher /></div>
          <UserMenu />

          <div className="relative lg:hidden">
            <button
              type="button"
              onClick={() => setShowMoreMenu((current) => !current)}
              className="min-h-10 min-w-10 rounded-lg p-1.5 text-studio-muted transition-colors hover:bg-studio-panelHover hover:text-studio-text touch-manipulation"
              aria-label="打开更多项目工具"
              aria-expanded={showMoreMenu}
            >
              <MoreHorizontal className="h-4 w-4" />
            </button>
            {showMoreMenu && (
              <div className="absolute right-0 top-full z-50 mt-2 max-h-[calc(100dvh-5rem)] w-[min(18rem,calc(100vw-1rem))] overflow-y-auto rounded-xl border border-studio-border bg-studio-panel p-2 shadow-2xl">
                <button onClick={() => { setShowMoreMenu(false); setShowDirector(true); }} className="flex min-h-10 w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-xs text-studio-muted hover:bg-studio-panelHover hover:text-studio-text"><MessagesSquare className="h-3.5 w-3.5" />导演助手</button>
                <button onClick={() => { setShowMoreMenu(false); setShowCreation(true); }} className="flex min-h-10 w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-xs text-studio-muted hover:bg-studio-panelHover hover:text-studio-text"><Sparkles className="h-3.5 w-3.5" />对话创作</button>
                <button onClick={() => { setShowMoreMenu(false); setShowTasks(true); }} className="flex min-h-10 w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-xs text-studio-muted hover:bg-studio-panelHover hover:text-studio-text"><ListTodo className="h-3.5 w-3.5" />任务中心</button>
                <button onClick={() => { setShowMoreMenu(false); setShowDiscovery(true); }} className="flex min-h-10 w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-xs text-studio-muted hover:bg-studio-panelHover hover:text-studio-text"><FolderSearch className="h-3.5 w-3.5" />发现素材与工作流</button>
                <button onClick={() => { setShowMoreMenu(false); handleTimelineToggle(); }} className="flex min-h-10 w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-xs text-studio-muted hover:bg-studio-panelHover hover:text-studio-text"><Video className="h-3.5 w-3.5" />时间线</button>
                <button onClick={() => { setShowMoreMenu(false); handlePrevisToggle(); }} className="flex min-h-10 w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-xs text-studio-muted hover:bg-studio-panelHover hover:text-studio-text"><Move3d className="h-3.5 w-3.5" />预览</button>
                <button onClick={() => { setShowMoreMenu(false); setCanvasOpened(true); setCanvasMode((current) => !current); }} className="flex min-h-10 w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-xs text-studio-muted hover:bg-studio-panelHover hover:text-studio-text"><Network className="h-3.5 w-3.5" />{canvasMode ? "返回分镜" : "打开画布"}</button>
                <button onClick={() => { setShowMoreMenu(false); setShowScreenplayImport(true); }} className="flex min-h-10 w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-xs text-studio-muted hover:bg-studio-panelHover hover:text-studio-text"><Upload className="h-3.5 w-3.5" />导入剧本</button>
                <button onClick={() => { setShowMoreMenu(false); setShowSourceText(true); }} className="flex min-h-10 w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-xs text-studio-muted hover:bg-studio-panelHover hover:text-studio-text"><BookOpen className="h-3.5 w-3.5" />原文源库</button>
                <button onClick={() => { setShowMoreMenu(false); setShowHistory(true); }} className="flex min-h-10 w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-xs text-studio-muted hover:bg-studio-panelHover hover:text-studio-text"><History className="h-3.5 w-3.5" />版本与审计</button>
                <button onClick={() => { setShowMoreMenu(false); setShowSync(true); }} className="flex min-h-10 w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-xs text-studio-muted hover:bg-studio-panelHover hover:text-studio-text"><CloudCog className="h-3.5 w-3.5" />本地 / NAS 素材同步</button>
                <button onClick={() => { setShowMoreMenu(false); setShowUsage(true); }} className="flex min-h-10 w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-xs text-studio-muted hover:bg-studio-panelHover hover:text-studio-text"><BarChart3 className="h-3.5 w-3.5" />用量统计</button>
                <button onClick={() => { setShowMoreMenu(false); setShowWorkflowShare(true); }} className="flex min-h-10 w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-xs text-studio-muted hover:bg-studio-panelHover hover:text-studio-text"><PackageOpen className="h-3.5 w-3.5" />工作流分享</button>
                <button onClick={() => { setShowMoreMenu(false); setShowBackups(true); }} className="flex min-h-10 w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-xs text-studio-muted hover:bg-studio-panelHover hover:text-studio-text"><Archive className="h-3.5 w-3.5" />备份与恢复</button>
                <button onClick={() => { setShowMoreMenu(false); setShowSettings(true); }} className="flex min-h-10 w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-xs text-studio-muted hover:bg-studio-panelHover hover:text-studio-text"><Settings className="h-3.5 w-3.5" />设置</button>
                <div className="mt-1 border-t border-studio-border pt-1"><LocaleSwitcher /></div>
              </div>
            )}
          </div>
        </div>
      </header>

      <WorkspaceStageNav
        activeStage={activeStage}
        connected={connected}
        assetsCount={assets.length}
        scenesCount={scenes.length}
        shotsCount={shots.length}
        onSelect={selectStage}
      />

      {loaded && !connected && (
        <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-studio-danger/30 bg-studio-danger/10 px-3 py-2 text-xs text-studio-danger sm:px-5">
          <span>后端暂时不可用，已保留当前已加载的项目状态；媒体文件不会被复制或解码。</span>
          <button
            type="button"
            onClick={() => {
              setRetrying(true);
              setReloadAttempt((current) => current + 1);
              notify("正在重试连接项目服务…", "info");
            }}
            disabled={retrying}
            className="inline-flex shrink-0 items-center gap-1 rounded-lg border border-studio-danger/40 px-2.5 py-1 text-[11px] font-medium hover:bg-studio-danger/10 disabled:cursor-wait disabled:opacity-50"
          >
            <Loader2 className={`h-3 w-3 ${retrying ? "animate-spin" : "hidden"}`} />
            {retrying ? "重试中…" : "重试"}
          </button>
        </div>
      )}

      {loaded && !canvasMode && (
        <div className="grid shrink-0 grid-cols-4 gap-1.5 border-b border-studio-border bg-studio-panel/40 px-3 py-2 lg:hidden">
          <button
            type="button"
            onClick={() => setMobilePanel("assets")}
            className="flex min-h-11 min-w-0 items-center justify-center gap-1 rounded-lg border border-studio-border px-1.5 text-[11px] font-medium text-studio-muted touch-manipulation hover:border-studio-accent/60 hover:text-studio-text"
          >
            <Image className="h-3.5 w-3.5" />
            素材
            <span className="rounded-full bg-studio-bg/70 px-1.5 text-[9px]">{assets.length}</span>
          </button>
          <button
            type="button"
            onClick={() => setMobilePanel("scenes")}
            className="flex min-h-11 min-w-0 items-center justify-center gap-1 rounded-lg border border-studio-border px-1.5 text-[11px] font-medium text-studio-muted touch-manipulation hover:border-studio-accent/60 hover:text-studio-text"
          >
            <Film className="h-3.5 w-3.5" />
            场景
          </button>
          <button
            type="button"
            onClick={() => setMobilePanel("inspector")}
            className="flex min-h-11 min-w-0 items-center justify-center gap-1 rounded-lg border border-studio-border px-1.5 text-[11px] font-medium text-studio-muted touch-manipulation hover:border-studio-accent/60 hover:text-studio-text"
          >
            <Sparkles className="h-3.5 w-3.5" />
            检查器
          </button>
          <button
            type="button"
            onClick={() => setMobilePanel(null)}
            className="flex min-h-11 min-w-0 items-center justify-center gap-1 rounded-lg border border-studio-accent/70 bg-studio-accent/15 px-1.5 text-[11px] font-medium text-studio-text touch-manipulation"
          >
            <Clapperboard className="h-3.5 w-3.5" />
            分镜
          </button>
        </div>
      )}

      {/* Main content — 3-pane layout */}
      <div className="flex-1 flex overflow-hidden min-h-0">
        {/* Far-left pane: Asset Library (collapsible, near scenes) */}
        {!loaded ? null : (
          <aside className={`hidden bg-studio-panel/50 border-r border-studio-border overflow-hidden shrink-0 transition-all duration-200 lg:block ${assetPanelCollapsed ? "w-10" : "w-56"} ${canvasMode ? "!hidden" : ""}`}>
            {assetPanelCollapsed ? (
              <div className="flex flex-col items-center pt-3 gap-3">
                <button
                  onClick={() => setAssetPanelCollapsed(false)}
                  className="p-1.5 rounded-lg hover:bg-studio-panelHover text-studio-muted hover:text-studio-accent transition-colors"
                  title="Expand asset library"
                >
                  <PanelLeftOpen className="w-4 h-4" />
                </button>
                <Image className="w-4 h-4 text-studio-muted/50" />
              </div>
            ) : (
              <div className="h-full flex flex-col">
                <div className="flex items-center justify-between px-3 pt-2 pb-1">
                  <span className="text-[10px] text-studio-muted/50 uppercase tracking-wider">Assets</span>
                  <button
                    onClick={() => setAssetPanelCollapsed(true)}
                    className="p-1 rounded-lg hover:bg-studio-panelHover text-studio-muted hover:text-studio-accent transition-colors"
                    title="Collapse asset library"
                  >
                    <PanelLeftClose className="w-3.5 h-3.5" />
                  </button>
                </div>
                <div className="flex-1 overflow-y-auto">
                  <AssetLibrary projectId={projectId} mode={sidebarMode} onOpenUsage={openAssetUsage} />
                </div>
              </div>
            )}
          </aside>
        )}

        {/* Left pane: Inspector (collapsible) */}
        {!loaded ? null : (
          <aside className={`hidden shrink-0 overflow-hidden transition-all duration-200 lg:block ${inspectorCollapsed ? "w-10" : "w-[420px]"} ${canvasMode ? "!hidden" : ""}`}>
            {inspectorCollapsed ? (
              <div className="flex flex-col items-center pt-3 gap-3 bg-studio-panel/30 border-r border-studio-border h-full">
                <button
                  onClick={() => setInspectorCollapsed(false)}
                  className="p-1.5 rounded-lg hover:bg-studio-panelHover text-studio-muted hover:text-studio-accent transition-colors"
                  title="Expand inspector"
                >
                  <PanelLeftOpen className="w-4 h-4" />
                </button>
                <Sparkles className="w-4 h-4 text-studio-muted/50" />
              </div>
            ) : (
              <div className="h-full flex flex-col">
                <div className="flex items-center justify-between px-2 pt-2 pb-1 bg-studio-panel/50 border-b border-studio-border shrink-0">
                  <span className="text-[10px] text-studio-muted/50 uppercase tracking-wider">Inspector</span>
                  <button
                    onClick={() => setInspectorCollapsed(true)}
                    className="p-1 rounded-lg hover:bg-studio-panelHover text-studio-muted hover:text-studio-accent transition-colors"
                    title="Collapse inspector"
                  >
                    <PanelLeftClose className="w-3.5 h-3.5" />
                  </button>
                </div>
                <div className="flex-1 overflow-hidden min-h-0">
                  <InspectorPanel projectId={projectId} />
                </div>
              </div>
            )}
          </aside>
        )}

        {/* Center pane: Storyboard + Timeline dock */}
        <main className={`flex-1 flex flex-col overflow-hidden min-h-0 bg-studio-bg ${canvasMode ? "hidden" : ""}`}>
          {!loaded ? (
            <div className="flex flex-col items-center justify-center h-full gap-3">
              <Loader2 className="w-8 h-8 animate-spin text-studio-accent" />
              <p className="text-sm text-studio-muted">Loading workspace...</p>
            </div>
          ) : (
            <>
              {/* Storyboard area (collapses to thumbnail strip) */}
              {!storyboardCollapsed && (
                <div className="flex-1 overflow-hidden min-h-0 flex flex-col" style={timelineDockOpen ? { height: `${100 - timelineDockHeight}%` } : undefined}>
                  <div className="flex-1 overflow-hidden min-h-0">
                    <ShotComposer
                      projectId={projectId}
                      onRevealInspector={() => setInspectorCollapsed(false)}
                      planRequest={planRequest}
                      onOpenPlan={openPlanEntry}
                      onPlanRequestHandled={clearPlanRequest}
                    />
                  </div>
                </div>
              )}

              {/* Storyboard collapsed — thumbnail strip */}
              {storyboardCollapsed && (
                <div className="flex items-center gap-2 px-3 py-1.5 bg-studio-panel/50 border-b border-studio-border shrink-0 overflow-x-auto">
                  <span className="text-[10px] text-studio-muted/60 uppercase tracking-wider shrink-0">Shots</span>
                  <div className="flex items-center gap-1 overflow-x-auto">
                    {[...shots].sort((a, b) => (a.sequence_order ?? 0) - (b.sequence_order ?? 0)).map((shot, idx) => (
                      <button
                        key={shot.id}
                        onClick={(e) => {
                          e.stopPropagation();
                          setSelectedShotId(shot.id);
                          setActiveInspector("shot");
                        }}
                        className={`relative shrink-0 rounded border transition-all overflow-hidden ${
                          selectedShotId === shot.id
                            ? "border-studio-accent ring-1 ring-studio-accent/40"
                            : "border-studio-border hover:border-studio-accent/40"
                        }`}
                        title={`${idx + 1}. ${shot.name}`}
                      >
                        <div className="w-16 h-9 bg-studio-bg flex items-center justify-center">
                          {shot.frame_image_path ? (
                            <img src={shot.frame_image_path} alt={shot.name} className="w-full h-full object-cover" />
                          ) : (
                            <span className="text-[8px] text-studio-muted/40">No frame</span>
                          )}
                        </div>
                        <div className="absolute top-0 left-0 px-0.5 text-[8px] font-bold bg-black/60 text-white rounded-br">
                          {idx + 1}
                        </div>
                      </button>
                    ))}
                    {shots.length === 0 && (
                      <span className="text-[10px] text-studio-muted/40">No shots yet</span>
                    )}
                  </div>
                  <button
                    onClick={() => setStoryboardCollapsed(false)}
                    className="flex items-center gap-1 px-2 py-0.5 text-[10px] text-studio-muted hover:text-studio-accent rounded transition-colors shrink-0 ml-auto"
                    title="Restore storyboard"
                  >
                    <ChevronDown className="w-3 h-3" />
                    Restore
                  </button>
                </div>
              )}

              {/* Bottom dock — tabs: Timeline / Previs (collapsible, resizable) */}
              {timelineDockOpen && (
                <div
                  className={`border-t border-studio-border animate-fade-in overflow-hidden flex flex-col ${storyboardCollapsed ? "flex-1" : ""}`}
                  style={storyboardCollapsed ? undefined : { height: `${timelineDockHeight}%` }}
                >
                  {/* Drag handle for resizing */}
                  {!storyboardCollapsed && (
                    <div
                      ref={dragRef}
                      className="h-1.5 bg-studio-border hover:bg-studio-accent/40 cursor-row-resize shrink-0 transition-colors"
                    />
                  )}

                  {/* Dock tab bar */}
                  <div className="flex items-center gap-0.5 px-2 pt-1 pb-1 bg-studio-panel/50 border-b border-studio-border shrink-0">
                    <button
                      onClick={() => setDockTab("timeline")}
                      className={`flex items-center gap-1.5 px-2.5 py-1 text-[11px] font-medium rounded-lg transition-all ${
                        dockTab === "timeline"
                          ? "bg-studio-accent text-white"
                          : "text-studio-muted hover:text-studio-text hover:bg-studio-panelHover"
                      }`}
                    >
                      <Video className="w-3 h-3" />
                      Timeline
                    </button>
                    <button
                      onClick={() => setDockTab("previs")}
                      className={`flex items-center gap-1.5 px-2.5 py-1 text-[11px] font-medium rounded-lg transition-all ${
                        dockTab === "previs"
                          ? "bg-studio-accent text-white"
                          : "text-studio-muted hover:text-studio-text hover:bg-studio-panelHover"
                      }`}
                    >
                      <Move3d className="w-3 h-3" />
                      Previs
                    </button>
                  </div>

                  {/* Dock content — single instance, swapped by tab */}
                  <div className="flex-1 overflow-hidden min-h-0">
                    {dockTab === "timeline" ? (
                      <TimelineEditor projectId={projectId} />
                    ) : (
                      <div className="h-full p-2">
                        <PrevisStage />
                      </div>
                    )}
                  </div>
                </div>
              )}
            </>
          )}
        </main>

        {canvasOpened && (
          <main className={`flex-1 overflow-hidden min-h-0 bg-studio-bg ${canvasMode ? "" : "hidden"}`}>
            <ProductionCanvas
              projectId={projectId}
              active={canvasMode}
              assets={assets}
              scenes={scenes}
              shots={shots}
              onOpenNode={openCanvasNode}
              onDirtyChange={setCanvasDirty}
            />
          </main>
        )}
      </div>

      {mobilePanel && loaded && !canvasMode && (
        <div className="fixed inset-0 z-[80] lg:hidden">
          <button
            type="button"
            aria-label="关闭移动面板"
            className="absolute inset-0 bg-black/70 backdrop-blur-sm"
            onClick={() => setMobilePanel(null)}
          />
          <section className="absolute inset-x-0 bottom-0 flex max-h-[82dvh] flex-col rounded-t-2xl border border-studio-border bg-studio-panel shadow-2xl">
            <div className="flex min-h-14 shrink-0 items-center justify-between border-b border-studio-border px-4">
              <div>
                <p className="text-sm font-semibold text-studio-text">{mobilePanel === "assets" ? "素材库" : mobilePanel === "scenes" ? "场景" : "检查器"}</p>
                <p className="text-[11px] text-studio-muted">向下滑动关闭，面板内容可独立滚动</p>
              </div>
              <button
                type="button"
                aria-label="关闭移动面板"
                onClick={() => setMobilePanel(null)}
                className="flex min-h-10 min-w-10 items-center justify-center rounded-lg text-studio-muted hover:bg-studio-panelHover hover:text-studio-text touch-manipulation"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto p-2 pb-[calc(env(safe-area-inset-bottom)+0.5rem)]">
              {mobilePanel === "assets" ? (
                <AssetLibrary projectId={projectId} mode={sidebarMode} onOpenUsage={openAssetUsage} />
              ) : mobilePanel === "scenes" ? (
                <ScenePanel projectId={projectId} planRequest={planRequest} onPlanRequestHandled={clearPlanRequest} />
              ) : (
                <InspectorPanel projectId={projectId} />
              )}
            </div>
          </section>
        </div>
      )}

      {loaded && (
        <WorkflowGuide
          projectId={projectId}
          scenes={scenes}
          shots={shots}
          selectedShotId={selectedShotId}
          screenplayImportOpen={showScreenplayImport}
          timelineDockOpen={timelineDockOpen}
          onOpenImport={() => setShowScreenplayImport(true)}
          onOpenFirstShot={openGuideFirstShot}
          onOpenVideoQueue={openGuideVideoQueue}
          onOpenTimeline={openGuideTimeline}
        />
      )}

      {/* Settings Modal */}
      {showHistory && <ProjectHistoryPanel projectId={projectId} onClose={() => setShowHistory(false)} />}
      {showSync && <SyncPanel projectId={projectId} onClose={() => setShowSync(false)} />}
      {showUsage && <UsagePanel projectId={projectId} onClose={() => setShowUsage(false)} />}
      {showWorkflowShare && <WorkflowSharePanel projectId={projectId} onClose={() => setShowWorkflowShare(false)} />}
      {showBackups && <ProjectBackupPanel projectId={projectId} onClose={() => setShowBackups(false)} onRestored={refreshProject} />}
      {showTasks && <TaskCenterPanel projectId={projectId} onClose={() => setShowTasks(false)} onOpenSource={openTaskSource} onNotify={notify} />}
      {showDiscovery && <DiscoveryPanel projectId={projectId} selectedSceneId={selectedSceneId} selectedShotId={selectedShotId} scenes={scenes} shots={shots} onClose={() => setShowDiscovery(false)} onOpenSource={openDiscoverySource} onNotify={notify} />}
      {showSettings && <SettingsPanel onClose={() => setShowSettings(false)} />}
      {showSourceText && <SourceTextPanel projectId={projectId} onClose={() => setShowSourceText(false)} onNotify={notify} />}
      {showCreation && <CreationWorkspacePanel projectId={projectId} onClose={() => setShowCreation(false)} onNotify={notify} />}

      {/* Screenplay Import Modal */}
      {showScreenplayImport && (
        <ScreenplayImportModal projectId={projectId} onClose={() => setShowScreenplayImport(false)} />
      )}

      {showDirector && <AIDirectorPanel projectId={projectId} onClose={() => setShowDirector(false)} onProjectChanged={refreshProject} />}
    </div>
  );
}
