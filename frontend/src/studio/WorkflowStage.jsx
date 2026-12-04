import React, { useEffect, useMemo, useRef, useState } from 'react';
import { AnimatePresence, motion } from 'motion/react';
import {
  ArrowRight,
  Check,
  ChevronDown,
  Copy,
  Eye,
  FileText,
  FolderOpen,
  Layers,
  MessageSquare,
  Plus,
  RefreshCw,
  Sparkles,
} from 'lucide-react';
import { toast } from 'sonner';
import { Modal, spring } from '../ui.jsx';
import { OpticalNodeGlyph } from './OpticalIcons.jsx';
import { useLocale } from './i18n.js';
import {
  isDraftDirty,
  reconcileDraft,
  reconcileReturnedDraft,
  sameContent,
  taskInstruction,
} from '../design-workflow.js';
import { MILESTONE_STAGES, milestonePane } from '../stage-milestones.js';
import { validateMilestoneArtifact } from '../stage-geometry-artifact.js';
import { qualityMetrics, validateQualityArtifact } from '../stage-quality-artifact.js';
import { resolveFocus } from '../workbench-ui.js';
import { SurfacePicker } from '../SurfacePicker.jsx';
import { NativeScene } from '../NativeScene.jsx';
import { homeCamera } from '../workbench-camera.js';
import { createUnsavedChangesGuard, guardNeeded } from '../unsaved-changes.js';
import { taskPane } from '../task-provenance.js';
import {
  cleanStageNote,
  extractMeritTrajectory,
  formatCompactTime,
  formatMeritDelta,
  normalizeTopologyNodes,
  summarizeStageStatusLocalized,
} from './workflow-format.js';

const STAGE_LABELS_ZH = {
  draft: '需求草稿',
  needs_requirements: '待补规格',
  awaiting_agent: '待领取',
  researching: '推演中',
  proposal_review: '待门禁确认',
  changes_requested: '待修改方案',
  confirmed: '已授权仿真',
  handoff: '优化中',
  handoff_failed: '任务失败',
  lease_expired: '租约过期',
};
const STAGE_LABELS_EN = {
  draft: 'Draft',
  needs_requirements: 'Needs Specs',
  awaiting_agent: 'Awaiting Agent',
  researching: 'Researching',
  proposal_review: 'Gate Review',
  changes_requested: 'Revisions Needed',
  confirmed: 'Confirmed',
  handoff: 'Optimizing',
  handoff_failed: 'Failed',
  lease_expired: 'Lease Expired',
};

const STEP_INDEX = {
  draft: 0,
  needs_requirements: 0,
  awaiting_agent: 1,
  researching: 2,
  proposal_review: 3,
  changes_requested: 2,
  confirmed: 4,
  handoff: 4,
  handoff_failed: 4,
  lease_expired: 4,
};

const STEPS_ZH = ['需求', '检索', '推演', '提案', '确认'];
const STEPS_EN = ['Specs', 'Search', 'Design', 'Proposal', 'Gate'];
const TASK_BADGE = {
  pending: ['待领取', 'badge-warn'],
  claimed: ['进行中', 'badge-info'],
  completed: ['已完成', 'badge-pass'],
  failed: ['失败', 'badge-fail'],
  superseded: ['已归档', 'badge-info'],
};
const fmtNum = (v) => {
  if (v === null || v === undefined) return '—';
  const n = Number(v);
  if (!Number.isFinite(n)) return '—';
  return Math.abs(n) < 0.0001 && n !== 0 ? n.toExponential(2) : n.toLocaleString(undefined, { maximumSignificantDigits: 4 });
};
const fmtStrehl = (v) => (v == null || !Number.isFinite(Number(v)) ? '—' : Number(v) < 0.001 ? '< 0.001' : Number(v).toFixed(3));
const newId = () => crypto.randomUUID();

const STAGE_NAMES_EN = [
  'Base Curvatures',
  'Thickness & Bounds',
  'Wavefront & Glass',
  'Deep Opt & Tolerance',
];

function MeritConvergenceRibbon({ stages, locale, onSelectStagePoint = null }) {
  const isEn = locale === 'en';
  const traj = useMemo(() => extractMeritTrajectory(stages), [stages]);
  if (!traj || traj.points.length < 2) return null;

  const overallDelta = formatMeritDelta(traj.totalReductionPct, locale);
  const vals = [traj.start, ...traj.points.map((p) => p.after)];
  const logs = vals.map((v) => Math.log10(Math.max(v, 1e-8)));
  const minL = Math.min(...logs);
  const maxL = Math.max(...logs);
  const spanL = Math.max(maxL - minL, 0.2);

  const W = 520;
  const H = 78;
  const padX = 28;
  const padY = 14;
  const coords = vals.map((val, i) => {
    const x = padX + (i / (vals.length - 1)) * (W - padX * 2);
    const norm = (logs[i] - minL) / spanL;
    const y = H - padY - norm * (H - padY * 2);
    return { x, y, val, label: i === 0 ? 'Init' : `S${i}`, point: i > 0 ? traj.points[i - 1] : null };
  });
  const linePath = coords.map((p, i) => `${i === 0 ? 'M' : 'L'}${p.x.toFixed(1)} ${p.y.toFixed(1)}`).join(' ');
  const areaPath = `${linePath} L${coords.at(-1).x.toFixed(1)} ${(H - padY).toFixed(1)} L${coords[0].x.toFixed(1)} ${(H - padY).toFixed(1)} Z`;

  return (
    <div className="instrument-sheet p-4 space-y-2.5" data-testid="workflow-convergence-ribbon">
      <div className="flex items-center justify-between flex-wrap gap-2">
        <div className="flex items-center gap-2 text-xs flex-wrap">
          <span className="font-semibold">{isEn ? 'Merit Function Convergence (log MF)' : '评价函数收敛趋势 (log MF)'}</span>
          <span className="font-mono-tech text-[11px] text-[var(--st-muted)]">
            {fmtNum(traj.start)} → {fmtNum(traj.end)}
          </span>
          {onSelectStagePoint && (
            <span className="text-[10.5px] text-[var(--st-muted)] hidden sm:inline">
              · {isEn ? 'Click node for snapshot' : '点击节点查看归档快照'}
            </span>
          )}
        </div>
        <span data-testid="workflow-convergence-badge" className={`badge-status ${overallDelta.badgeClass} font-mono-tech`}>
          {overallDelta.text}
        </span>
      </div>
      <div className="grid grid-cols-1 md:grid-cols-[1fr_auto] items-center gap-4">
        <svg viewBox={`0 0 ${W} ${H}`} className="w-full h-[80px] overflow-visible">
          <defs>
            <linearGradient id="mf-area-grad" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="var(--st-text)" stopOpacity="0.14" />
              <stop offset="100%" stopColor="var(--st-text)" stopOpacity="0.0" />
            </linearGradient>
          </defs>
          <path d={areaPath} fill="url(#mf-area-grad)" />
          <path d={linePath} fill="none" stroke="var(--st-text)" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" />
          {coords.map((p, i) => {
            const clickable = Boolean(p.point && onSelectStagePoint);
            return (
              <g
                key={i}
                className={clickable ? 'cursor-pointer' : ''}
                onClick={() => clickable && onSelectStagePoint(p.point)}
              >
                {clickable && <circle cx={p.x} cy={p.y} r="10" fill="transparent" />}
                <circle
                  cx={p.x}
                  cy={p.y}
                  r={clickable ? '4.0' : '3.2'}
                  fill="var(--st-panel)"
                  stroke={p.point && p.point.dropPct < 0 ? '#ef4444' : 'var(--st-text)'}
                  strokeWidth="1.7"
                />
                <text x={p.x} y={H - 1} textAnchor="middle" fontSize="9.5" fill="var(--st-muted)" style={{ fontFamily: 'var(--font-mono)' }}>
                  {p.label}
                </text>
              </g>
            );
          })}
        </svg>
        <div className="flex items-center gap-2 flex-wrap">
          {traj.points.map((pt) => {
            const stDelta = formatMeritDelta(pt.dropPct, locale);
            return (
              <button
                key={pt.stageId}
                type="button"
                data-convergence-stage={pt.stageId}
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => onSelectStagePoint?.(pt)}
                className="px-2.5 py-1.5 rounded-xl bg-[var(--st-soft)] hover:bg-[var(--st-tint)] border border-[var(--st-line)] text-left text-[11px] font-mono-tech transition-colors cursor-pointer"
                title={isEn ? `Inspect ${pt.stageLabel} snapshot` : `查看 ${pt.stageLabel} 归档快照`}
              >
                <div className="flex items-center justify-between gap-2 text-[10px]">
                  <span className="text-[var(--st-muted)]">0{pt.index}</span>
                  <span className={stDelta.direction === 'up' ? 'text-[#ef4444]' : stDelta.direction === 'down' ? 'text-[#10b981]' : 'text-[var(--st-muted)]'}>
                    {stDelta.compact}
                  </span>
                </div>
                <div className="font-semibold mt-0.5">{fmtNum(pt.after)}</div>
              </button>
            );
          })}
        </div>
      </div>
    </div>
  );
}

function OpticalTopologyRibbon({ diagram }) {
  const { locale } = useLocale();
  const nodes = useMemo(() => normalizeTopologyNodes(diagram), [diagram]);
  if (!nodes.length) return null;
  return (
    <div className="p-5 rounded-2xl bg-[var(--st-panel)] border border-[var(--st-line)] space-y-3">
      <div className="text-[13px] font-semibold text-[var(--st-muted)]">{locale === 'en' ? 'Optical Topology' : '系统结构拓扑'}</div>
      <div className="flex items-center gap-2.5 overflow-x-auto pb-1">
        {nodes.map((node, idx) => (
          <React.Fragment key={`${idx}-${node.kind}`}>
            <div
              style={{ '--stagger': idx }}
              className={`stagger-item card-hover-surface px-3.5 py-2.5 rounded-xl border flex-shrink-0 ${
                node.kind === 'stop'
                  ? 'bg-[var(--st-accent-soft)] border-[var(--st-line)]'
                  : 'bg-[var(--st-soft)] border-[var(--st-line)]'
              }`}
            >
              <div className="text-sm font-medium text-[var(--st-text)] whitespace-nowrap">{node.title}</div>
              {node.subtitle && (
                <div className="text-xs text-[var(--st-muted)] mt-0.5 whitespace-nowrap">{node.subtitle}</div>
              )}
            </div>
            {idx < nodes.length - 1 && (
              <ArrowRight size={14} className="text-[var(--st-muted)] flex-shrink-0 opacity-60" />
            )}
          </React.Fragment>
        ))}
      </div>
    </div>
  );
}

function ArtifactInspectionModal({ modal, onClose, locale = 'zh' }) {
  const isEn = locale === 'en';
  const [cam, setCam] = useState(homeCamera);
  const [sel, setSel] = useState(null);
  if (!modal) return null;

  const isGeo = modal.kind === 'geometry';
  const title = isGeo
    ? `${isEn ? 'Stage Geometry Snapshot' : '阶段几何快照'} · ${modal.stageLabel}`
    : `${isEn ? 'Stage Quality Snapshot' : '阶段像质快照'} · ${modal.stageLabel}`;

  return (
    <Modal title={title} className="workflow-artifact-modal" onClose={onClose}>
      {modal.loading ? (
        <div className="py-12 text-center text-sm text-[var(--st-muted)]">{isEn ? 'Loading archived snapshot…' : '正在加载归档数据…'}</div>
      ) : modal.error ? (
        <div className="p-4 rounded-xl bg-[var(--st-soft)] text-sm text-[#ef4444]" role="alert">{modal.error}</div>
      ) : isGeo && modal.data ? (
        (() => {
          const snap = modal.data.payload.snapshot;
          const layout = snap.display_layout || snap.layout;
          const surf = snap.model?.surfaces?.find((s) => s.index === sel);
          return (
            <div className="space-y-3" data-workflow-modal="geometry">
              <div className="flex items-center justify-between gap-4 text-[13px] text-[var(--st-muted)]">
                <span>{snap.model?.name || (isEn ? 'Archived Model' : '归档模型')} · r{modal.data.artifact.source.model_revision}</span>
                <span>{snap.model?.surfaces?.length || 0} {isEn ? 'surfaces' : '面'} · {snap.model?.units || 'mm'}</span>
              </div>
              <div className="relative h-[260px] w-full rounded-xl border border-[var(--st-line)] canvas-dot-grid canvas-stage overflow-hidden">
                <NativeScene layout={layout} trace={null} selected={sel} onSelect={setSel} camera={cam} onCameraChange={setCam} />
              </div>
              {surf && (
                <div className="px-3.5 py-2 rounded-xl bg-[var(--st-soft)] text-[13px] flex items-center justify-between tabular-nums">
                  <span className="font-medium">S{surf.index}</span>
                  <span>R {surf.radius === 'Infinity' ? '∞' : fmtNum(surf.radius)} · T {fmtNum(surf.thickness)} · {surf.material || 'AIR'}</span>
                </div>
              )}
            </div>
          );
        })()
      ) : !isGeo && modal.data ? (
        (() => {
          const payload = modal.data.payload;
          const metrics = qualityMetrics(payload);
          return (
            <div className="space-y-4" data-workflow-modal="quality">
              <div className="grid grid-cols-3 gap-2.5">
                {[
                  [isEn ? 'Wavefront RMS' : '波前 RMS', `${fmtNum(metrics.worstWavefrontRms)} λ`],
                  ['MTF@30', fmtNum(metrics.minMtf30)],
                  [isEn ? 'Max Distortion' : '最大畸变', `${fmtNum(metrics.maxDistortion)}%`],
                ].map(([lbl, val]) => (
                  <div key={lbl} className="p-3 rounded-xl bg-[var(--st-soft)] border border-[var(--st-line)]">
                    <div className="text-xs text-[var(--st-muted)]">{lbl}</div>
                    <div className="text-base font-semibold mt-0.5 tabular-nums">{val}</div>
                  </div>
                ))}
              </div>
              <table className="lde-table">
                <thead>
                  <tr>
                    <th>{isEn ? 'Field' : '视场'}</th>
                    <th>{isEn ? 'Wavefront RMS (λ)' : '波前 RMS (λ)'}</th>
                    <th>Strehl</th>
                    <th>MTF@30</th>
                    <th>{isEn ? 'Spot RMS (μm)' : '点列 RMS (μm)'}</th>
                  </tr>
                </thead>
                <tbody>
                  {metrics.fields.map((f) => {
                    const row = metrics.perField[f];
                    return (
                      <tr key={f}>
                        <td className="font-medium">F{f}</td>
                        <td>{fmtNum(row.wavefrontRms)}</td>
                        <td>{fmtStrehl(row.strehl)}</td>
                        <td>{fmtNum(row.mtf30)}</td>
                        <td>{fmtNum(row.spotRms)}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          );
        })()
      ) : null}
    </Modal>
  );
}

export default function WorkflowStage({ flow, sync, selected, focusRequest, onFocusReport, onOpenAgentWithPrompt }) {
  const { locale, t } = useLocale();
  const isEn = locale === 'en';
  const stageLabels = isEn ? STAGE_LABELS_EN : STAGE_LABELS_ZH;
  const stepsList = isEn ? STEPS_EN : STEPS_ZH;
  const { view: v, busy, error } = flow;
  const unsavedGuard = useRef(null);
  const observedProject = useRef(null);
  if (!unsavedGuard.current) unsavedGuard.current = createUnsavedChangesGuard();

  const [saving, setSaving] = useState(false);
  const [editor, setEditor] = useState({ base: null, draft: null });
  const { base, draft } = editor;
  const setDraft = (update) =>
    setEditor((current) => ({
      ...current,
      draft: typeof update === 'function' ? update(current.draft) : update,
    }));

  const [tab, setTab] = useState('requirements');
  const [modal, setModal] = useState(null);
  const [artifactModal, setArtifactModal] = useState(null);
  const [project, setProject] = useState('');
  const [create, setCreate] = useState(true);
  const [message, setMessage] = useState('');
  const [copiedId, setCopiedId] = useState('');
  const [localError, setLocalError] = useState('');
  const [requestId, setRequestId] = useState(newId);
  const [review, setReview] = useState(null);
  const [stageFocus, setStageFocus] = useState(null);
  const handledFocus = useRef(null);

  useEffect(() => {
    if (focusRequest?.page !== 'workflow' || handledFocus.current === focusRequest.id) return;
    handledFocus.current = focusRequest.id;
    const { id, focus } = focusRequest;
    setTab(focus.tab === 'proposal' ? 'proposal' : focus.tab === 'milestones' || focus.tab === 'tasks' ? 'milestones' : 'requirements');
    if (!focus.stage) {
      const result = resolveFocus('workflow', focus);
      onFocusReport?.(id, result.actual, result.reason);
      return;
    }
    let tries = 0;
    let timer = null;
    const find = () => {
      const card = document.querySelector(`[data-milestone-stage="${focus.stage}"]`);
      if (card && card.offsetParent !== null) {
        card.scrollIntoView({ block: 'center', behavior: 'smooth' });
        setStageFocus(focus.stage);
        setTimeout(() => setStageFocus(null), 2600);
      } else if (tries++ < 40) {
        timer = setTimeout(find, 50);
        return;
      }
      const result = resolveFocus('workflow', focus, { stageAvailable: Boolean(card && card.offsetParent !== null) });
      onFocusReport?.(id, result.actual, result.reason);
    };
    timer = setTimeout(find, 0);
    return () => clearTimeout(timer);
  }, [focusRequest]);

  useEffect(() => {
    if (!v) return;
    setEditor((current) => reconcileDraft(current.base, current.draft, v, flow.saved));
    if (observedProject.current !== v.project_name) {
      observedProject.current = v.project_name;
      setLocalError('');
      setModal(null);
      setArtifactModal(null);
      if (v.stage === 'proposal_review') setTab('proposal');
      else if (v.stage === 'confirmed' || v.stage === 'handoff') setTab('milestones');
      else setTab('requirements');
    }
  }, [v, flow.saved]);

  const dirty = isDraftDirty(base, draft);
  const projectChanged = Boolean(v && base && base.project !== v.project_name);
  const conflict = Boolean(v && base && draft) && (
    projectChanged || base.revision !== v.draft.revision || (dirty && (
      base.review?.service_instance_id !== v.service_instance_id || !sameContent(base.review?.context, v.context)
    ))
  );

  useEffect(() => {
    if (!unsavedGuard.current) return undefined;
    unsavedGuard.current.update(guardNeeded({ dirty, saving }));
    return () => unsavedGuard.current?.dispose();
  }, [dirty, saving]);

  if (!sync.canCollaborate) {
    return (
      <div className="h-full flex items-center justify-center text-sm text-[var(--st-muted)]" data-view="workflow">
        当前模式未启用工程协作流程
      </div>
    );
  }

  const perform = async (action, payload = {}, name, expected = null) => {
    setLocalError('');
    try {
      return await flow.act(action, payload, name, expected);
    } catch (e) {
      setLocalError(e.message);
      return null;
    }
  };

  if (!v || !draft || (projectChanged && !dirty)) {
    return (
      <div className="h-full flex flex-col items-center justify-center gap-3 text-sm text-[var(--st-muted)]" data-view="workflow">
        <p role="status">{error || '正在连接工程流程…'}</p>
        <button type="button" className="chip-btn is-subtle-active" onClick={flow.refresh}>重新连接</button>
      </div>
    );
  }

  if (projectChanged) {
    return (
      <div className="h-full overflow-y-auto px-6 py-8" data-view="workflow">
        <div className="max-w-[680px] mx-auto p-6 rounded-2xl bg-[var(--st-panel)] border border-[var(--st-line)] space-y-4 text-sm">
          <div className="flex items-center justify-between">
            <h2 className="text-base font-semibold">活动工程已切换</h2>
            <span className="badge-status badge-warn">未保存草稿</span>
          </div>
          <p className="text-[var(--st-muted)]">{base.project} 有未保存编辑，当前工程为 {v.project_name}。</p>
          {(error || localError) && <p className="text-[#ef4444]" role="alert">{error || localError}</p>}
          <div className="flex items-center gap-2">
            <button
              type="button"
              className="chip-btn is-active h-9 px-4"
              disabled={busy}
              onClick={async () => {
                const next = await perform('select', {}, base.project, v);
                if (next) setEditor((cur) => reconcileReturnedDraft(cur, next));
              }}
            >
              返回原工程
            </button>
            <button
              type="button"
              className="chip-btn is-subtle-active h-9 px-4"
              disabled={busy}
              onClick={() => { setLocalError(''); setEditor(reconcileDraft(null, null, v)); }}
            >
              载入新工程
            </button>
          </div>
        </div>
      </div>
    );
  }

  const template = v.templates[draft.system_type];
  const p = v.proposal;
  const audit = v.draft.audit;
  const staleAudit = dirty || audit?.revision !== v.draft.revision;
  const issue = error || localError;
  const currentStep = STEP_INDEX[v.stage] ?? 0;
  const milestones = milestonePane(flow, sync);
  const tasksPane = taskPane(flow, sync);
  const scope = { service_instance_id: sync.engine?.service_instance_id, project_name: v.project_name };

  const openStageArtifact = async (kind, stageLabel, reference) => {
    setArtifactModal({ kind, stageLabel, loading: true, error: '', data: null });
    try {
      if (kind === 'geometry') {
        const env = await sync.api.readMilestoneArtifact(scope, { artifactId: reference.id });
        const validated = await validateMilestoneArtifact(env, scope, reference);
        setArtifactModal({ kind, stageLabel, loading: false, error: '', data: validated });
      } else {
        const env = await sync.api.readMilestoneQualityArtifact(scope, { artifactId: reference.id });
        const validated = await validateQualityArtifact(env, scope, reference);
        setArtifactModal({ kind, stageLabel, loading: false, error: '', data: validated });
      }
    } catch (err) {
      setArtifactModal({ kind, stageLabel, loading: false, error: err.message || '读取归档失败', data: null });
    }
  };

  const change = (key, value, source = 'user') => setDraft((d) => {
    const specs = { ...d.specs };
    const sources = { ...d.sources };
    if (value === '') {
      delete specs[key];
      delete sources[key];
    } else {
      specs[key] = value;
      sources[key] = source;
    }
    return { ...d, specs, sources };
  });

  const fillRecommended = () => {
    let added = 0;
    setDraft((d) => {
      const specs = { ...d.specs };
      const sources = { ...d.sources };
      for (const f of [...template.mandatory, ...template.recommended]) {
        if ((specs[f.key] == null || specs[f.key] === '') && f.recommended_value != null) {
          specs[f.key] = f.recommended_value;
          sources[f.key] = 'recommended';
          added += 1;
        }
      }
      return { ...d, specs, sources };
    });
    toast.success(added > 0 ? `已填充 ${added} 项推荐默认值` : '当前参数已完整');
  };

  const save = async () => {
    if (conflict) {
      setLocalError('需求已在其他位置更新，请刷新后重试。');
      return null;
    }
    if (!dirty) return v;
    setSaving(true);
    try {
      const saved = await perform('save', draft, base.project, base.review);
      if (saved) toast.success('需求草稿已保存');
      return saved;
    } finally {
      setSaving(false);
    }
  };

  const submit = async (kind) => {
    const current = await save();
    if (!current) return;
    const next = await perform(
      'submit',
      {
        kind,
        user_text: kind === 'initial_proposal'
          ? draft.user_prompt || '请检索成熟结构并推演，提交方案供我审阅；暂不授权建模仿真。'
          : message,
        request_id: requestId,
        ...(kind === 'surface_question'
          ? { target: { kind: 'surface', index: review.selected }, expected_model: review.model_reference }
          : {}),
      },
      kind === 'initial_proposal' ? undefined : review.project_name,
      kind === 'initial_proposal' ? null : review,
    );
    if (next) {
      setRequestId(newId());
      if (kind !== 'initial_proposal' || next.draft.audit?.result.is_complete) {
        setModal(null);
        setTab('milestones');
      }
    }
  };

  return (
    <div className="h-full overflow-y-auto px-6 py-6" data-view="workflow">
      <div className="max-w-[980px] mx-auto space-y-5">
        {/* Clean Header */}
        <div className="flex items-center justify-between flex-wrap gap-3">
          <div className="flex items-center gap-2.5 min-w-0">
            <button
              type="button"
              onClick={() => { setProject(''); setModal('project'); }}
              className="chip-btn is-subtle-active !h-9 !px-3.5 text-sm font-medium"
            >
              <FolderOpen size={14} />
              <span className="truncate max-w-[240px]">{v.project_name}</span>
            </button>
            <span className={`badge-status ${p?.user_confirmed_to_simulate ? 'badge-pass' : v.stage === 'proposal_review' ? 'badge-warn' : 'badge-info'}`}>
              {stageLabels[v.stage] || v.stage}
            </span>
          </div>

          <div className="flex items-center gap-2">
            <div className="seg-control">
              {[['requirements', t('workflow.req')], ['proposal', t('workflow.proposal')], ['milestones', t('workflow.milestones')]].map(([id, label]) => (
                <button
                  key={id}
                  type="button"
                  data-workflow-tab={id}
                  onClick={() => setTab(id)}
                  className={`seg-item ${tab === id ? 'is-active' : ''}`}
                >
                  {tab === id && <motion.span className="seg-pill-bg" layoutId="workflow-v2-tab" transition={spring} />}
                  <span>{label}</span>
                </button>
              ))}
            </div>
            {v.model_reference?.model_project === v.project_name && (
              <button
                type="button"
                className="icon-btn !w-9 !h-9"
                title={`S${selected}`}
                disabled={dirty}
                onClick={() => { setMessage(''); setReview({ ...v, selected }); setModal('question'); }}
              >
                <MessageSquare size={15} />
              </button>
            )}
          </div>
        </div>

        {/* Clean 5-Step Progress Rail */}
        <div className="px-5 py-3.5 rounded-2xl bg-[var(--st-panel)] border border-[var(--st-line)] flex items-center justify-between gap-2 overflow-x-auto">
          {stepsList.map((label, idx) => {
            const done = idx < currentStep || (idx === 4 && p?.user_confirmed_to_simulate);
            const active = idx === currentStep && !(idx === 4 && p?.user_confirmed_to_simulate);
            return (
              <React.Fragment key={label}>
                <div className="flex items-center gap-2 text-[13px] whitespace-nowrap">
                  <span className={`w-6 h-6 rounded-full flex items-center justify-center text-xs font-semibold tabular-nums ${
                    done ? 'bg-[#10b981]/15 text-[#10b981]'
                      : active ? 'bg-[var(--st-nav)] text-[var(--st-nav-text)]'
                        : 'bg-[var(--st-soft)] text-[var(--st-muted)]'
                  }`}>
                    {done ? <Check size={12} /> : idx}
                  </span>
                  <span className={active || done ? 'font-medium text-[var(--st-text)]' : 'text-[var(--st-muted)]'}>
                    {label}
                  </span>
                </div>
                {idx < stepsList.length - 1 && <span className="flex-1 min-w-[18px] h-px bg-[var(--st-line)]" />}
              </React.Fragment>
            );
          })}
        </div>

        {issue && (
          <div className="px-4 py-3 rounded-xl bg-[var(--st-soft)] border border-[var(--st-line)] text-[13px] flex items-center justify-between gap-2" role="alert">
            <span>{issue}</span>
            <button type="button" className="chip-btn is-subtle-active" onClick={flow.refresh}>重试</button>
          </div>
        )}

        <AnimatePresence mode="wait" initial={false}>
          <motion.div
            key={tab}
            initial={{ opacity: 0, y: 6 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -4 }}
            transition={{ duration: 0.16, ease: [0.22, 1, 0.36, 1] }}
          >
            {tab === 'requirements' && (
              <div className="p-6 rounded-2xl bg-[var(--st-panel)] border border-[var(--st-line)] space-y-5">
                <div className="flex items-center justify-between flex-wrap gap-3">
                  <div className="flex items-center gap-3">
                    <h2 className="text-[15px] font-semibold">光学规格定义</h2>
                    <SurfacePicker
                      label="设计类型"
                      value={draft.system_type}
                      options={Object.entries(v.templates).map(([value, t]) => ({ value, label: t.name }))}
                      onChange={(value) => {
                        if (value === draft.system_type) return;
                        setDraft({ ...draft, system_type: value, specs: {}, sources: {} });
                      }}
                    />
                  </div>
                  <div className="flex items-center gap-2">
                    <button type="button" className="chip-btn is-subtle-active" onClick={fillRecommended}>
                      <Sparkles size={13} /> 一键填入推荐值
                    </button>
                    <span className="text-xs text-[var(--st-muted)] tabular-nums">
                      {dirty ? '未保存' : `v${v.draft.revision}`}
                    </span>
                  </div>
                </div>

                {conflict && (
                  <div className="p-3.5 rounded-xl bg-[var(--st-soft)] border border-[var(--st-line)] text-[13px] flex items-center justify-between gap-2" role="alert">
                    <span>检测到外部更新</span>
                    <button type="button" className="chip-btn is-active" onClick={() => setEditor(reconcileDraft(null, null, v))}>
                      载入新版
                    </button>
                  </div>
                )}

                <div className="space-y-1.5">
                  <label className="text-[13px] font-medium text-[var(--st-muted)] block">设计目标</label>
                  <textarea
                    rows={2}
                    aria-label="设计目标"
                    value={draft.user_prompt}
                    onChange={(e) => setDraft({ ...draft, user_prompt: e.target.value })}
                    placeholder="简述系统用途、波段与约束条件"
                    className="w-full rounded-xl bg-[var(--st-soft)] border border-[var(--st-line)] px-3.5 py-2.5 text-sm outline-none focus:border-[var(--st-muted)]"
                  />
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3.5">
                  {template.mandatory.map((f) => (
                    <div key={f.key} className="p-3.5 rounded-xl bg-[var(--st-soft)] border border-[var(--st-line)] space-y-2">
                      <div className="flex items-center justify-between gap-2 text-[13px]">
                        <label className="font-medium" htmlFor={`req-${f.key}`}>{f.name}</label>
                        {f.recommended_value != null && !draft.specs[f.key] && (
                          <button
                            type="button"
                            className="text-xs text-[var(--st-muted)] hover:text-[var(--st-text)]"
                            onClick={() => change(f.key, f.recommended_value, 'recommended')}
                          >
                            推荐 {f.recommended_value}
                          </button>
                        )}
                      </div>
                      <input
                        id={`req-${f.key}`}
                        aria-label={f.name}
                        value={draft.specs[f.key] ?? ''}
                        placeholder={f.default || f.unit || ''}
                        onChange={(e) => change(f.key, e.target.value)}
                        className="w-full h-9 rounded-lg bg-[var(--st-panel)] border border-[var(--st-line)] px-3 text-sm outline-none focus:border-[var(--st-muted)]"
                      />
                    </div>
                  ))}
                </div>

                <details className="rounded-xl bg-[var(--st-soft)]/60 border border-[var(--st-line)] px-4 py-3 text-[13px]">
                  <summary className="cursor-pointer font-medium text-[var(--st-muted)] flex items-center justify-between">
                    <span>可选参数与机械约束 ({template.recommended.length})</span>
                    <ChevronDown size={15} />
                  </summary>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3.5 mt-3.5">
                    {template.recommended.map((f) => (
                      <div key={f.key} className="space-y-1.5">
                        <div className="flex items-center justify-between text-xs">
                          <span className="text-[var(--st-muted)]">{f.name}</span>
                          {f.recommended_value != null && !draft.specs[f.key] && (
                            <button type="button" className="text-[var(--st-muted)] hover:text-[var(--st-text)]" onClick={() => change(f.key, f.recommended_value, 'recommended')}>
                              采用 {f.recommended_value}
                            </button>
                          )}
                        </div>
                        <input
                          aria-label={f.name}
                          value={draft.specs[f.key] ?? ''}
                          onChange={(e) => change(f.key, e.target.value)}
                          className="w-full h-9 rounded-lg bg-[var(--st-panel)] border border-[var(--st-line)] px-3 text-sm outline-none"
                        />
                      </div>
                    ))}
                  </div>
                  <div className="mt-3.5 space-y-1.5">
                    <label className="text-xs text-[var(--st-muted)] block">机械 / 工艺约束</label>
                    <textarea
                      rows={2}
                      aria-label="可选约束"
                      value={draft.constraints}
                      onChange={(e) => setDraft({ ...draft, constraints: e.target.value })}
                      className="w-full rounded-lg bg-[var(--st-panel)] border border-[var(--st-line)] px-3 py-2 text-sm outline-none"
                    />
                  </div>
                </details>

                {audit && (
                  <div className="p-3.5 rounded-xl bg-[var(--st-soft)] border border-[var(--st-line)] text-[13px] space-y-1" role="status">
                    <div className="flex items-center gap-2 font-medium">
                      <span className={`status-dot ${staleAudit ? 'dot-muted' : audit.result.is_complete ? 'dot-pass' : 'dot-warn'}`} />
                      <span>{staleAudit ? '已修改，保存后重审' : audit.result.is_complete ? '规格完备' : '待补充必填项'}</span>
                    </div>
                    {!staleAudit && audit.result.missing_mandatory.map((m) => (
                      <div key={m.key} className="text-[var(--st-muted)] pl-3.5">· {m.question}</div>
                    ))}
                  </div>
                )}

                <div className="flex items-center justify-end gap-2 pt-3 border-t border-[var(--st-line)]">
                  <button type="button" className="chip-btn is-subtle-active h-9 px-3.5" disabled={busy || !dirty || conflict} onClick={save}>
                    保存
                  </button>
                  <button
                    type="button"
                    className="chip-btn is-subtle-active h-9 px-3.5"
                    disabled={busy || conflict}
                    onClick={async () => { if (await save()) await perform('audit'); }}
                  >
                    检查完整度
                  </button>
                  <button
                    type="button"
                    className="chip-btn is-active h-9 px-4"
                    disabled={busy || conflict}
                    onClick={() => submit('initial_proposal')}
                  >
                    提交生成方案 <ArrowRight size={14} />
                  </button>
                </div>
              </div>
            )}

            {tab === 'proposal' && (
              !p ? (
                <div className="py-16 rounded-2xl bg-[var(--st-panel)] border border-[var(--st-line)] flex flex-col items-center gap-2 text-sm text-[var(--st-muted)]">
                  <FileText size={26} />
                  <p>Agent 尚未提交方案</p>
                </div>
              ) : (
                <div className="space-y-4">
                  {/* Gate Card */}
                  <div className="p-5 rounded-2xl bg-[var(--st-panel)] border border-[var(--st-line)] flex items-center justify-between flex-wrap gap-3">
                    <div className="space-y-1">
                      <div className="text-base font-semibold flex items-center gap-2.5">
                        <span>设计提案 v{p.proposal_revision ?? '—'}</span>
                        <span className={`badge-status ${p.user_confirmed_to_simulate ? 'badge-pass' : 'badge-warn'}`}>
                          {p.user_confirmed_to_simulate ? '已解锁仿真' : v.proposal_bound ? '待门禁确认' : '旧版'}
                        </span>
                      </div>
                      <p className="text-sm text-[var(--st-muted)]">{p.topology || '未标注光路拓扑'}</p>
                    </div>
                    <div className="flex items-center gap-2 flex-wrap">
                      {onOpenAgentWithPrompt && (
                        <button
                          type="button"
                          className="chip-btn is-subtle-active h-9 px-3.5"
                          onClick={() => onOpenAgentWithPrompt(`请结合当前工程 ${v.project_name} 的方案 v${p.proposal_revision ?? ''}，评估其像差平衡策略与主要公差风险。`)}
                        >
                          <MessageSquare size={13} /> 与 Agent 讨论
                        </button>
                      )}
                      <button
                        type="button"
                        className="chip-btn is-subtle-active h-9 px-3.5"
                        disabled={busy || !v.proposal_bound || dirty}
                        onClick={() => { setMessage(''); setReview(v); setModal('revision'); }}
                      >
                        退回修改
                      </button>
                      <button
                        type="button"
                        className="chip-btn is-active h-9 px-4"
                        disabled={busy || !v.proposal_bound || dirty || p.user_confirmed_to_simulate || v.stage === 'changes_requested'}
                        onClick={() => { setReview(v); setModal('confirm'); }}
                      >
                        <Check size={14} /> {p.user_confirmed_to_simulate ? '已授权仿真' : '确认并解锁仿真'}
                      </button>
                    </div>
                  </div>

                  <OpticalTopologyRibbon diagram={p.structure_diagram} />

                  <div className="grid grid-cols-1 md:grid-cols-2 gap-3.5">
                    {[
                      ['初始结构来源', p.initial_structure_source],
                      ['高斯推演与像差', p.optical_theory_analysis],
                      ['玻璃选型依据', p.glass_selection_rationale],
                      ['评价函数策略', p.merit_function_strategy],
                      ['机械与空气隙预算', [p.mechanical_constraints, p.internal_air_spacing_budget].filter(Boolean).join(' · ')],
                      ['公差与风险评估', p.risks],
                    ].map(([title, body]) => (
                      <div key={title} className="p-5 rounded-2xl bg-[var(--st-panel)] border border-[var(--st-line)] space-y-2">
                        <div className="text-[15px] font-semibold">{title}</div>
                        <p className="text-sm text-[var(--st-muted)] leading-relaxed">{body || '—'}</p>
                      </div>
                    ))}
                  </div>
                </div>
              )
            )}

            {tab === 'milestones' && (
              <div className="space-y-4">
                {milestones.status !== 'ready' ? (
                  <div className="py-16 rounded-2xl bg-[var(--st-panel)] border border-[var(--st-line)] text-center text-sm text-[var(--st-muted)]">
                    {isEn
                      ? 'Optimization stages have not started yet. Confirm the proposal gate to track 4-stage convergence here.'
                      : '优化阶段尚未启动，完成方案门禁确认后将在此跟踪四阶段收敛进程。'}
                  </div>
                ) : (
                  <>
                  <MeritConvergenceRibbon
                    stages={milestones.stages}
                    locale={locale}
                    onSelectStagePoint={(pt) => {
                      const card = document.querySelector(`[data-milestone-stage="${pt.stageId}"]`);
                      if (card) {
                        card.scrollIntoView({ block: 'center', behavior: 'smooth' });
                        setStageFocus(pt.stageId);
                        setTimeout(() => setStageFocus(null), 2200);
                      }
                      if (pt.qualityArtifact) {
                        openStageArtifact('quality', pt.stageLabel, pt.qualityArtifact);
                      } else if (pt.geometryArtifact) {
                        openStageArtifact('geometry', pt.stageLabel, pt.geometryArtifact);
                      }
                    }}
                  />
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                    {milestones.stages.map((stage, idx) => {
                      const latest = stage.attempts[0];
                      const summary = summarizeStageStatusLocalized(stage, locale);
                      const note = cleanStageNote(latest?.note);
                      const qualityVerdict = latest?.quality_artifact?.analysis?.overall;
                      const when = formatCompactTime(latest?.reported_at || latest?.started_at);
                      const isFocused = stageFocus === stage.id;
                      const badgeCls = summary.tone === 'pass' ? 'badge-pass'
                        : summary.tone === 'warn' ? 'badge-warn'
                          : summary.tone === 'fail' ? 'badge-fail' : 'badge-info';

                      return (
                        <article
                          key={stage.id}
                          data-milestone-stage={stage.id}
                          style={{ '--stagger': idx }}
                          className={`stagger-item card-hover-surface p-5 rounded-2xl bg-[var(--st-panel)] border flex flex-col justify-between gap-4 transition-shadow ${
                            isFocused ? 'border-[var(--st-accent)] ring-2 ring-[var(--st-accent)]/20' : 'border-[var(--st-line)]'
                          }`}
                        >
                          <div className="space-y-2.5">
                            <div className="flex items-center justify-between gap-2">
                              <div className="flex items-center gap-2.5 min-w-0">
                                <span className="w-6 h-6 rounded-lg bg-[var(--st-soft)] border border-[var(--st-line)] text-xs font-semibold font-mono-tech flex items-center justify-center flex-shrink-0">
                                  0{idx + 1}
                                </span>
                                <OpticalNodeGlyph id={stage.id === 'requirements' ? 'requirements' : stage.id === 'proposal' ? 'proposal' : 'milestones'} size={14} className="text-[var(--st-muted)] flex-shrink-0" />
                                <h3 className="text-[15px] font-semibold truncate">
                                  {isEn ? (STAGE_NAMES_EN[idx] || stage.label) : (MILESTONE_STAGES[idx]?.label || stage.label)}
                                </h3>
                              </div>
                              <span className={`badge-status flex-shrink-0 ${badgeCls}`}>{summary.label}</span>
                            </div>

                            <p className="text-sm text-[var(--st-text)]/85 leading-relaxed">
                              {note || (isEn ? 'Awaiting execution…' : '等待执行…')}
                            </p>
                          </div>

                          <div className="pt-3 border-t border-[var(--st-line)] flex items-center justify-between gap-2 flex-wrap">
                            <div className="flex items-center gap-2 text-xs text-[var(--st-muted)] tabular-nums">
                              {qualityVerdict && (
                                <span className={`badge-status ${
                                  qualityVerdict === 'PASS' ? 'badge-pass'
                                    : qualityVerdict === 'WARN' ? 'badge-warn'
                                      : qualityVerdict === 'FAIL' ? 'badge-fail' : 'badge-info'
                                }`}>
                                  {isEn ? 'Quality' : '像质'} {qualityVerdict}
                                </span>
                              )}
                              {when && <span>{when}</span>}
                            </div>

                            {(latest?.geometry_artifact || latest?.quality_artifact) && (
                              <div className="flex items-center gap-1.5">
                                {latest.geometry_artifact && (
                                  <button
                                    type="button"
                                    data-stage-artifact="geometry"
                                    onMouseDown={(e) => e.preventDefault()}
                                    onClick={() => openStageArtifact('geometry', stage.label, latest.geometry_artifact)}
                                    className="chip-btn is-subtle-active"
                                  >
                                    <Layers size={12} /> {isEn ? 'Geometry' : '几何'}
                                  </button>
                                )}
                                {latest.quality_artifact && (
                                  <button
                                    type="button"
                                    data-stage-artifact="quality"
                                    onMouseDown={(e) => e.preventDefault()}
                                    onClick={() => openStageArtifact('quality', stage.label, latest.quality_artifact)}
                                    className="chip-btn is-subtle-active"
                                  >
                                    <Eye size={12} /> {isEn ? 'Quality' : '像质'}
                                  </button>
                                )}
                              </div>
                            )}
                          </div>
                        </article>
                      );
                    })}
                  </div>
                  </>
                )}

                {tasksPane.status === 'ready' && tasksPane.tasks?.length > 0 && (
                  <details className="p-4 rounded-2xl bg-[var(--st-panel)] border border-[var(--st-line)]">
                    <summary className="cursor-pointer text-[13px] font-medium text-[var(--st-muted)] flex items-center justify-between">
                      <span>交接任务队列 ({tasksPane.tasks.length})</span>
                      <ChevronDown size={15} />
                    </summary>
                    <div className="mt-3 space-y-2">
                      {tasksPane.tasks.map((t) => {
                        const [label, cls] = TASK_BADGE[t.status] || [t.status, 'badge-info'];
                        return (
                          <div key={t.request_id} className="px-3.5 py-2.5 rounded-xl bg-[var(--st-soft)] flex items-center justify-between gap-3 text-[13px]">
                            <span className="truncate">{t.user_text}</span>
                            <div className="flex items-center gap-2 flex-shrink-0">
                              <span className={`badge-status ${cls}`}>{label}</span>
                              <button
                                type="button"
                                className="icon-btn"
                                title="复制任务指令"
                                onClick={async () => {
                                  try {
                                    await navigator.clipboard.writeText(taskInstruction(t, v.project_name));
                                    setCopiedId(t.request_id);
                                    toast.success('已复制任务指令');
                                    setTimeout(() => setCopiedId(''), 1400);
                                  } catch { /* ignore */ }
                                }}
                              >
                                {copiedId === t.request_id ? <Check size={13} /> : <Copy size={13} />}
                              </button>
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  </details>
                )}
              </div>
            )}
          </motion.div>
        </AnimatePresence>
      </div>

      <ArtifactInspectionModal modal={artifactModal} onClose={() => setArtifactModal(null)} locale={locale} />

      {modal === 'project' && (
        <Modal className="workflow-dialog" title="切换或新建工程" onClose={() => setModal(null)}>
          {issue && <p role="alert">{issue}</p>}
          <div className="workflow-picker-field">
            <span>已有工程</span>
            <SurfacePicker
              label="已有工程"
              value={create ? '' : project}
              options={[{ value: '', label: '请选择' }, ...v.projects.map((item) => ({ value: item.project_name, label: item.project_name }))]}
              onChange={(value) => { if (value !== (create ? '' : project)) { setProject(value); setCreate(false); } }}
            />
          </div>
          <label>
            新建工程名称
            <input aria-label="新工程名称" value={create ? project : ''} onChange={(e) => { setProject(e.target.value); setCreate(true); }} placeholder="例如：double_gauss_50mm" />
          </label>
          <button
            type="button"
            className="chip-btn is-active justify-center h-9"
            disabled={!project || busy || dirty}
            onClick={async () => { if (await perform('select', { create }, project)) setModal(null); }}
          >
            <Plus size={14} /> {create ? '创建并切换' : '切换工程'}
          </button>
        </Modal>
      )}

      {(modal === 'revision' || modal === 'question') && (
        <Modal className="workflow-dialog" title={modal === 'question' ? `向 Agent 提问 · S${review.selected}` : '退回修改方案'} onClose={() => setModal(null)}>
          {issue && <p role="alert">{issue}</p>}
          <textarea aria-label="任务内容" value={message} onChange={(e) => setMessage(e.target.value)} placeholder="描述需要调整的结构或疑问…" />
          <button type="button" className="chip-btn is-active justify-center h-9" disabled={busy || !message.trim()} onClick={() => submit(modal === 'question' ? 'surface_question' : 'proposal_revision')}>
            提交给 Agent
          </button>
        </Modal>
      )}

      {modal === 'confirm' && (
        <Modal className="workflow-dialog" title="确认方案门禁" onClose={() => setModal(null)}>
          <p className="text-sm text-[var(--st-muted)]">
            确认提案 v{review.proposal?.proposal_revision}（需求 v{review.draft.revision}），解锁 Zemax 建模与仿真权限。
          </p>
          {issue && <p role="alert">{issue}</p>}
          <button
            type="button"
            className="chip-btn is-active justify-center h-9"
            disabled={busy}
            onClick={async () => {
              const next = await perform('confirm', { request_id: requestId }, review.project_name, review);
              if (next) {
                setModal(null);
                setTab('milestones');
                setRequestId(newId());
              }
            }}
          >
            <Check size={14} /> 确认并解锁仿真
          </button>
        </Modal>
      )}
    </div>
  );
}
