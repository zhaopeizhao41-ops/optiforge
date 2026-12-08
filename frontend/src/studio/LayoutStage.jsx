import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { AnimatePresence, motion } from 'motion/react';
import { Group, Panel, Separator } from 'react-resizable-panels';
import { Activity, Box, Focus, Layers, Minus, PanelRightOpen, Plus, RefreshCw, SlidersHorizontal, Square, Table2 } from 'lucide-react';
import { LensMarkIcon, RayBundleIcon } from './OpticalIcons.jsx';
import { Modal } from '../ui.jsx';
import { NativeScene } from '../NativeScene.jsx';
import { SurfacePicker } from '../SurfacePicker.jsx';
import { homeCamera, zoomCamera, MIN_ZOOM, MAX_ZOOM } from '../workbench-camera.js';
import { useLocale } from './i18n.js';
import { computeOpticalTelemetry, lookupOpticalGlass } from './optical-metrics.js';
import { fieldColor } from './echarts-options.js';
import InspectorCard from './InspectorCard.jsx';
import LensTableTray from './LensTableTray.jsx';
import OpticalScene3D from './OpticalScene3D.jsx';
import AsciiSharksOverlay from './AsciiSharksOverlay.jsx';
import { resolveSharkPhase } from './shark-lifecycle.js';

const PILL_SPRING = { type: 'spring', stiffness: 520, damping: 38, mass: 0.7 };
const fmtCompact = (v, digits = 1) => (v != null && Number.isFinite(v) ? Number(v).toFixed(digits) : null);
const fmtHoverVal = (v) => {
  if (v === 'Infinity') return '∞';
  if (v === '-Infinity') return '−∞';
  const n = Number(v);
  if (!Number.isFinite(n)) return '—';
  return n.toFixed(2);
};

export default function LayoutStage({
  sync,
  trace,
  selected,
  onSelect,
  camera,
  setCamera,
  inspectorOpen,
  onToggleInspector,
  ldeOpen,
  onToggleLde,
  viewMode = '2d',
  onChangeViewMode = null,
  preset3dRequest = null,
  onOpenGlassMap = null,
  onOpenModel,
  onAskAgent = null,
  busy,
  resolvedTheme = 'light',
  agentActivity = null,
  workflowStage = null,
}) {
  const { locale, t } = useLocale();
  const isEn = locale === 'en';
  const surfaceLabel = (surface, lastVal) =>
    surface.index === 0 ? (isEn ? 'Obj' : '物') : surface.index === lastVal ? (isEn ? 'Ima' : '像') : `S${surface.index}`;
  const { snapshot, error } = sync;
  const model = snapshot?.model;
  const layout = snapshot?.display_layout || snapshot?.layout;
  const modelRev = sync.engine?.model_revision ?? null;
  const has2dLayout = Boolean(snapshot && (layout?.contours?.surfaces?.length > 0 || (model?.surfaces?.length || 0) > 2));
  const agentRunning = Boolean(agentActivity?.running || agentActivity?.thinking);
  // Sharks only patrol when an Agent turn or active optical engine computation is genuinely running right now;
  // persisted workflow stages ('awaiting_agent' / 'researching') from idle projects must not trigger idle sharks.
  const workflowThinking = false;
  // Only heavy Agent/optimization modeling tasks wake up the ocean patrol; quick local trace/analysis/refresh must not flash ghosted Agent pills
  const NON_SHARK_TOOLS = new Set(['zemax_design_workflow', 'trace', 'analysis', 'refresh', 'zemax_get_workbench_snapshot']);
  const activeOpticalPendingCount = (sync.engine?.tasks?.pending || []).filter(
    (task) => task?.tool && !NON_SHARK_TOOLS.has(task.tool),
  ).length;
  const loadingModelOnly = Boolean(sync.importing || sync.phase === 'connecting');

  const [dfm, setDfm] = useState(null);
  const [loadingDfm, setLoadingDfm] = useState(false);
  const [inspectorTabRequest, setInspectorTabRequest] = useState(null);
  const [scene3dSlotEl, setScene3dSlotEl] = useState(null);
  const [showBarrel2d, setShowBarrel2d] = useState(false);
  const [hiddenFields2d, setHiddenFields2d] = useState(() => new Set());
  const [hovered2dSurf, setHovered2dSurf] = useState(null);

  useEffect(() => {
    setHiddenFields2d(new Set());
  }, [trace.result?.result_id]);

  const loadDfm = useCallback(async () => {
    setLoadingDfm(true);
    try {
      setDfm(await sync.api.checkDfm());
    } catch {
      setDfm(null);
    } finally {
      setLoadingDfm(false);
    }
  }, [sync.api]);

  useEffect(() => {
    if (sync.engine?.model_revision) loadDfm();
    else setDfm(null);
  }, [sync.engine?.service_instance_id, sync.engine?.model_id, sync.engine?.model_revision, loadDfm]);

  const telemetry = useMemo(() => computeOpticalTelemetry(model, dfm), [model, dfm]);

  const [sharkOverride, setSharkOverride] = useState(null);
  const clearedRef = useRef(true);
  const [sharkPhase, setSharkPhase] = useState(() =>
    resolveSharkPhase({
      agentRunning,
      agentThinking: agentRunning,
      workflowThinking,
      pendingTaskCount: activeOpticalPendingCount,
      prevPhase: 'hidden',
      cleared: true,
      override: null,
    }),
  );

  useEffect(() => {
    const onPreview = (ev) => {
      const next = ev?.detail?.phase ?? null;
      if (next === 'swimming') clearedRef.current = false;
      setSharkOverride(next);
    };
    window.addEventListener('optiforge-shark-preview', onPreview);
    return () => window.removeEventListener('optiforge-shark-preview', onPreview);
  }, []);

  useEffect(() => {
    setSharkPhase((prev) => {
      const activeRun = agentRunning || workflowThinking || activeOpticalPendingCount > 0;
      if (activeRun) {
        clearedRef.current = false;
      }
      return resolveSharkPhase({
        agentRunning,
        agentThinking: agentRunning,
        workflowThinking,
        pendingTaskCount: activeOpticalPendingCount,
        prevPhase: prev,
        cleared: clearedRef.current,
        override: sharkOverride,
      });
    });
  }, [agentRunning, workflowThinking, activeOpticalPendingCount, sharkOverride]);

  const handleSharksDeparted = useCallback(() => {
    clearedRef.current = true;
    setSharkPhase((prev) => (sharkOverride ? prev : 'hidden'));
  }, [sharkOverride]);

  const last = model?.surfaces.at(-1)?.index;
  const physical = model?.surfaces.filter((s) => s.index > 0 && s.index < last) || [];
  const around = Math.max(0, physical.findIndex((s) => s.index === selected) - 3);
  const chips = physical.slice(Math.min(around, Math.max(0, physical.length - 6)), Math.min(around, Math.max(0, physical.length - 6)) + 6);

  const [traceModal, setTraceModal] = useState(null); // 'settings' | 'details' | null
  const issues = [...new Set([...(layout?.issues || []), ...(layout?.validation_issues || [])])];
  const settings = trace.settings;
  const can3D = Boolean(snapshot && layout?.status === 'ready' && layout?.surfaces?.length > 0);
  const activeMode = viewMode === '3d' && can3D ? '3d' : '2d';

  const toggleOption = (name, index, max) => {
    if (!settings) return;
    const values = settings[name];
    const next = values.includes(index) ? values.filter((v) => v !== index) : values.length < max ? [...values, index] : values;
    if (next.length) trace.setSettings({ ...settings, [name]: next });
  };

  const dfmTone = dfm?.summary
    ? (dfm.summary.critical > 0 ? 'fail' : dfm.summary.warn > 0 ? 'warn' : 'pass')
    : null;

  const isDark = resolvedTheme === 'dark';
  const trace2dFields = useMemo(() => {
    if (!trace.result?.rays?.length) return [];
    return [...new Set(trace.result.rays.map((r) => r.field?.index).filter(Number.isInteger))].sort((a, b) => a - b);
  }, [trace.result]);

  const toggle2dField = (fIdx) => {
    setHiddenFields2d((prev) => {
      const next = new Set(prev);
      if (next.has(fIdx)) next.delete(fIdx);
      else next.add(fIdx);
      return next;
    });
  };

  const hovered2dReadout = useMemo(() => {
    if (hovered2dSurf == null || !model?.surfaces?.length) return null;
    const s = model.surfaces.find((surf) => surf.index === hovered2dSurf);
    if (!s) return null;
    const glasses = telemetry?.glassesUsed || [];
    const frontElem = glasses.find((g) => g.surfaceIndex === s.index) || null;
    const backElem = glasses.find((g) => g.backSurfaceIndex === s.index) || null;
    const elem = frontElem || backElem;
    const surfMatRaw = String(s.material || '').trim();
    const isSurfAir = !surfMatRaw || surfMatRaw.toUpperCase() === 'AIR';
    const glass = lookupOpticalGlass(!isSurfAir ? surfMatRaw : elem?.material);
    const dfmEl = telemetry?.surfaceDfmMap?.get(elem?.surfaceIndex ?? s.index) || null;
    const isCementedIface = Boolean(frontElem && backElem);
    const tag = s.index === last
      ? 'IMA'
      : s.is_stop
        ? `S${s.index} · STOP`
        : isCementedIface
          ? `${backElem.label}/${frontElem.label} · S${s.index}`
          : elem
            ? `${elem.label} · S${s.index}`
            : `S${s.index}`;
    const matDisplay = isCementedIface
      ? `${backElem.material} | ${frontElem.material}`
      : (backElem && isSurfAir)
        ? `${backElem.material} → AIR`
        : (surfMatRaw || 'AIR');
    return {
      title: tag,
      material: matDisplay,
      glassNote: glass ? `nd ${glass.nd.toFixed(3)} / Vd ${glass.vd.toFixed(1)}` : null,
      detail: `R ${fmtHoverVal(s.radius)} · T ${fmtHoverVal(s.thickness)} · SD ${fmtHoverVal(s.semi_diameter)}`,
      dfmStatus: dfmEl?.status || null,
      dfmLabel: dfmEl ? `ET ${dfmEl.et_ca_plus_1mm ?? '—'}` : null,
    };
  }, [hovered2dSurf, model, telemetry, last]);

  const openDfmTab = () => {
    if (!inspectorOpen) onToggleInspector();
    setInspectorTabRequest({ tab: 'dfm', seq: Date.now() });
  };

  const canvasBody = (
    <div className="relative h-full w-full canvas-dot-grid canvas-stage overflow-hidden">
      {/* ASCII ocean backdrop: calm patrol ONLY while an Agent/optical task is actively running, gently fades out when done */}
      <AsciiSharksOverlay
        phase={sharkPhase}
        theme={resolvedTheme}
        opacity={resolvedTheme === 'dark' ? 0.44 : 0.32}
        clearCentre={has2dLayout}
        onDeparted={handleSharksDeparted}
        className="absolute inset-0 z-10"
        testId="layout-ascii-sharks"
      />

      {/* Main full-bleed optical scene (2D Axial Section OR Interactive 3D Solid/Cutaway) */}
      {snapshot ? (
        activeMode === '3d' ? (
          <motion.div
            key={`scene-3d-rev-${modelRev ?? 0}`}
            initial={{ opacity: 0.9, scale: 0.992 }}
            animate={{ opacity: 1, scale: 1 }}
            transition={{ duration: 0.24, ease: [0.22, 1, 0.36, 1] }}
            className="relative z-15 h-full w-full"
          >
            <OpticalScene3D
              layout={layout}
              model={model}
              trace={trace.result}
              showRays={trace.enabled}
              selected={selected}
              onSelect={onSelect}
              resolvedTheme={resolvedTheme}
              rightInset={inspectorOpen ? 276 : 0}
              presetRequest={preset3dRequest}
              controlsContainer={scene3dSlotEl}
            />
          </motion.div>
        ) : (
          <motion.div
            key={`scene-rev-${modelRev ?? 0}`}
            initial={{ opacity: 0.92, scale: 0.994 }}
            animate={{ opacity: 1, scale: 1 }}
            transition={{ duration: 0.3, ease: [0.22, 1, 0.36, 1] }}
            className="relative z-15 h-full w-full transition-[padding] duration-200"
            style={{ paddingRight: inspectorOpen ? '276px' : '0px' }}
          >
            <NativeScene
              key={`${snapshot.sync.service_instance_id}:${snapshot.sync.model_id}`}
              layout={layout}
              trace={trace.result}
              selected={selected}
              onSelect={onSelect}
              camera={camera}
              onCameraChange={setCamera}
              showBarrel={showBarrel2d}
              hiddenFields={hiddenFields2d}
              hideBuiltinLegend
              onHoverSurface={setHovered2dSurf}
              resolvedTheme={resolvedTheme}
              locale={locale}
            />
          </motion.div>
        )
      ) : (
        <div
          className="relative z-15 h-full w-full flex flex-col items-center justify-center px-6"
          style={{ paddingRight: inspectorOpen ? '276px' : '0px' }}
          role="status"
          data-testid="layout-empty-state"
        >
          <div className="glass-surface rounded-2xl px-7 py-6 max-w-[340px] w-full flex flex-col items-center text-center gap-3.5">
            <div className="w-10 h-10 rounded-xl bg-[var(--st-soft)] border border-[var(--st-line)] flex items-center justify-center text-[var(--st-text)]">
              <LensMarkIcon size={20} className={loadingModelOnly ? 'animate-pulse' : ''} />
            </div>
            <div className="space-y-1">
              <p className="text-[13px] font-medium text-[var(--st-text)]">
                {loadingModelOnly ? t('layout.loading_model') : error || t('layout.no_model')}
              </p>
              <p className="text-[11px] text-[var(--st-muted)] leading-relaxed">
                {t('layout.empty_hint')}
              </p>
            </div>
            {sync.canImportModel && !loadingModelOnly && (
              <button
                type="button"
                onMouseDown={(e) => e.preventDefault()}
                className="chip-btn is-active !h-8 !px-4 rounded-xl"
                onClick={onOpenModel}
              >
                {t('layout.open_zmx')}
              </button>
            )}
          </div>
        </div>
      )}

      {/* Unified Top-Left Floating HUD Stack (Row 1: Rays/Dim/Telemetry, Row 2: 3D Controls Portal -> Zero Overlap) */}
      {(snapshot || sharkPhase !== 'hidden') && (
        <div
          className="absolute top-3.5 left-4 z-20 flex flex-col items-start gap-1.5 pointer-events-none"
          style={{ maxWidth: inspectorOpen ? 'calc(100% - 296px)' : 'calc(100% - 32px)' }}
        >
        <div
          data-testid="layout-top-hud-row"
          className="flex items-center gap-2 flex-wrap pointer-events-auto"
        >
          {snapshot && (
            <>
              <div className="glass-surface rounded-xl px-1.5 py-1 flex items-center gap-1">
                <button
                  type="button"
                  data-action="toggle-rays"
                  aria-pressed={trace.enabled}
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => trace.enable(!trace.enabled)}
                  className={`chip-btn ${trace.enabled ? 'is-active' : ''}`}
                >
                  <RayBundleIcon size={14} /> {t('layout.rays')}
                </button>
                {trace.enabled && (
                  <button type="button" onMouseDown={(e) => e.preventDefault()} className="icon-btn" title={t('layout.trace_settings')} onClick={() => setTraceModal('settings')}>
                    <SlidersHorizontal size={13} />
                  </button>
                )}
                <button type="button" onMouseDown={(e) => e.preventDefault()} className="icon-btn relative" title={t('layout.trace_details')} onClick={() => setTraceModal('details')}>
                  <Activity size={13} />
                  {(issues.length > 0 || trace.error) && <span className="status-dot dot-warn absolute top-1 right-1" />}
                </button>
              </div>

              {can3D && onChangeViewMode && (
                <div className="glass-surface rounded-xl p-1 flex items-center gap-0.5" role="group" aria-label="Viewport Dimension">
                  {[
                    ['2d', Square, t('layout.view_2d')],
                    ['3d', Box, t('layout.view_3d')],
                  ].map(([mid, Icon, lbl]) => (
                    <button
                      key={mid}
                      type="button"
                      data-viewport-mode={mid}
                      onMouseDown={(e) => e.preventDefault()}
                      onClick={() => onChangeViewMode(mid)}
                      className={`relative chip-btn !h-7 !px-2.5 text-[11.5px] ${activeMode === mid ? 'is-active' : ''}`}
                    >
                      {activeMode === mid && (
                        <motion.span className="seg-pill-bg !rounded-lg" layoutId="layout-dim-pill" transition={PILL_SPRING} />
                      )}
                      <span className="relative z-1 inline-flex items-center gap-1">
                        <Icon size={12} />
                        <span>{lbl}</span>
                      </span>
                    </button>
                  ))}
                </div>
              )}

              {telemetry && (
                <div
                  data-testid="layout-telemetry-hud"
                  className="hidden xl:flex glass-surface rounded-xl px-2.5 py-1 items-center gap-2.5 text-[11px] font-mono-tech text-[var(--st-muted)]"
                >
                  {telemetry.paraxialEfl != null && (
                    <button
                      type="button"
                      onMouseDown={(e) => e.preventDefault()}
                      onClick={() => onOpenGlassMap?.()}
                      className="hover:opacity-80 cursor-pointer"
                      title={isEn ? 'Estimated Paraxial EFL (click for Glass & Power breakdown)' : 'd 光目录近轴估算焦距（点击查看玻璃与光焦度分解）'}
                    >
                      EFL <strong className="text-[var(--st-text)] font-semibold">{fmtCompact(telemetry.paraxialEfl, 1)}</strong>
                      {telemetry.workingFNumber != null && ` · F/${fmtCompact(telemetry.workingFNumber, 1)}`}
                    </button>
                  )}
                  {telemetry.totalTrack != null && (
                    <span>
                      TOTR <strong className="text-[var(--st-text)] font-semibold">{fmtCompact(telemetry.totalTrack, 1)}</strong>
                    </span>
                  )}
                  {telemetry.bfl != null && (
                    <span>
                      BFL <strong className="text-[var(--st-text)] font-semibold">{fmtCompact(telemetry.bfl, 1)}</strong>
                    </span>
                  )}
                  {telemetry.barrelAspectRatio != null && (
                    <span className={telemetry.barrelAspectRatio > 2.5 ? 'text-[#d97706]' : ''}>
                      L/D <strong className="text-[var(--st-text)] font-semibold">{fmtCompact(telemetry.barrelAspectRatio, 2)}</strong>
                    </span>
                  )}
                  {dfmTone && (
                    <button
                      type="button"
                      onMouseDown={(e) => e.preventDefault()}
                      onClick={openDfmTab}
                      className="inline-flex items-center gap-1 pl-1.5 border-l border-[var(--st-line)] text-[var(--st-text)] hover:opacity-80 cursor-pointer"
                    >
                      <span className={`status-dot ${dfmTone === 'fail' ? 'dot-fail' : dfmTone === 'warn' ? 'dot-warn' : 'dot-pass'}`} />
                      <span>DFM</span>
                    </button>
                  )}
                </div>
              )}
            </>
          )}
          <AnimatePresence>
            {sharkPhase === 'swimming' && (
              <motion.div
                key="shark-swimming"
                initial={{ opacity: 0, x: -6 }}
                animate={{ opacity: 1, x: 0 }}
                exit={{ opacity: 0, x: -4 }}
                transition={{ duration: 0.18, ease: [0.22, 1, 0.36, 1] }}
                data-testid="shark-status-pill"
                className="pointer-events-none glass-surface rounded-xl px-2.5 py-1 flex items-center gap-2 text-[11px] font-mono-tech text-[var(--st-text)]"
              >
                <span className="status-dot dot-warn animate-pulse" />
                <span>{t('shark.thinking_stage')}</span>
              </motion.div>
            )}
          </AnimatePresence>
          {error && (
            <div className="glass-surface rounded-xl px-2.5 py-1 text-xs text-[#ef4444]" role="alert">
              {error}
            </div>
          )}
        </div>
        <div ref={setScene3dSlotEl} className="w-full">
          {snapshot && activeMode === '2d' && (
            <div className="flex flex-wrap items-center gap-1.5 pointer-events-auto" data-testid="scene-2d-controls">
              <div className="glass-surface rounded-xl p-1 flex items-center gap-0.5">
                <button
                  type="button"
                  data-action="toggle-2d-barrel"
                  aria-pressed={showBarrel2d}
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => setShowBarrel2d((v) => !v)}
                  className={`chip-btn !h-6 !px-2 text-[11px] ${showBarrel2d ? 'is-subtle-active' : ''}`}
                >
                  <Layers size={11} /> {t('layout.barrel_envelope')}
                </button>
              </div>
              {trace.enabled && trace2dFields.length > 0 && (
                <div className="glass-surface rounded-xl p-1 flex items-center gap-0.5" data-testid="scene-2d-field-toggles">
                  {trace2dFields.map((fIdx) => {
                    const active = !hiddenFields2d.has(fIdx);
                    return (
                      <button
                        key={fIdx}
                        type="button"
                        aria-pressed={active}
                        onMouseDown={(e) => e.preventDefault()}
                        onClick={() => toggle2dField(fIdx)}
                        className={`chip-btn !h-6 !px-2 text-[10.5px] font-mono-tech ${active ? 'is-subtle-active' : 'opacity-45'}`}
                      >
                        <span className="w-2 h-2 rounded-full" style={{ background: fieldColor(fIdx, isDark) }} />
                        <span>F{fIdx}</span>
                      </button>
                    );
                  })}
                </div>
              )}
            </div>
          )}
        </div>
        </div>
      )}

      {/* 2D Interactive Surface Hover Readout Pill (parity with 3D viewport) */}
      {snapshot && activeMode === '2d' && hovered2dReadout && (
        <div
          data-testid="scene-2d-hover-readout"
          className="pointer-events-none absolute bottom-16 left-4 z-20 glass-surface rounded-xl px-3 py-1.5 text-[11px] font-mono-tech flex items-center gap-2.5 flex-wrap"
        >
          <span className="font-semibold text-[var(--st-text)]">{hovered2dReadout.title}</span>
          <span className="badge-status badge-info !py-0 !text-[10px]">{hovered2dReadout.material}</span>
          {hovered2dReadout.glassNote && <span className="text-[var(--st-muted)]">{hovered2dReadout.glassNote}</span>}
          <span className="text-[var(--st-muted)] hidden sm:inline">{hovered2dReadout.detail}</span>
          {hovered2dReadout.dfmStatus && (
            <span className="inline-flex items-center gap-1 pl-1.5 border-l border-[var(--st-line)] text-[var(--st-text)]">
              <span className={`status-dot ${hovered2dReadout.dfmStatus === 'critical' ? 'dot-fail' : hovered2dReadout.dfmStatus === 'warn' ? 'dot-warn' : 'dot-pass'}`} />
              <span>DFM{hovered2dReadout.dfmLabel ? ` · ${hovered2dReadout.dfmLabel}` : ''}</span>
            </span>
          )}
        </div>
      )}

      {/* Top-right floating inspector card (or subtle expand button) */}
      <div className="absolute top-3.5 right-4 bottom-4 z-20 pointer-events-none flex flex-col items-end">
        <div className="pointer-events-auto max-h-full flex flex-col">
          <AnimatePresence mode="wait" initial={false}>
            {inspectorOpen ? (
              <motion.div
                key="inspector-open"
                initial={{ opacity: 0, x: 10, scale: 0.985 }}
                animate={{ opacity: 1, x: 0, scale: 1 }}
                exit={{ opacity: 0, x: 10, scale: 0.985 }}
                transition={{ duration: 0.18, ease: [0.22, 1, 0.36, 1] }}
                className="max-h-full flex flex-col"
              >
                <InspectorCard
                  sync={sync}
                  selected={selected}
                  onSelect={onSelect}
                  onCollapse={onToggleInspector}
                  dfm={dfm}
                  loadingDfm={loadingDfm}
                  onReloadDfm={loadDfm}
                  telemetry={telemetry}
                  tabRequest={inspectorTabRequest}
                  onAskAgent={onAskAgent}
                />
              </motion.div>
            ) : (
              <motion.button
                key="inspector-collapsed"
                type="button"
                initial={{ opacity: 0, scale: 0.92 }}
                animate={{ opacity: 1, scale: 1 }}
                exit={{ opacity: 0, scale: 0.92 }}
                transition={{ duration: 0.14, ease: [0.22, 1, 0.36, 1] }}
                onMouseDown={(e) => e.preventDefault()}
                className="glass-surface icon-btn w-9 h-9 rounded-xl"
                title={t('layout.show_inspector')}
                onClick={onToggleInspector}
              >
                <PanelRightOpen size={15} />
              </motion.button>
            )}
          </AnimatePresence>
        </div>
      </div>

      {/* Bottom-center floating studio dock (centered over visible canvas, clear of Inspector & XYZ triad) */}
      <div
        className="absolute bottom-3.5 -translate-x-1/2 z-20 transition-[left] duration-200"
        style={{
          left: inspectorOpen ? 'calc(50% - 138px)' : '50%',
          maxWidth: inspectorOpen ? 'calc(100% - 316px)' : 'calc(100% - 120px)',
        }}
      >
        <div className="glass-surface rounded-2xl px-2 py-1 flex items-center gap-1">
          {chips.length > 0 && (
            <>
              <div className="flex items-center gap-0.5 overflow-x-auto max-w-[340px]">
                {chips.map((surface) => (
                  <button
                    key={surface.index}
                    type="button"
                    onMouseDown={(e) => e.preventDefault()}
                    onClick={() => onSelect(surface.index)}
                    className={`chip-btn ${selected === surface.index ? 'is-active' : ''}`}
                  >
                    {surfaceLabel(surface, last)}
                  </button>
                ))}
              </div>
              <span className="h-4 w-px bg-[var(--st-line)] mx-1" />
            </>
          )}

          {activeMode === '2d' && (
            <>
              <button type="button" className="icon-btn" aria-label="Zoom out" disabled={camera.zoom <= MIN_ZOOM || !model}
                onClick={() => setCamera((c) => zoomCamera(c, c.zoom - 25))}><Minus size={13} /></button>
              <button type="button" className="chip-btn tabular-nums px-1.5" onClick={() => setCamera((c) => zoomCamera(c, 100))}>
                {Math.round(camera.zoom)}%
              </button>
              <button type="button" className="icon-btn" aria-label="Zoom in" disabled={camera.zoom >= MAX_ZOOM || !model}
                onClick={() => setCamera((c) => zoomCamera(c, c.zoom + 25))}><Plus size={13} /></button>
              <button type="button" className="icon-btn" title={t('layout.zoom_reset')} disabled={!model}
                onClick={() => setCamera(homeCamera())}><Focus size={13} /></button>
              <span className="h-4 w-px bg-[var(--st-line)] mx-1" />
            </>
          )}

          <button
            type="button"
            data-action="toggle-lde"
            aria-pressed={ldeOpen}
            onMouseDown={(e) => e.preventDefault()}
            className={`chip-btn ${ldeOpen ? 'is-active' : ''}`}
            onClick={onToggleLde}
          >
            <Table2 size={13} /> {t('layout.lde')}
          </button>
        </div>
      </div>

      {/* Trace modals (fully localized ZH/EN) */}
      {traceModal === 'settings' && settings && model && (
        <Modal title={t('layout.trace_modal_title')} className="trace-settings-dialog" onClose={() => setTraceModal(null)}>
          <h3>{t('layout.trace_fields')}</h3>
          <div className="trace-options">
            {(model.trace_fields || model.fields).filter((f) => !f.ignore && f.is_active !== false).map((f) => (
              <button
                key={f.index}
                type="button"
                className={`chip-btn ${settings.fields.includes(f.index) ? 'is-active' : 'is-subtle-active'}`}
                onClick={() => toggleOption('fields', f.index, 9)}
              >
                F{f.index} · {f.x}, {f.y}
              </button>
            ))}
          </div>
          <h3>{t('layout.trace_waves')}</h3>
          <div className="trace-options">
            {model.wavelengths.map((w) => (
              <button
                key={w.index}
                type="button"
                className={`chip-btn ${settings.wavelengths.includes(w.index) ? 'is-active' : 'is-subtle-active'}`}
                onClick={() => toggleOption('wavelengths', w.index, 3)}
              >
                {w.wavelength_um} μm
              </button>
            ))}
          </div>
          <h3>{t('layout.trace_pupil')}</h3>
          <SurfacePicker
            label={t('layout.trace_pupil')}
            value={settings.pupil_count}
            onChange={(n) => trace.setSettings({ ...settings, pupil_count: n })}
            options={[3, 5, 9].map((v) => ({ value: v, label: t('layout.trace_pupil_rays', { count: v }) }))}
          />
          <button type="button" className="studio-modal-done chip-btn is-active justify-center h-9" onClick={() => setTraceModal(null)}>{t('layout.trace_done')}</button>
        </Modal>
      )}

      {traceModal === 'details' && (
        <Modal title={t('layout.trace_diag_title')} className="trace-details-dialog" onClose={() => setTraceModal(null)}>
          {trace.result ? (
            <>
              <div className="trace-result-counts">
                {[
                  [t('layout.trace_arrived'), trace.result.counts.complete],
                  [t('layout.trace_vignetted'), trace.result.counts.vignetted],
                  [t('layout.trace_errors'), trace.result.counts.error],
                ].map(([l, v]) => (
                  <div key={l}><strong>{v}</strong><span>{l}</span></div>
                ))}
              </div>
              <p className="text-xs text-[var(--st-muted)]">{trace.result.elapsed_ms.toFixed(0)} ms · {t('layout.trace_count', { count: trace.result.counts.total })}</p>
            </>
          ) : (
            <p className="text-xs text-[var(--st-muted)]">{trace.blocked || trace.error || t('layout.trace_off_hint')}</p>
          )}
          {trace.enabled && (
            <button type="button" className="chip-btn is-active h-8 px-3" onClick={trace.retry} disabled={Boolean(trace.blocked)}>
              <RefreshCw size={13} /> {t('layout.trace_rerun')}
            </button>
          )}
          {issues.length > 0 && (
            <div className="trace-diagnostics mt-2">
              {issues.map((issue, i) => <p key={i}>{issue}</p>)}
            </div>
          )}
        </Modal>
      )}
    </div>
  );

  if (!ldeOpen) {
    return <div className="h-full w-full" data-view="layout">{canvasBody}</div>;
  }

  return (
    <div className="h-full w-full" data-view="layout">
      <Group orientation="vertical" className="h-full w-full">
        <Panel defaultSize="68%" minSize="35%">
          {canvasBody}
        </Panel>
        <Separator className="resize-handle-h" />
        <Panel defaultSize="32%" minSize="18%">
          <LensTableTray
            sync={sync}
            selected={selected}
            onSelect={onSelect}
            onClose={onToggleLde}
            dfm={dfm}
            onAskAgent={onAskAgent}
          />
        </Panel>
      </Group>
    </div>
  );
}
