import React, { useCallback, useEffect, useRef, useState } from 'react';
import { AnimatePresence, motion, MotionConfig } from 'motion/react';
import { Check, ChevronDown, FileUp, History, Keyboard, Loader2, Locate, LocateOff, Moon, Search, Sun } from 'lucide-react';
import { Toaster, toast } from 'sonner';
import { Modal, spring } from '../ui.jsx';
import { useWorkbenchSync } from '../use-workbench-sync.js';
import { useDesignWorkflow } from '../use-design-workflow.js';
import { useWorkbenchTrace } from '../use-workbench-trace.js';
import { useWorkbenchAnalysis } from '../use-workbench-analysis.js';
import { useWorkbenchUI } from '../use-workbench-ui.js';
import { homeCamera } from '../workbench-camera.js';
import { resolveFocus } from '../workbench-ui.js';
import HistoryWorkspace from '../HistoryWorkspace.jsx';
import { isDesktopApp, openNativeModelFile, setTitleBarTheme } from './desktop-bridge.js';
import {
  DEFAULT_AGENT_WIDTH,
  PAGE_TO_VIEW,
  clampAgentWidth,
  loadAgentDrawerWidth,
  loadStudioPrefs,
  loadViewportMode,
  saveAgentDrawerWidth,
  saveStudioPrefs,
  saveViewportMode,
} from './studio-state.js';
import { LocaleProvider, getViewLabels, useLocale } from './i18n.js';
import { McpBrandIcon } from './AgentBrandIcons.jsx';
import { LensMarkIcon, MtfCurveIcon, OptiForgeBrandIcon, OpticalNodeGlyph } from './OpticalIcons.jsx';
import { resolveEngineBadge } from './optical-metrics.js';
import LayoutStage from './LayoutStage.jsx';
import AnalysisStage from './AnalysisStage.jsx';
import WorkflowStage from './WorkflowStage.jsx';
import DeliverablesStage from './DeliverablesStage.jsx';
import AgentDrawer from './AgentDrawer.jsx';
import CommandPalette from './CommandPalette.jsx';

const BACKGROUND_POLL_TOOLS = new Set(['zemax_design_workflow']);

function ShortcutsModal({ onClose, locale, t }) {
  const isEn = locale === 'en';
  const rows = [
    ['Ctrl + K', isEn ? 'Open Command Palette' : '打开命令面板'],
    ['Ctrl + O', isEn ? 'Open .zmx / .zos Model' : '打开 .zmx / .zos 模型'],
    ['3', isEn ? 'Toggle 2D Section / 3D Solid Viewport' : '切换 2D 截面 / 3D 实体光路'],
    ['R', isEn ? 'Toggle Real Ray Tracing' : '开关实时光线追迹'],
    ['L', isEn ? 'Toggle LDE Prescription Table' : '开关处方表 (LDE)'],
    ['I', isEn ? 'Toggle Surface Inspector / DFM' : '开关右侧属性与 DFM 面板'],
    ['A', isEn ? 'Toggle Agent Hub Drawer' : '开关 Agent 协同侧栏'],
    ['G', isEn ? 'Open Abbe Glass Map & Power Table' : '打开阿贝玻璃图与光焦度表'],
    ['P', isEn ? 'Open Per-Surface Paraxial & RAID Table' : '打开逐面近轴光线与光焦度表'],
    ['[ / ]', isEn ? 'Previous / Next Optical Surface' : '切换上一面 / 下一面'],
    ['/', isEn ? 'Optical Slash Commands (in Chat)' : '对话栏调出光学快捷指令'],
    ['?', isEn ? 'Show Keyboard Shortcuts' : '查看键盘快捷键'],
  ];
  return (
    <Modal title={t('layout.shortcuts_title')} className="shortcuts-dialog" onClose={onClose}>
      <div className="divide-y divide-[var(--st-line)] text-xs">
        {rows.map(([keyCombo, desc]) => (
          <div key={keyCombo} className="py-2 flex items-center justify-between gap-4">
            <span className="text-[var(--st-text)]">{desc}</span>
            <kbd className="px-2 py-0.5 rounded-md bg-[var(--st-soft)] border border-[var(--st-line)] font-mono-tech text-[11px] text-[var(--st-muted)]">
              {keyCombo}
            </kbd>
          </div>
        ))}
      </div>
    </Modal>
  );
}

function StudioShellInner() {
  const { locale, toggleLocale, t } = useLocale();
  const [view, setView] = useState('layout');
  const [page, setPage] = useState('design');
  const sync = useWorkbenchSync();
  const flow = useDesignWorkflow(sync, { poll: view === 'workflow' });
  const trace = useWorkbenchTrace(sync);
  const analysis = useWorkbenchAnalysis(sync);

  const [selected, setSelected] = useState(1);
  const [analysisTab, setAnalysisTab] = useState('overview');
  const [analysisField, setAnalysisField] = useState(null);
  const [analysisHistoryReq, setAnalysisHistoryReq] = useState(null);
  const [focusRequest, setFocusRequest] = useState(null);
  const [prefs, setPrefs] = useState(() => loadStudioPrefs());
  const [viewMode, setViewMode] = useState(() => loadViewportMode());
  const [preset3dRequest, setPreset3dRequest] = useState(null);
  const [agentWidth, setAgentWidth] = useState(() => clampAgentWidth(loadAgentDrawerWidth(), typeof window !== 'undefined' ? window.innerWidth : null));
  const [resizingAgent, setResizingAgent] = useState(false);
  const [dragHoverModel, setDragHoverModel] = useState(false);
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  const [engineMenuOpen, setEngineMenuOpen] = useState(false);
  const [engineProbe, setEngineProbe] = useState(null);
  const engineMenuRef = useRef(null);
  const resizeCleanupRef = useRef(null);

  const [followAgent, setFollowAgent] = useState(() => {
    try { return localStorage.getItem('optiforge-follow-agent') !== 'off'; } catch { return true; }
  });

  const updatePref = useCallback((key) => {
    setPrefs((cur) => {
      const next = { ...cur, [key]: !cur[key] };
      saveStudioPrefs(next);
      return next;
    });
  }, []);

  const changeViewMode = useCallback((nextMode) => {
    const norm = nextMode === '3d' ? '3d' : '2d';
    setViewMode(norm);
    saveViewportMode(norm);
  }, []);

  useEffect(() => {
    try { localStorage.setItem('optiforge-follow-agent', followAgent ? 'on' : 'off'); } catch { /* ignore */ }
  }, [followAgent]);

  const uiLink = useWorkbenchUI(
    sync.api,
    sync.engine?.service_instance_id ?? null,
    page,
    setPage,
    { canWorkflow: sync.canCollaborate === true, canAnalyze: sync.canAnalyze === true },
    setFocusRequest,
    followAgent,
  );

  const [camera, setCamera] = useState(homeCamera);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [cmdOpen, setCmdOpen] = useState(false);
  const [agentPromptSeed, setAgentPromptSeed] = useState({ text: '', seq: 0 });
  const [agentActivity, setAgentActivity] = useState({ running: false, thinking: false, activeTools: 0 });
  const [theme, setTheme] = useState(() => {
    try { return localStorage.getItem('optiforge-theme') || 'system'; } catch { return 'system'; }
  });
  const [systemDark, setSystemDark] = useState(window.matchMedia('(prefers-color-scheme: dark)').matches);
  const resolvedTheme = theme === 'system' ? (systemDark ? 'dark' : 'light') : theme;

  const fileRef = useRef(null);
  const previousModel = useRef(null);
  const handledDesignFocus = useRef(null);
  const handledAnalysisFocus = useRef(null);
  const dragDepthRef = useRef(0);

  const { snapshot } = sync;
  const model = snapshot?.model;
  const activePendingTasks = (sync.engine?.tasks?.pending || []).filter(
    (task) => !BACKGROUND_POLL_TOOLS.has(task?.tool),
  );
  const pendingTask = activePendingTasks[0];
  const busy = sync.phase === 'connecting' || sync.importing || (sync.phase === 'running' && activePendingTasks.length > 0);

  const openAgentWithPrompt = useCallback((text, opts = {}) => {
    setAgentPromptSeed({
      text: String(text || ''),
      displayText: opts?.displayText ? String(opts.displayText) : '',
      seq: Date.now() + Math.random(),
      autoSend: Boolean(opts?.autoSend),
    });
    setPrefs((cur) => {
      if (cur.agentOpen) return cur;
      const next = { ...cur, agentOpen: true };
      saveStudioPrefs(next);
      return next;
    });
  }, []);

  useEffect(() => {
    const query = window.matchMedia('(prefers-color-scheme: dark)');
    const onChange = () => setSystemDark(query.matches);
    query.addEventListener('change', onChange);
    return () => query.removeEventListener('change', onChange);
  }, []);

  useEffect(() => {
    const root = document.getElementById('optiforge-soft-studio');
    if (root) {
      root.dataset.theme = resolvedTheme;
      root.style.colorScheme = resolvedTheme;
    }
    try { localStorage.setItem('optiforge-theme', theme); } catch { /* ignore */ }
    setTitleBarTheme(resolvedTheme);
  }, [theme, resolvedTheme]);

  useEffect(() => {
    if (!snapshot) return;
    const identity = `${snapshot.sync.service_instance_id}:${snapshot.sync.model_id}`;
    if (previousModel.current !== identity) {
      setSelected(snapshot.model.surfaces.find((s) => s.index === 1)?.index ?? snapshot.model.surfaces[0]?.index ?? 0);
      setCamera(homeCamera());
      previousModel.current = identity;
    } else {
      setSelected((cur) => (snapshot.model.surfaces.some((s) => s.index === cur) ? cur : snapshot.model.surfaces[0]?.index ?? 0));
    }
  }, [snapshot]);

  // Sync Follow Agent page commands to active Studio view
  useEffect(() => {
    const mapped = PAGE_TO_VIEW[page];
    if (mapped) setView(mapped);
  }, [page]);

  useEffect(() => {
    if (focusRequest?.page !== 'design' || handledDesignFocus.current === focusRequest.id) return;
    handledDesignFocus.current = focusRequest.id;
    const result = resolveFocus('design', focusRequest.focus, { surfaces: model?.surfaces.map((s) => s.index) || [] });
    if (result.actual) setSelected(result.actual.surface);
    setView('layout');
    uiLink.reportFocus(focusRequest.id, result.actual, result.reason);
  }, [focusRequest, model, uiLink]);

  useEffect(() => {
    if (focusRequest?.page !== 'analysis' || handledAnalysisFocus.current === focusRequest.id) return;
    handledAnalysisFocus.current = focusRequest.id;
    const result = resolveFocus('analysis', focusRequest.focus, { fields: analysis.result?.settings.fields || null });
    if (result.actual) {
      setAnalysisTab(result.actual.tab);
      if (result.actual.field) setAnalysisField(result.actual.field);
    }
    setView('analysis');
    uiLink.reportFocus(focusRequest.id, result.actual, result.reason);
  }, [focusRequest, analysis.result, uiLink]);

  const onOpenModel = useCallback(async () => {
    if (isDesktopApp() && sync.canDesktopOpenPath) {
      const picked = await openNativeModelFile();
      if (picked) await sync.openModelPath(picked);
      return;
    }
    fileRef.current?.click();
  }, [sync]);

  useEffect(() => {
    const handler = (event) => {
      if (typeof event.detail === 'string' && event.detail) sync.openModelPath(event.detail);
    };
    window.addEventListener('optiforge-desktop-open', handler);
    return () => window.removeEventListener('optiforge-desktop-open', handler);
  }, [sync]);

  // Keyboard shortcuts (including operational Ctrl/Cmd+O, G, [, ] and single-key panel toggles)
  useEffect(() => {
    const onKeyDown = (e) => {
      const k = e.key.toLowerCase();
      if ((e.ctrlKey || e.metaKey) && !e.altKey && k === 'o') {
        e.preventDefault();
        if (sync.canImportModel && !busy) onOpenModel();
        return;
      }
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      const tag = e.target?.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || e.target?.isContentEditable) return;
      if (k === 'l') updatePref('ldeOpen');
      else if (k === 'i') updatePref('inspectorOpen');
      else if (k === 'a') updatePref('agentOpen');
      else if (k === '3') changeViewMode(viewMode === '3d' ? '2d' : '3d');
      else if (k === 'r' && snapshot) trace.enable(!trace.enabled);
      else if (k === 'g') {
        setAnalysisTab('glass_map');
        setView('analysis');
        setPage('analysis');
      } else if (k === 'p') {
        setAnalysisTab('paraxial');
        setView('analysis');
        setPage('analysis');
      } else if ((e.key === '[' || e.key === ']') && model?.surfaces?.length) {
        const list = model.surfaces;
        const pos = list.findIndex((s) => s.index === selected);
        const delta = e.key === ']' ? 1 : -1;
        const nextIdx = list[((pos >= 0 ? pos : 0) + delta + list.length) % list.length].index;
        setSelected(nextIdx);
      } else if (e.key === '?') setShortcutsOpen((v) => !v);
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [updatePref, changeViewMode, viewMode, snapshot, trace, sync.canImportModel, busy, onOpenModel, model, selected]);

  // Clamp Agent drawer width on viewport resize & clean up any active drag on unmount
  useEffect(() => {
    const onResize = () => {
      setAgentWidth((w) => clampAgentWidth(w, window.innerWidth));
    };
    window.addEventListener('resize', onResize);
    return () => {
      window.removeEventListener('resize', onResize);
      resizeCleanupRef.current?.();
    };
  }, []);

  // Resizable Agent Drawer drag controller (leak-free on pointercancel/blur/unmount + selection suppression)
  const startResizeAgent = (e) => {
    e.preventDefault();
    resizeCleanupRef.current?.();
    setResizingAgent(true);
    const startX = e.clientX;
    const startW = agentWidth;
    const prevUserSelect = document.body.style.userSelect;
    const prevCursor = document.body.style.cursor;
    document.body.style.userSelect = 'none';
    document.body.style.cursor = 'col-resize';
    let lastW = startW;

    const cleanup = (persist = false) => {
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
      window.removeEventListener('pointercancel', onCancel);
      window.removeEventListener('blur', onCancel);
      document.body.style.userSelect = prevUserSelect;
      document.body.style.cursor = prevCursor;
      setResizingAgent(false);
      resizeCleanupRef.current = null;
      if (persist) saveAgentDrawerWidth(lastW);
    };
    const onMove = (ev) => {
      lastW = clampAgentWidth(startW + (startX - ev.clientX), window.innerWidth);
      setAgentWidth(lastW);
    };
    const onUp = (ev) => {
      lastW = clampAgentWidth(startW + (startX - ev.clientX), window.innerWidth);
      setAgentWidth(lastW);
      cleanup(true);
    };
    const onCancel = () => {
      cleanup(true);
    };

    resizeCleanupRef.current = () => cleanup(false);
    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
    window.addEventListener('pointercancel', onCancel);
    window.addEventListener('blur', onCancel);
  };

  // Drag-and-drop .zmx / .zos import handlers (always prevent browser navigation on dropped files)
  const handleDragEnter = (e) => {
    if (!e.dataTransfer?.types?.includes('Files')) return;
    e.preventDefault();
    if (!sync.canImportModel) return;
    dragDepthRef.current += 1;
    setDragHoverModel(true);
  };
  const handleDragOver = (e) => {
    if (!e.dataTransfer?.types?.includes('Files')) return;
    e.preventDefault();
  };
  const handleDragLeave = (e) => {
    e.preventDefault();
    if (!sync.canImportModel) return;
    dragDepthRef.current = Math.max(0, dragDepthRef.current - 1);
    if (dragDepthRef.current === 0) setDragHoverModel(false);
  };
  const allowJsonImport = sync.engineBackend === 'optiland';
  const engineBadge = resolveEngineBadge(null, sync.engineBackend, sync.demoMode);
  const engineTitle = sync.canSwitchEngine
    ? t('engine.click_to_switch')
    : engineBadge.id === 'optiland'
      ? (locale === 'en' ? 'Built-in Optiland Engine (Zero Zemax Dependency)' : '内置 Optiland 独立物理引擎（零 Zemax 依赖）')
      : engineBadge.id === 'demo'
        ? (locale === 'en' ? 'Isolated Simulated Demo Engine' : '隔离演示模拟引擎')
        : engineBadge.id === 'workflow_only'
          ? (locale === 'en' ? 'Collaboration Workflow Only' : '仅协作工作流模式')
          : (locale === 'en' ? 'Native Zemax OpticStudio (ZOS-API)' : '原生 Zemax OpticStudio (ZOS-API)');

  useEffect(() => {
    if (!engineMenuOpen) return undefined;
    const ac = new AbortController();
    sync.api.getEngineStatus(ac.signal).then((info) => {
      if (!ac.signal.aborted) setEngineProbe(info);
    }).catch(() => {});
    const onPointerDown = (e) => {
      if (engineMenuRef.current && !engineMenuRef.current.contains(e.target)) setEngineMenuOpen(false);
    };
    const onKeyDown = (e) => {
      if (e.key === 'Escape') setEngineMenuOpen(false);
    };
    window.addEventListener('pointerdown', onPointerDown);
    window.addEventListener('keydown', onKeyDown);
    return () => {
      ac.abort();
      window.removeEventListener('pointerdown', onPointerDown);
      window.removeEventListener('keydown', onKeyDown);
    };
  }, [engineMenuOpen, sync.api]);

  const handleSelectEngine = async (targetId) => {
    setEngineMenuOpen(false);
    if (!sync.canSwitchEngine || sync.switchingEngine || targetId === sync.engineBackend) return;
    try {
      const reply = await sync.switchEngine(targetId, { preserveModel: true });
      if (!reply) return;
      toast.success(targetId === 'zemax' ? t('engine.switched_zemax') : t('engine.switched_optiland'));
      if (reply.model_sync_warning) toast.warning(reply.model_sync_warning);
    } catch (error) {
      toast.error(error?.message || (locale === 'en' ? 'Failed to switch optical engine' : '切换光学引擎失败'));
    }
  };

  const handleDrop = (e) => {
    e.preventDefault();
    dragDepthRef.current = 0;
    setDragHoverModel(false);
    if (!sync.canImportModel) return;
    const file = e.dataTransfer?.files?.[0];
    if (!file) return;
    const pattern = allowJsonImport ? /\.(zmx|zos|json)$/i : /\.(zmx|zos)$/i;
    if (!pattern.test(file.name)) {
      toast.error(
        allowJsonImport
          ? (locale === 'en' ? 'Please drop a .zmx, .zos, or .json file' : '请拖入 .zmx、.zos 或 .json 光学模型文件')
          : (locale === 'en' ? 'Please drop a .zmx or .zos file' : '请拖入 .zmx 或 .zos 光学模型文件'),
      );
      return;
    }
    setView('layout');
    sync.importModel(file);
  };

  const selectView = (next) => {
    setView(next);
    if (next === 'layout') setPage('design');
    else if (next === 'analysis') setPage('analysis');
    else if (next === 'workflow') setPage('workflow');
  };

  return (
    <MotionConfig reducedMotion="user" transition={spring}>
      <div
        className="studio-shell-v2 relative"
        data-studio-v2="true"
        data-desktop={String(isDesktopApp())}
        data-engine-backend={engineBadge.id}
        data-service-instance={sync.engine?.service_instance_id}
        data-model-id={sync.engine?.model_id}
        data-model-revision={sync.engine?.model_revision}
        onDragEnter={handleDragEnter}
        onDragOver={handleDragOver}
        onDragLeave={handleDragLeave}
        onDrop={handleDrop}
      >
        <header className="app-titlebar relative z-30">
          <div className="flex items-center gap-2 min-w-0">
            <OptiForgeBrandIcon size={18} className="text-[var(--st-text)] flex-shrink-0" />
            <span className="font-semibold text-[13px] tracking-tight">OptiForge</span>
            {sync.canSwitchEngine ? (
              <div ref={engineMenuRef} className="relative no-drag flex-shrink-0">
                <button
                  type="button"
                  data-action="toggle-engine-menu"
                  disabled={sync.switchingEngine}
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => setEngineMenuOpen((v) => !v)}
                  className={`badge-status inline-flex items-center gap-1 cursor-pointer transition-opacity hover:opacity-85 ${
                    engineBadge.tone === 'pass' ? 'badge-pass' : engineBadge.tone === 'blue' ? 'badge-blue' : engineBadge.tone === 'warn' ? 'badge-warn' : 'badge-info'
                  }`}
                  title={engineTitle}
                >
                  <span data-testid="studio-engine-badge">{engineBadge.label}</span>
                  {sync.switchingEngine ? <Loader2 size={10} className="animate-spin" /> : <ChevronDown size={10} />}
                </button>
                <AnimatePresence>
                  {engineMenuOpen && (
                    <motion.div
                      data-testid="engine-switcher-popover"
                      initial={{ opacity: 0, y: -4, scale: 0.98 }}
                      animate={{ opacity: 1, y: 0, scale: 1 }}
                      exit={{ opacity: 0, y: -4, scale: 0.98 }}
                      transition={{ duration: 0.14 }}
                      className="instrument-sheet absolute left-0 top-full mt-1.5 w-[272px] p-2 z-50 space-y-1 text-xs"
                    >
                      <div className="px-2 py-1 text-[10.5px] font-semibold uppercase tracking-wider text-[var(--st-muted)]">
                        {t('engine.switch_title')}
                      </div>
                      {['optiland', 'zemax'].map((engId) => {
                        const probeItem = engineProbe?.engines?.find((item) => item.id === engId);
                        const isActive = sync.engineBackend === engId;
                        const isAvailable = engId === 'optiland' ? true : (probeItem ? probeItem.available : true);
                        const label = engId === 'optiland' ? t('engine.optiland_name') : t('engine.zemax_name');
                        const desc = engId === 'optiland' ? t('engine.optiland_desc') : t('engine.zemax_desc');
                        return (
                          <button
                            key={engId}
                            type="button"
                            data-engine-option={engId}
                            disabled={sync.switchingEngine}
                            onMouseDown={(e) => e.preventDefault()}
                            onClick={() => handleSelectEngine(engId)}
                            className={`w-full text-left px-2.5 py-2 rounded-xl flex items-start justify-between gap-2 transition-colors ${
                              isActive ? 'bg-[var(--st-accent-soft)]' : 'hover:bg-[var(--st-soft)]'
                            } ${!isAvailable && !isActive ? 'opacity-65' : ''}`}
                          >
                            <div className="min-w-0 space-y-0.5">
                              <div className="flex items-center gap-1.5">
                                <span className={`font-medium text-[12px] ${isActive ? 'text-[var(--st-text)]' : ''}`}>{label}</span>
                                <span className={`badge-status !text-[9.5px] !px-1.5 !py-0 ${
                                  isActive
                                    ? (engId === 'optiland' ? 'badge-pass' : 'badge-blue')
                                    : (isAvailable ? 'badge-info' : 'badge-warn')
                                }`}>
                                  {isActive ? t('engine.active') : (isAvailable ? t('engine.available') : t('engine.unavailable'))}
                                </span>
                              </div>
                              <div className="text-[10.5px] text-[var(--st-muted)] leading-snug">{desc}</div>
                              {!isAvailable && probeItem?.reason && (
                                <div className="text-[10px] text-[var(--st-warn)] leading-snug break-words">{probeItem.reason}</div>
                              )}
                            </div>
                            {isActive && <Check size={14} className="flex-shrink-0 mt-0.5 text-[var(--st-text)]" />}
                          </button>
                        );
                      })}
                    </motion.div>
                  )}
                </AnimatePresence>
              </div>
            ) : (
              <span
                data-testid="studio-engine-badge"
                className={`badge-status flex-shrink-0 ${engineBadge.tone === 'pass' ? 'badge-pass' : engineBadge.tone === 'blue' ? 'badge-blue' : engineBadge.tone === 'warn' ? 'badge-warn' : 'badge-info'}`}
                title={engineTitle}
              >
                {engineBadge.label}
              </span>
            )}
            {model && (
              <span className="text-xs text-[var(--st-muted)] truncate">
                {model.name} <span className="opacity-65 font-mono-tech">r{sync.engine?.model_revision ?? 0}</span>
              </span>
            )}
            {pendingTask && (
              <span className="hidden lg:inline-flex items-center gap-1.5 text-[11px] text-[var(--st-muted)] truncate max-w-[160px]" title={pendingTask.tool}>
                <span className="status-dot dot-warn animate-pulse" />
                <span className="truncate">{pendingTask.tool}</span>
              </span>
            )}
          </div>

          <nav className="seg-control no-drag" aria-label="Primary View">
            {Object.entries(getViewLabels(locale)).map(([id, label]) => {
              if (id === 'workflow' && sync.canCollaborate === false) return null;
              const NavIcon = id === 'layout'
                ? LensMarkIcon
                : id === 'analysis'
                  ? MtfCurveIcon
                  : (props) => <OpticalNodeGlyph id={id === 'workflow' ? 'milestones' : 'deliverables'} {...props} />;
              return (
                <button
                  key={id}
                  type="button"
                  data-nav-view={id}
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => selectView(id)}
                  className={`seg-item ${view === id ? 'is-active' : ''}`}
                >
                  {view === id && <motion.span className="seg-pill-bg" layoutId="studio-v2-nav" transition={spring} />}
                  <span className="inline-flex items-center gap-1.5">
                    <NavIcon size={13} />
                    <span>{label}</span>
                  </span>
                </button>
              );
            })}
          </nav>

          <div className="flex items-center justify-end gap-0.5 no-drag">
            {sync.canImportModel && (
              <button type="button" className="icon-btn" title={t('nav.open_model')} onClick={onOpenModel} disabled={busy}>
                <FileUp size={15} />
              </button>
            )}
            <button type="button" className="icon-btn" title={t('nav.cmd_palette')} onClick={() => setCmdOpen(true)}>
              <Search size={15} />
            </button>
            <button
              type="button"
              data-action="toggle-agent"
              aria-pressed={prefs.agentOpen}
              className="icon-btn relative"
              title={t('nav.agent_drawer')}
              onClick={() => updatePref('agentOpen')}
            >
              <McpBrandIcon size={15} />
              <span className={`status-dot absolute top-1 right-1 ${sync.transportMode === 'ws' ? 'dot-pass' : 'dot-muted'}`} />
            </button>
            <button
              type="button"
              className="icon-btn"
              aria-pressed={followAgent}
              title={followAgent ? t('nav.follow_on') : t('nav.follow_off')}
              onClick={() => setFollowAgent((v) => !v)}
            >
              {followAgent ? <Locate size={15} /> : <LocateOff size={15} />}
            </button>
            <button type="button" className="icon-btn" title={t('nav.history')} onClick={() => setHistoryOpen(true)}>
              <History size={15} />
            </button>
            <button type="button" className="icon-btn" title={t('nav.shortcuts')} onClick={() => setShortcutsOpen(true)}>
              <Keyboard size={15} />
            </button>
            <button
              type="button"
              data-action="toggle-locale"
              className="chip-btn !h-7 !px-2 text-[11px] font-mono-tech"
              title={locale === 'zh' ? t('nav.to_en') : t('nav.to_zh')}
              onClick={toggleLocale}
            >
              {locale === 'zh' ? 'EN' : '中文'}
            </button>
            <button
              type="button"
              data-action="toggle-theme"
              className="icon-btn"
              title={resolvedTheme === 'dark' ? t('nav.to_light') : t('nav.to_dark')}
              onClick={() => setTheme(resolvedTheme === 'dark' ? 'light' : 'dark')}
            >
              {resolvedTheme === 'dark' ? <Sun size={15} /> : <Moon size={15} />}
            </button>
          </div>
        </header>

        <input
          type="file"
          ref={fileRef}
          accept={allowJsonImport ? '.zmx,.zos,.json' : '.zmx,.zos'}
          hidden
          aria-label="Select optical model file"
          onChange={(event) => {
            const chosen = event.target.files[0];
            event.target.value = '';
            if (chosen) {
              setView('layout');
              sync.importModel(chosen);
            }
          }}
        />

        <div className="flex-1 min-h-0 flex overflow-hidden">
          <main className="flex-1 min-w-0 min-h-0 relative">
            <AnimatePresence mode="wait" initial={false}>
              <motion.div
                key={view}
                initial={{ opacity: 0 }}
                animate={{ opacity: 1 }}
                exit={{ opacity: 0 }}
                transition={{ duration: 0.14 }}
                className="h-full w-full"
              >
                {view === 'layout' && (
                  <LayoutStage
                    sync={sync}
                    trace={trace}
                    selected={selected}
                    onSelect={setSelected}
                    camera={camera}
                    setCamera={setCamera}
                    inspectorOpen={prefs.inspectorOpen}
                    onToggleInspector={() => updatePref('inspectorOpen')}
                    ldeOpen={prefs.ldeOpen}
                    onToggleLde={() => updatePref('ldeOpen')}
                    viewMode={viewMode}
                    onChangeViewMode={changeViewMode}
                    preset3dRequest={preset3dRequest}
                    onOpenGlassMap={() => {
                      setAnalysisTab('glass_map');
                      selectView('analysis');
                    }}
                    onOpenModel={onOpenModel}
                    onAskAgent={openAgentWithPrompt}
                    busy={busy}
                    resolvedTheme={resolvedTheme}
                    agentActivity={agentActivity}
                    workflowStage={flow.view?.stage}
                  />
                )}
                {view === 'analysis' && (
                  <AnalysisStage
                    sync={sync}
                    analysis={analysis}
                    resolvedTheme={resolvedTheme}
                    tab={analysisTab}
                    setTab={setAnalysisTab}
                    field={analysisField}
                    setField={setAnalysisField}
                    onAskAgent={openAgentWithPrompt}
                    onJumpToSurface={(surfIdx) => {
                      setSelected(surfIdx);
                      selectView('layout');
                    }}
                    openHistoryRequest={analysisHistoryReq}
                  />
                )}
                {view === 'workflow' && (
                  <WorkflowStage
                    flow={flow}
                    sync={sync}
                    selected={selected}
                    onBack={() => selectView('layout')}
                    focusRequest={focusRequest}
                    onFocusReport={uiLink.reportFocus}
                    onOpenAgentWithPrompt={openAgentWithPrompt}
                  />
                )}
                {view === 'deliverables' && (
                  <DeliverablesStage
                    sync={sync}
                    resolvedTheme={resolvedTheme}
                    onAskAgent={openAgentWithPrompt}
                  />
                )}
              </motion.div>
            </AnimatePresence>
          </main>

          <AnimatePresence initial={false}>
            {prefs.agentOpen && (
              <motion.div
                key="agent-drawer"
                initial={{ width: 0, opacity: 0 }}
                animate={{ width: agentWidth, opacity: 1 }}
                exit={{ width: 0, opacity: 0 }}
                transition={resizingAgent ? { duration: 0 } : { duration: 0.24, ease: [0.22, 1, 0.36, 1] }}
                className="h-full overflow-hidden flex-shrink-0 flex"
              >
                <div
                  role="separator"
                  aria-orientation="vertical"
                  aria-label="Resize Agent Drawer"
                  data-testid="agent-drawer-resizer"
                  onPointerDown={startResizeAgent}
                  onDoubleClick={() => {
                    setAgentWidth(DEFAULT_AGENT_WIDTH);
                    saveAgentDrawerWidth(DEFAULT_AGENT_WIDTH);
                  }}
                  className={`resize-handle-v ${resizingAgent ? 'is-active' : ''}`}
                />
                <motion.div
                  initial={{ x: 18 }}
                  animate={{ x: 0 }}
                  exit={{ x: 14 }}
                  transition={{ duration: 0.24, ease: [0.22, 1, 0.36, 1] }}
                  className="flex-1 min-w-0 h-full"
                >
                  <AgentDrawer
                    sync={sync}
                    initialPrompt={agentPromptSeed}
                    resolvedTheme={resolvedTheme}
                    onActivityChange={setAgentActivity}
                    onClose={() => updatePref('agentOpen')}
                  />
                </motion.div>
              </motion.div>
            )}
          </AnimatePresence>
        </div>

        {/* Frosted Dropzone Overlay for Drag-and-Drop .zmx / .zos */}
        <AnimatePresence>
          {dragHoverModel && (
            <motion.div
              key="model-dropzone"
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              transition={{ duration: 0.14 }}
              className="pointer-events-none absolute inset-0 z-50 bg-[var(--st-backdrop)] backdrop-blur-sm flex items-center justify-center p-6"
            >
              <div className="glass-surface rounded-2xl px-8 py-6 text-center space-y-2 border-2 border-dashed border-[var(--st-text)]/35">
                <LensMarkIcon size={28} className="mx-auto text-[var(--st-text)]" />
                <div className="text-sm font-semibold">{t('layout.drop_model_title')}</div>
                <div className="text-xs text-[var(--st-muted)]">{t('layout.drop_model_hint')}</div>
              </div>
            </motion.div>
          )}
        </AnimatePresence>

        <CommandPalette
          open={cmdOpen}
          onOpenChange={setCmdOpen}
          actions={{
            surfaces: model?.surfaces || [],
            canCollaborate: sync.canCollaborate !== false,
            canImportModel: sync.canImportModel,
            viewMode,
            setView: selectView,
            onSelectSurface: setSelected,
            onToggleLde: () => updatePref('ldeOpen'),
            onToggleInspector: () => updatePref('inspectorOpen'),
            onToggleAgent: () => updatePref('agentOpen'),
            onToggleViewMode: () => {
              selectView('layout');
              changeViewMode(viewMode === '3d' ? '2d' : '3d');
            },
            onToggleRays: () => {
              selectView('layout');
              trace.enable(!trace.enabled);
            },
            onOpenGlassMap: () => {
              setAnalysisTab('glass_map');
              selectView('analysis');
            },
            onOpenAnalysisTab: (nextTab) => {
              setAnalysisTab(nextTab);
              selectView('analysis');
            },
            onOpenAnalysisHistory: () => {
              selectView('analysis');
              setAnalysisHistoryReq({ seq: Date.now() });
            },
            onApply3dPreset: (presetId) => {
              selectView('layout');
              changeViewMode('3d');
              setPreset3dRequest({ preset: presetId, seq: Date.now() });
            },
            onOpenShortcuts: () => setShortcutsOpen(true),
            onToggleTheme: () => setTheme(resolvedTheme === 'dark' ? 'light' : 'dark'),
            onToggleLocale: toggleLocale,
            onOpenModel,
            onRefresh: sync.refresh,
            onOpenHistory: () => setHistoryOpen(true),
          }}
        />

        {historyOpen && (
          <Modal className="history-dialog" title={t('nav.history')} onClose={() => setHistoryOpen(false)}>
            <HistoryWorkspace sync={sync} />
          </Modal>
        )}

        {shortcutsOpen && (
          <ShortcutsModal onClose={() => setShortcutsOpen(false)} locale={locale} t={t} />
        )}

        <Toaster
          theme={resolvedTheme}
          position="bottom-right"
          offset={16}
          toastOptions={{
            style: {
              fontFamily: 'var(--font-mono)',
              fontSize: '12px',
              background: 'var(--st-panel)',
              color: 'var(--st-text)',
              border: '1px solid var(--st-line)',
            },
          }}
        />
      </div>
    </MotionConfig>
  );
}

export default function StudioShell() {
  return (
    <LocaleProvider>
      <StudioShellInner />
    </LocaleProvider>
  );
}
