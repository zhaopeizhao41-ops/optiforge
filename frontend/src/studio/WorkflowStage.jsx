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
  RotateCcw,
  Send,
  X,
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
  needs_requirements: '待补边界',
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

const STEPS_ZH = ['需求', '检索', '推演', '提案', '门禁'];
const STEPS_EN = ['Specs', 'Search', 'Design', 'Proposal', 'Gate'];
const TASK_BADGE_ZH = {
  pending: ['待领取', 'badge-warn'],
  claimed: ['进行中', 'badge-info'],
  completed: ['已完成', 'badge-pass'],
  failed: ['失败', 'badge-fail'],
  superseded: ['已归档', 'badge-info'],
};
const TASK_BADGE_EN = {
  pending: ['Pending', 'badge-warn'],
  claimed: ['Claimed', 'badge-info'],
  completed: ['Done', 'badge-pass'],
  failed: ['Failed', 'badge-fail'],
  superseded: ['Archived', 'badge-info'],
};

const LEGACY_KEY_LABELS_ZH = {
  efl_mm: '有效焦距 (EFL)',
  f_number: '工作光圈 (F/#)',
  fov_or_sensor: '视场角 / 靶面尺寸',
  wavelength_range: '工作波段',
  wavelength_nm: '中心波长 (nm)',
  pixel_pitch_um: '像元尺寸 (μm)',
  max_total_track_mm: '最大总长 (TOTR)',
  min_back_focal_length_mm: '最小后截距 (BFL)',
  operating_temperature_c: '工作温度范围',
  scan_angle_deg: '扫描光学半角',
  beam_diameter_mm: '入瞳 / 光束直径',
  telecentricity_required: '远心度要求',
  working_distance_mm: '工作距离 (WD)',
  galvo_distance_mm: '振镜至首面距离',
  magnification: '放大倍率',
  numerical_aperture_na: '数值孔径 (NA)',
  immersion_medium: '工作介质',
  coverslip_thickness_mm: '盖玻片厚度',
  tube_lens_focal_length_mm: '配套筒镜焦距',
  clear_aperture_mm: '有效通光口径',
  field_number_fn_mm: '视场数 (FN)',
  pupil_distance_mm: '入瞳 / 出瞳距离',
};

const QUICK_SUGGESTED_KEYS_ZH = [
  ['工作波段', '例如 400–700 nm / 830 nm / 3–5 μm'],
  ['焦距 / 倍率', '例如 EFL 50 mm / 放大比 1:4 / 20X'],
  ['孔径条件', '例如 F/2.8 / NA 0.25 / 入瞳 12 mm'],
  ['视场 / 靶面', '例如 全视场 24° / 像面直径 11 mm'],
  ['包络 / 工作距', '例如 TOTR ≤ 90 mm, WD ≥ 25 mm'],
];
const QUICK_SUGGESTED_KEYS_EN = [
  ['Wavelength Band', 'e.g. 400–700 nm / 830 nm / 3–5 μm'],
  ['EFL / Magnification', 'e.g. EFL 50 mm / 1:4 relay / 20X'],
  ['Aperture (F/# · NA)', 'e.g. F/2.8 / NA 0.25 / EPD 12 mm'],
  ['Field / Sensor', 'e.g. Full FOV 24° / 11 mm image circle'],
  ['Envelope / WD', 'e.g. TOTR ≤ 90 mm, WD ≥ 25 mm'],
];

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

function extractReadableSpecSummary(taskItem, fallbackDraft = null) {
  const snap = taskItem?.requirements_snapshot || fallbackDraft || {};
  const goal = String(snap.user_prompt || '').trim();
  const specPairs = Object.entries(snap.specs || {})
    .filter(([, val]) => val != null && String(val).trim() !== '')
    .map(([k, val]) => `${LEGACY_KEY_LABELS_ZH[k] || k}: ${val}`);
  return { goal, specPairs };
}

function humanTaskSummary(taskItem, isEn = false, fallbackDraft = null) {
  if (!taskItem) return '';
  if (taskItem.kind === 'model_handoff') {
    return isEn ? 'Proposal approved · Run modeling & 4-stage optimization' : '方案已确认 · 启动光学建模与四阶段优化';
  }
  if (taskItem.kind === 'surface_question') {
    const sIdx = taskItem.target?.index ?? '';
    return isEn ? `Surface S${sIdx}: ${taskItem.user_text}` : `表面 S${sIdx}：${taskItem.user_text}`;
  }
  if (taskItem.kind === 'proposal_revision') {
    return String(taskItem.user_text || '').trim();
  }
  const { goal, specPairs } = extractReadableSpecSummary(taskItem, fallbackDraft);
  if (goal) return goal;
  if (specPairs.length > 0) return specPairs.slice(0, 4).join(' · ');
  return isEn ? 'Search initial structure & generate optical proposal' : '检索初始结构并生成光学设计方案';
}

function humanTaskChatBubble(taskItem, projectName, isEn = false, fallbackDraft = null) {
  if (!taskItem) return '';
  if (taskItem.kind === 'model_handoff') {
    return isEn
      ? `Approved design proposal for "${projectName}" — please start optical modeling and 4-stage optimization.`
      : `已确认「${projectName}」的设计方案，请开始光学建模与四阶段仿真优化。`;
  }
  if (taskItem.kind === 'proposal_revision') {
    return isEn
      ? `Please revise the design proposal for "${projectName}": ${taskItem.user_text}`
      : `请按以下意见修改「${projectName}」的设计方案：${taskItem.user_text}`;
  }
  if (taskItem.kind === 'surface_question') {
    const sIdx = taskItem.target?.index ?? '';
    return isEn
      ? `Please analyze surface S${sIdx}: ${taskItem.user_text}`
      : `请分析当前模型表面 S${sIdx}：${taskItem.user_text}`;
  }
  const { goal, specPairs } = extractReadableSpecSummary(taskItem, fallbackDraft);
  if (goal && specPairs.length > 0) {
    return isEn
      ? `Generate optical design proposal for "${projectName}": ${goal} (${specPairs.join(', ')}).`
      : `请为工程「${projectName}」检索初始结构并生成光学设计方案：${goal}（${specPairs.join('，')}）。`;
  }
  if (goal) {
    return isEn
      ? `Generate optical design proposal for "${projectName}": ${goal}`
      : `请为工程「${projectName}」检索初始结构并生成光学设计方案：${goal}`;
  }
  if (specPairs.length > 0) {
    return isEn
      ? `Generate optical design proposal for "${projectName}" (${specPairs.join(', ')}).`
      : `请按以下指标为工程「${projectName}」检索初始结构并生成光学设计方案：${specPairs.join('，')}。`;
  }
  return isEn
    ? `Generate optical design proposal for "${projectName}".`
    : `请为工程「${projectName}」检索成熟初始结构并生成光学设计方案。`;
}

function specsToRows(specsObj, systemType) {
  const entries = Object.entries(specsObj || {});
  const mapLegacy = systemType && systemType !== 'custom_optical_system';
  return entries.map(([rawKey, val]) => ({
    id: newId(),
    key: mapLegacy ? (LEGACY_KEY_LABELS_ZH[rawKey] || rawKey) : rawKey,
    value: val == null ? '' : String(val),
    hint: '',
  }));
}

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
  const H = 74;
  const padX = 26;
  const padY = 13;
  const coords = vals.map((val, i) => {
    const x = padX + (i / (vals.length - 1)) * (W - padX * 2);
    const norm = (logs[i] - minL) / spanL;
    const y = H - padY - norm * (H - padY * 2);
    return { x, y, val, label: i === 0 ? 'Init' : `S${i}`, point: i > 0 ? traj.points[i - 1] : null };
  });
  const linePath = coords.map((p, i) => `${i === 0 ? 'M' : 'L'}${p.x.toFixed(1)} ${p.y.toFixed(1)}`).join(' ');
  const areaPath = `${linePath} L${coords.at(-1).x.toFixed(1)} ${(H - padY).toFixed(1)} L${coords[0].x.toFixed(1)} ${(H - padY).toFixed(1)} Z`;

  return (
    <div className="instrument-sheet p-3.5 space-y-2" data-testid="workflow-convergence-ribbon">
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
        <span data-testid="workflow-convergence-badge" className={`badge-status ${overallDelta.badgeClass} font-mono-tech !text-[10.5px]`}>
          {overallDelta.text}
        </span>
      </div>
      <div className="grid grid-cols-1 md:grid-cols-[1fr_auto] items-center gap-3.5">
        <svg viewBox={`0 0 ${W} ${H}`} className="w-full h-[76px] overflow-visible">
          <defs>
            <linearGradient id="mf-area-grad" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="var(--st-text)" stopOpacity="0.13" />
              <stop offset="100%" stopColor="var(--st-text)" stopOpacity="0.0" />
            </linearGradient>
          </defs>
          <path d={areaPath} fill="url(#mf-area-grad)" />
          <path d={linePath} fill="none" stroke="var(--st-text)" strokeWidth="1.65" strokeLinecap="round" strokeLinejoin="round" />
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
                  r={clickable ? '3.8' : '3.0'}
                  fill="var(--st-panel)"
                  stroke={p.point && p.point.dropPct < 0 ? '#ef4444' : 'var(--st-text)'}
                  strokeWidth="1.6"
                />
                <text x={p.x} y={H - 1} textAnchor="middle" fontSize="9.5" fill="var(--st-muted)" style={{ fontFamily: 'var(--font-mono)' }}>
                  {p.label}
                </text>
              </g>
            );
          })}
        </svg>
        <div className="flex items-center gap-1.5 flex-wrap">
          {traj.points.map((pt) => {
            const stDelta = formatMeritDelta(pt.dropPct, locale);
            return (
              <button
                key={pt.stageId}
                type="button"
                data-convergence-stage={pt.stageId}
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => onSelectStagePoint?.(pt)}
                className="px-2.5 py-1.5 rounded-lg bg-[var(--st-soft)] hover:bg-[var(--st-tint)] border border-[var(--st-line)] text-left text-[11px] font-mono-tech transition-colors cursor-pointer"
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
    <div className="instrument-sheet px-4 py-3 space-y-2.5">
      <div className="text-xs font-semibold text-[var(--st-muted)]">{locale === 'en' ? 'Optical Topology' : '系统结构拓扑'}</div>
      <div className="flex items-center gap-2 overflow-x-auto pb-1">
        {nodes.map((node, idx) => (
          <React.Fragment key={`${idx}-${node.kind}`}>
            <div
              style={{ '--stagger': idx }}
              className={`stagger-item card-hover-surface px-3 py-2 rounded-lg border flex-shrink-0 ${
                node.kind === 'stop'
                  ? 'bg-[var(--st-accent-soft)] border-[var(--st-line-strong)]'
                  : 'bg-[var(--st-soft)] border-[var(--st-line)]'
              }`}
            >
              <div className="text-xs font-medium text-[var(--st-text)] whitespace-nowrap">{node.title}</div>
              {node.subtitle && (
                <div className="text-[11px] text-[var(--st-muted)] mt-0.5 whitespace-nowrap">{node.subtitle}</div>
              )}
            </div>
            {idx < nodes.length - 1 && (
              <ArrowRight size={13} className="text-[var(--st-muted)] flex-shrink-0 opacity-55" />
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
        <div className="py-10 text-center text-xs text-[var(--st-muted)]">{isEn ? 'Loading archived snapshot…' : '正在加载归档数据…'}</div>
      ) : modal.error ? (
        <div className="p-3.5 rounded-lg bg-[var(--st-soft)] text-xs text-[#ef4444]" role="alert">{modal.error}</div>
      ) : isGeo && modal.data ? (
        (() => {
          const snap = modal.data.payload.snapshot;
          const layout = snap.display_layout || snap.layout;
          const surf = snap.model?.surfaces?.find((s) => s.index === sel);
          return (
            <div className="space-y-3" data-workflow-modal="geometry">
              <div className="flex items-center justify-between gap-4 text-xs text-[var(--st-muted)] font-mono-tech">
                <span>{snap.model?.name || (isEn ? 'Archived Model' : '归档模型')} · r{modal.data.artifact.source.model_revision}</span>
                <span>{snap.model?.surfaces?.length || 0} {isEn ? 'surfaces' : '面'} · {snap.model?.units || 'mm'}</span>
              </div>
              <div className="relative h-[250px] w-full rounded-lg border border-[var(--st-line)] canvas-dot-grid canvas-stage overflow-hidden">
                <NativeScene layout={layout} trace={null} selected={sel} onSelect={setSel} camera={cam} onCameraChange={setCam} />
              </div>
              {surf && (
                <div className="px-3 py-2 rounded-lg bg-[var(--st-soft)] text-xs font-mono-tech flex items-center justify-between tabular-nums">
                  <span className="font-semibold">S{surf.index}</span>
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
            <div className="space-y-3.5" data-workflow-modal="quality">
              <div className="grid grid-cols-3 gap-2">
                {[
                  [isEn ? 'Wavefront RMS' : '波前 RMS', `${fmtNum(metrics.worstWavefrontRms)} λ`],
                  ['MTF@30', fmtNum(metrics.minMtf30)],
                  [isEn ? 'Max Distortion' : '最大畸变', `${fmtNum(metrics.maxDistortion)}%`],
                ].map(([lbl, val]) => (
                  <div key={lbl} className="p-2.5 rounded-lg bg-[var(--st-soft)] border border-[var(--st-line)]">
                    <div className="text-[11px] text-[var(--st-muted)]">{lbl}</div>
                    <div className="text-sm font-semibold font-mono-tech mt-0.5 tabular-nums">{val}</div>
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
  const taskBadgeMap = isEn ? TASK_BADGE_EN : TASK_BADGE_ZH;
  const { view: v, busy, error } = flow;
  const unsavedGuard = useRef(null);
  const observedProject = useRef(null);
  const syncedRowsKeyRef = useRef('');
  if (!unsavedGuard.current) unsavedGuard.current = createUnsavedChangesGuard();

  const [saving, setSaving] = useState(false);
  const [editor, setEditor] = useState({ base: null, draft: null });
  const [paramRows, setParamRows] = useState([]);
  const { base, draft } = editor;
  const setDraft = (update) =>
    setEditor((current) => ({
      ...current,
      draft: typeof update === 'function' ? update(current.draft) : update,
    }));

  const [tab, setTab] = useState('requirements');
  const [modal, setModal] = useState(null);
  const [artifactModal, setArtifactModal] = useState(null);
  const [newProjectName, setNewProjectName] = useState('');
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
    setEditor((current) => {
      const nextEditor = reconcileDraft(current.base, current.draft, v, flow.saved);
      const syncKey = `${v.project_name}:${v.draft.revision}`;
      const wasClean = !current.base || sameContent(current.draft, current.base.fields);
      if (syncedRowsKeyRef.current !== syncKey && wasClean && nextEditor.draft) {
        syncedRowsKeyRef.current = syncKey;
        setParamRows(specsToRows(nextEditor.draft.specs, nextEditor.draft.system_type));
      }
      return nextEditor;
    });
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

  const syncRowsToDraft = (nextRows) => {
    setParamRows(nextRows);
    const specs = {};
    const sources = {};
    for (const row of nextRows) {
      const k = String(row.key || '').trim();
      const val = String(row.value || '').trim();
      if (k && val) {
        specs[k] = val;
        sources[k] = 'user';
      }
    }
    setDraft((cur) => ({
      ...cur,
      system_type: 'custom_optical_system',
      specs,
      sources,
    }));
  };

  const addParamRow = (presetKey = '', presetHint = '') => {
    setParamRows((prev) => {
      let keyName = presetKey;
      if (keyName && prev.some((r) => r.key.trim() === keyName)) {
        let idx = 2;
        while (prev.some((r) => r.key.trim() === `${keyName} ${idx}`)) idx += 1;
        keyName = `${keyName} ${idx}`;
      }
      return [...prev, { id: newId(), key: keyName, value: '', hint: presetHint }];
    });
  };

  const updateParamRow = (rowId, field, nextVal) => {
    const nextRows = paramRows.map((r) => (r.id === rowId ? { ...r, [field]: nextVal } : r));
    syncRowsToDraft(nextRows);
  };

  const removeParamRow = (rowId) => {
    const nextRows = paramRows.filter((r) => r.id !== rowId);
    syncRowsToDraft(nextRows);
  };

  const clearAllDraftFields = () => {
    setParamRows([]);
    setDraft((cur) => ({
      ...cur,
      system_type: 'custom_optical_system',
      specs: {},
      sources: {},
      user_prompt: '',
      constraints: '',
    }));
    toast.success(t('workflow.cleared_toast'));
  };

  const hasPartialParamRow = paramRows.some((r) => {
    const hasK = Boolean(String(r.key || '').trim());
    const hasV = Boolean(String(r.value || '').trim());
    return (hasK && !hasV) || (!hasK && hasV);
  });

  const dirty = isDraftDirty(base, draft) || hasPartialParamRow;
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
      <div className="h-full flex items-center justify-center text-xs text-[var(--st-muted)]" data-view="workflow">
        {isEn ? 'Collaboration workflow is not enabled in this mode.' : '当前模式未启用工程协作流程'}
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
      <div className="h-full flex flex-col items-center justify-center gap-2.5 text-xs text-[var(--st-muted)]" data-view="workflow">
        <p role="status">{error || (isEn ? 'Connecting to workflow…' : '正在连接工程流程…')}</p>
        <button type="button" className="chip-btn is-subtle-active" onClick={flow.refresh}>{isEn ? 'Reconnect' : '重新连接'}</button>
      </div>
    );
  }

  if (projectChanged) {
    return (
      <div className="h-full overflow-y-auto px-5 py-6" data-view="workflow">
        <div className="max-w-[560px] mx-auto instrument-sheet p-5 space-y-3.5 text-xs">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold">{isEn ? 'Active Project Switched' : '活动工程已切换'}</h2>
            <span className="badge-status badge-warn">{isEn ? 'Unsaved Draft' : '未保存草稿'}</span>
          </div>
          <p className="text-[var(--st-muted)] leading-relaxed">
            {isEn
              ? `${base.project} has unsaved edits while active project is now ${v.project_name}.`
              : `${base.project} 有未保存编辑，当前活动工程已切换为 ${v.project_name}。`}
          </p>
          {(error || localError) && <p className="text-[#ef4444]" role="alert">{error || localError}</p>}
          <div className="flex items-center gap-2">
            <button
              type="button"
              className="chip-btn is-active !h-8 !px-3.5"
              disabled={busy}
              onClick={async () => {
                const next = await perform('select', {}, base.project, v);
                if (next) setEditor((cur) => reconcileReturnedDraft(cur, next));
              }}
            >
              {isEn ? 'Return to Previous' : '返回原工程'}
            </button>
            <button
              type="button"
              className="chip-btn is-subtle-active !h-8 !px-3.5"
              disabled={busy}
              onClick={() => {
                setLocalError('');
                const nextEd = reconcileDraft(null, null, v);
                setEditor(nextEd);
                setParamRows(specsToRows(nextEd.draft?.specs, nextEd.draft?.system_type));
              }}
            >
              {isEn ? 'Load Active Project' : '载入当前工程'}
            </button>
          </div>
        </div>
      </div>
    );
  }

  const p = v.proposal;
  const audit = v.draft.audit;
  const staleAudit = dirty || audit?.revision !== v.draft.revision;
  const issue = error || localError;
  const currentStep = STEP_INDEX[v.stage] ?? 0;
  const milestones = milestonePane(flow, sync);
  const tasksPane = taskPane(flow, sync);
  const pendingTasks = (tasksPane.status === 'ready' && Array.isArray(tasksPane.tasks))
    ? tasksPane.tasks.filter((item) => item.status === 'pending')
    : [];
  const scope = { service_instance_id: sync.engine?.service_instance_id, project_name: v.project_name };
  const hasAnyDraftInput = Boolean(
    (draft.user_prompt && draft.user_prompt.trim())
    || (draft.constraints && draft.constraints.trim())
    || paramRows.length > 0
    || Object.keys(draft.specs || {}).length > 0,
  );

  const dispatchTaskToAgent = (taskItem, targetProject = v.project_name) => {
    if (!taskItem || !onOpenAgentWithPrompt) return;
    const friendlyBubble = humanTaskChatBubble(taskItem, targetProject, isEn, draft);
    onOpenAgentWithPrompt(taskInstruction(taskItem, targetProject), {
      autoSend: true,
      displayText: friendlyBubble,
    });
    toast.success(t('workflow.dispatched_toast'));
  };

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

  const save = async () => {
    if (conflict) {
      setLocalError(isEn ? 'Draft changed externally; please reload.' : '需求已在其他位置更新，请刷新后重试。');
      return null;
    }
    if (hasPartialParamRow) {
      toast.info(t('workflow.incomplete_row_toast'));
      return null;
    }
    if (!dirty) return v;
    setSaving(true);
    try {
      const cleanSpecs = {};
      const cleanSources = {};
      for (const row of paramRows) {
        const k = String(row.key || '').trim();
        const val = String(row.value || '').trim();
        if (k && val) {
          cleanSpecs[k] = val;
          cleanSources[k] = 'user';
        }
      }
      const payload = {
        ...draft,
        system_type: 'custom_optical_system',
        specs: cleanSpecs,
        sources: cleanSources,
      };
      const saved = await perform('save', payload, base.project, base.review);
      if (saved) {
        syncedRowsKeyRef.current = `${saved.project_name}:${saved.draft.revision}`;
        toast.success(isEn ? 'Specification draft saved' : '需求规格草稿已保存');
      }
      return saved;
    } finally {
      setSaving(false);
    }
  };

  const submit = async (kind) => {
    const wasDirty = dirty;
    const current = await save();
    if (!current) return;
    if (kind === 'initial_proposal' && !wasDirty) {
      const existingInitial = (current.tasks || []).find(
        (item) => item.kind === 'initial_proposal' && !item.stale && item.status === 'pending',
      );
      if (existingInitial) {
        setModal(null);
        setTab('milestones');
        if (onOpenAgentWithPrompt) {
          dispatchTaskToAgent(existingInitial, current.project_name);
        }
        return;
      }
    }
    const usedReqId = requestId;
    const next = await perform(
      'submit',
      {
        kind,
        user_text: kind === 'initial_proposal'
          ? (draft.user_prompt && draft.user_prompt.trim()) || '检索成熟初始结构并生成光学设计方案'
          : message,
        request_id: usedReqId,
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
        const createdTask = (next.tasks || []).find((item) => item.request_id === usedReqId && item.status === 'pending')
          || (next.tasks || []).find((item) => item.status === 'pending');
        if (createdTask && onOpenAgentWithPrompt) {
          dispatchTaskToAgent(createdTask, next.project_name);
        }
      }
    }
  };

  return (
    <div className="h-full overflow-y-auto px-5 py-4" data-view="workflow">
      <div className="max-w-[940px] mx-auto space-y-3.5">
        {/* Precision Top Toolbar (aligned with AnalysisStage & DeliverablesStage) */}
        <div className="flex items-center justify-between flex-wrap gap-2.5">
          <div className="flex items-center gap-2 min-w-0">
            <button
              type="button"
              onClick={() => { setNewProjectName(''); setModal('project'); }}
              className="chip-btn is-subtle-active !h-8 !px-3 text-xs font-medium"
            >
              <FolderOpen size={13} />
              <span className="font-mono-tech truncate max-w-[200px]">{v.project_name}</span>
              <ChevronDown size={12} className="opacity-65" />
            </button>
            <span className={`badge-status !text-[11px] ${p?.user_confirmed_to_simulate ? 'badge-pass' : v.stage === 'proposal_review' ? 'badge-warn' : 'badge-info'}`}>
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
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => setTab(id)}
                  className={`seg-item !h-7 !px-3 !text-xs ${tab === id ? 'is-active' : ''}`}
                >
                  {tab === id && <motion.span className="seg-pill-bg" layoutId="workflow-v2-tab" transition={spring} />}
                  <span>{label}</span>
                </button>
              ))}
            </div>
            {v.model_reference?.model_project === v.project_name && (
              <button
                type="button"
                className="icon-btn !w-8 !h-8"
                title={`S${selected}`}
                disabled={dirty}
                onClick={() => { setMessage(''); setReview({ ...v, selected }); setModal('question'); }}
              >
                <MessageSquare size={14} />
              </button>
            )}
          </div>
        </div>

        {/* Slim Precision 5-Stage Stepper Strip */}
        <div className="instrument-sheet px-4 py-2 flex items-center justify-between gap-2 overflow-x-auto">
          {stepsList.map((label, idx) => {
            const done = idx < currentStep || (idx === 4 && p?.user_confirmed_to_simulate);
            const active = idx === currentStep && !(idx === 4 && p?.user_confirmed_to_simulate);
            return (
              <React.Fragment key={label}>
                <div className="flex items-center gap-1.5 text-xs whitespace-nowrap">
                  <span className={`w-5 h-5 rounded-full flex items-center justify-center text-[10.5px] font-semibold font-mono-tech tabular-nums ${
                    done ? 'bg-[#10b981]/15 text-[#10b981]'
                      : active ? 'bg-[var(--st-nav)] text-[var(--st-nav-text)]'
                        : 'bg-[var(--st-soft)] text-[var(--st-muted)]'
                  }`}>
                    {done ? <Check size={11} /> : idx + 1}
                  </span>
                  <span className={active ? 'font-semibold text-[var(--st-text)]' : done ? 'font-medium text-[var(--st-text)]' : 'text-[var(--st-muted)]'}>
                    {label}
                  </span>
                </div>
                {idx < stepsList.length - 1 && <span className="flex-1 min-w-[14px] h-px bg-[var(--st-line)]" />}
              </React.Fragment>
            );
          })}
        </div>

        {/* Compact Single-Line Pending Handoff Strip */}
        {pendingTasks.length > 0 && onOpenAgentWithPrompt && (
          <div
            data-testid="workflow-pending-dispatch-banner"
            className="instrument-sheet px-3.5 py-2 flex items-center justify-between gap-3 text-xs"
          >
            <div className="flex items-center gap-2 min-w-0">
              <span className="status-dot dot-warn animate-pulse" />
              <span className="font-semibold text-[var(--st-text)] flex-shrink-0">
                {t('workflow.pending_banner_title', { count: pendingTasks.length })}
              </span>
              {pendingTasks[0] && (
                <span className="text-[var(--st-muted)] truncate hidden sm:inline">
                  · {humanTaskSummary(pendingTasks[0], isEn, draft)}
                </span>
              )}
            </div>
            <button
              type="button"
              data-action="dispatch-pending-task"
              className="chip-btn is-active !h-7 !px-3 text-[11.5px] flex-shrink-0"
              onClick={() => dispatchTaskToAgent(pendingTasks[0], v.project_name)}
            >
              <Send size={11} />
              <span>{t('workflow.dispatch_agent')}</span>
            </button>
          </div>
        )}

        {issue && (
          <div className="px-3.5 py-2 rounded-lg bg-[var(--st-soft)] border border-[var(--st-line)] text-xs flex items-center justify-between gap-2" role="alert">
            <span className="text-[#ef4444]">{issue}</span>
            <button type="button" className="chip-btn is-subtle-active !h-6 !px-2.5 text-[11px]" onClick={flow.refresh}>
              {isEn ? 'Retry' : '重试'}
            </button>
          </div>
        )}

        <AnimatePresence mode="wait" initial={false}>
          <motion.div
            key={tab}
            initial={{ opacity: 0, y: 5 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -4 }}
            transition={{ duration: 0.16, ease: [0.22, 1, 0.36, 1] }}
          >
            {tab === 'requirements' && (
              <div className="instrument-sheet p-5 space-y-5">
                {conflict && (
                  <div className="px-3.5 py-2 rounded-lg bg-[var(--st-soft)] text-xs flex items-center justify-between gap-2" role="alert">
                    <span>{isEn ? 'External update detected.' : '检测到外部需求更新'}</span>
                    <button
                      type="button"
                      className="chip-btn is-active !h-7 !px-2.5 text-[11px]"
                      onClick={() => {
                        const nextEd = reconcileDraft(null, null, v);
                        setEditor(nextEd);
                        setParamRows(specsToRows(nextEd.draft?.specs, nextEd.draft?.system_type));
                      }}
                    >
                      {isEn ? 'Reload' : '载入新版'}
                    </button>
                  </div>
                )}

                {/* Section 1: Clean Design Goal */}
                <div className="space-y-2">
                  <div className="flex items-center justify-between gap-2">
                    <label htmlFor="workflow-open-brief" className="text-[13px] font-semibold text-[var(--st-text)]">
                      {t('workflow.brief_label')}
                    </label>
                    {hasAnyDraftInput && (
                      <button
                        type="button"
                        data-action="clear-workflow-draft"
                        onMouseDown={(e) => e.preventDefault()}
                        onClick={clearAllDraftFields}
                        className="chip-btn !h-6 !px-2 text-[11.5px]"
                      >
                        <RotateCcw size={11} />
                        <span>{t('workflow.clear_draft')}</span>
                      </button>
                    )}
                  </div>
                  <textarea
                    id="workflow-open-brief"
                    rows={4}
                    aria-label={t('workflow.brief_label')}
                    value={draft.user_prompt}
                    onChange={(e) => setDraft({ ...draft, system_type: 'custom_optical_system', user_prompt: e.target.value })}
                    placeholder={t('workflow.brief_placeholder')}
                    className="w-full min-h-[104px] resize-y rounded-xl bg-[var(--st-panel)] border border-[var(--st-line-strong)] px-3.5 py-2.5 text-[13.5px] leading-relaxed outline-none transition-colors"
                  />
                </div>

                {/* Section 2: Minimalist Optional Parameters */}
                <div className="space-y-2">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-[13px] font-semibold text-[var(--st-text)]">{t('workflow.params_label')}</span>
                    <button
                      type="button"
                      data-action="add-custom-param"
                      onMouseDown={(e) => e.preventDefault()}
                      onClick={() => addParamRow('', '')}
                      className="chip-btn is-subtle-active !h-7 !px-2.5 text-xs"
                    >
                      <Plus size={12} />
                      <span>{t('workflow.add_param')}</span>
                    </button>
                  </div>

                  {paramRows.length > 0 && (
                    <div className="rounded-xl border border-[var(--st-line-strong)] bg-[var(--st-panel)] overflow-hidden divide-y divide-[var(--st-line)]">
                      {paramRows.map((row) => (
                        <div
                          key={row.id}
                          className="grid grid-cols-[minmax(130px,210px)_1fr_34px] items-center divide-x divide-[var(--st-line)]"
                        >
                          <input
                            value={row.key}
                            onChange={(e) => updateParamRow(row.id, 'key', e.target.value)}
                            placeholder={t('workflow.param_key_placeholder')}
                            aria-label="Parameter name"
                            className="h-9 px-3 bg-transparent text-[13px] font-medium outline-none min-w-0"
                          />
                          <input
                            value={row.value}
                            onChange={(e) => updateParamRow(row.id, 'value', e.target.value)}
                            placeholder={row.hint || t('workflow.param_val_placeholder')}
                            aria-label={row.key || 'Parameter value'}
                            className="h-9 px-3 bg-transparent text-[13px] font-mono-tech outline-none min-w-0"
                          />
                          <div className="flex items-center justify-center">
                            <button
                              type="button"
                              onClick={() => removeParamRow(row.id)}
                              title={isEn ? 'Remove' : '移除'}
                              className="icon-btn !w-6 !h-6"
                            >
                              <X size={12} />
                            </button>
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </div>

                {/* Section 3: Clean Constraints */}
                <div className="space-y-2">
                  <label htmlFor="workflow-constraints" className="text-[13px] font-semibold text-[var(--st-text)] block">
                    {t('workflow.constraints_label')}
                  </label>
                  <textarea
                    id="workflow-constraints"
                    rows={2}
                    aria-label={t('workflow.constraints_label')}
                    value={draft.constraints}
                    onChange={(e) => setDraft({ ...draft, system_type: 'custom_optical_system', constraints: e.target.value })}
                    placeholder={t('workflow.constraints_placeholder')}
                    className="w-full rounded-xl bg-[var(--st-panel)] border border-[var(--st-line-strong)] px-3.5 py-2.5 text-[13px] leading-relaxed outline-none transition-colors"
                  />
                </div>

                {/* Concise Single-Line Audit Prompt (only when incomplete & current) */}
                {audit && !staleAudit && !audit.result.is_complete && (
                  <div className="flex items-center gap-2 text-xs text-[#b45309] dark:text-[#fbbf24]" role="status">
                    <span className="status-dot dot-warn" />
                    <span>{(audit.result.missing_mandatory || [])[0]?.question || (isEn ? 'Please add quantitative optical targets.' : '请补充定量光学指标。')}</span>
                  </div>
                )}

                {/* Clean Footer Bar */}
                <div className="pt-3 border-t border-[var(--st-line)] flex items-center justify-between gap-2">
                  <span className="text-xs font-mono-tech text-[var(--st-muted)] tabular-nums">
                    {dirty ? (isEn ? 'unsaved' : '未保存') : `v${v.draft.revision}`}
                  </span>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      className="chip-btn is-subtle-active !h-8 !px-3.5 text-xs"
                      disabled={busy || !dirty || conflict}
                      onClick={save}
                    >
                      {t('workflow.save_draft')}
                    </button>
                    <button
                      type="button"
                      className="chip-btn is-active !h-8 !px-4 text-xs"
                      disabled={busy || conflict}
                      onClick={() => submit('initial_proposal')}
                    >
                      <span>{t('workflow.submit_btn')}</span>
                      <ArrowRight size={13} />
                    </button>
                  </div>
                </div>
              </div>
            )}

            {tab === 'proposal' && (
              !p ? (
                <div className="instrument-sheet py-14 flex flex-col items-center gap-2 text-xs text-[var(--st-muted)]">
                  <FileText size={22} className="opacity-65" />
                  <p>{isEn ? 'No design proposal submitted by Agent yet.' : 'Agent 尚未提交光学设计提案'}</p>
                </div>
              ) : (
                <div className="space-y-3.5">
                  {/* Gate Card */}
                  <div className="instrument-sheet px-4 py-3.5 flex items-center justify-between flex-wrap gap-3">
                    <div className="space-y-0.5">
                      <div className="text-sm font-semibold flex items-center gap-2">
                        <span>{isEn ? 'Design Proposal' : '光学设计提案'} <span className="font-mono-tech">v{p.proposal_revision ?? '—'}</span></span>
                        <span className={`badge-status !text-[10.5px] ${p.user_confirmed_to_simulate ? 'badge-pass' : 'badge-warn'}`}>
                          {p.user_confirmed_to_simulate
                            ? (isEn ? 'Simulation Unlocked' : '已解锁仿真')
                            : v.proposal_bound
                              ? (isEn ? 'Awaiting Gate Approval' : '待门禁确认')
                              : (isEn ? 'Outdated' : '旧版')}
                        </span>
                      </div>
                      <p className="text-xs text-[var(--st-muted)]">{p.topology || (isEn ? 'Topology not annotated' : '未标注光路拓扑')}</p>
                    </div>
                    <div className="flex items-center gap-1.5 flex-wrap">
                      {onOpenAgentWithPrompt && (
                        <button
                          type="button"
                          className="chip-btn is-subtle-active !h-8 !px-3 text-xs"
                          onClick={() => onOpenAgentWithPrompt(`请结合当前工程 ${v.project_name} 的方案 v${p.proposal_revision ?? ''}，评估其像差平衡策略与主要公差风险。`)}
                        >
                          <MessageSquare size={12} />
                          <span>{isEn ? 'Discuss with Agent' : '与 Agent 讨论'}</span>
                        </button>
                      )}
                      <button
                        type="button"
                        className="chip-btn is-subtle-active !h-8 !px-3 text-xs"
                        disabled={busy || !v.proposal_bound || dirty}
                        onClick={() => { setMessage(''); setReview(v); setModal('revision'); }}
                      >
                        {isEn ? 'Request Revision' : '退回修改'}
                      </button>
                      <button
                        type="button"
                        className="chip-btn is-active !h-8 !px-3.5 text-xs"
                        disabled={busy || !v.proposal_bound || dirty || p.user_confirmed_to_simulate || v.stage === 'changes_requested'}
                        onClick={() => { setReview(v); setModal('confirm'); }}
                      >
                        <Check size={13} />
                        <span>{p.user_confirmed_to_simulate ? (isEn ? 'Approved' : '已授权仿真') : (isEn ? 'Approve & Unlock Simulation' : '确认并解锁仿真')}</span>
                      </button>
                    </div>
                  </div>

                  <OpticalTopologyRibbon diagram={p.structure_diagram} />

                  <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                    {[
                      [isEn ? 'Initial Structure Source' : '初始结构来源', p.initial_structure_source],
                      [isEn ? 'Paraxial & Aberration Theory' : '高斯推演与像差平衡', p.optical_theory_analysis],
                      [isEn ? 'Glass Selection Rationale' : '玻璃选型依据', p.glass_selection_rationale],
                      [isEn ? 'Merit Function Strategy' : '评价函数与优化策略', p.merit_function_strategy],
                      [isEn ? 'Envelope & Air-Gap Budget' : '机械与空气隙预算', [p.mechanical_constraints, p.internal_air_spacing_budget].filter(Boolean).join(' · ')],
                      [isEn ? 'Tolerance & Process Risks' : '公差敏感度与工艺风险', p.risks],
                    ].map(([title, body]) => (
                      <div key={title} className="instrument-sheet p-4 space-y-1.5">
                        <div className="text-xs font-semibold">{title}</div>
                        <p className="text-xs text-[var(--st-muted)] leading-relaxed whitespace-pre-line">{body || '—'}</p>
                      </div>
                    ))}
                  </div>
                </div>
              )
            )}

            {tab === 'milestones' && (
              <div className="space-y-3.5">
                {milestones.status !== 'ready' ? (
                  <div className="instrument-sheet py-12 px-4 text-center text-xs text-[var(--st-muted)]">
                    {isEn
                      ? 'Optimization stages have not started yet. Confirm the proposal gate to track 4-stage convergence here.'
                      : '优化阶段尚未启动，完成方案门禁确认后将在此实时跟踪四阶段收敛进程。'}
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
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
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
                          className={`stagger-item card-hover-surface instrument-sheet p-4 flex flex-col justify-between gap-3 transition-shadow ${
                            isFocused ? '!border-[var(--st-accent)] ring-2 ring-[var(--st-accent)]/20' : ''
                          }`}
                        >
                          <div className="space-y-2">
                            <div className="flex items-center justify-between gap-2">
                              <div className="flex items-center gap-2 min-w-0">
                                <span className="w-5 h-5 rounded-md bg-[var(--st-soft)] border border-[var(--st-line)] text-[11px] font-semibold font-mono-tech flex items-center justify-center flex-shrink-0">
                                  0{idx + 1}
                                </span>
                                <OpticalNodeGlyph id={stage.id === 'requirements' ? 'requirements' : stage.id === 'proposal' ? 'proposal' : 'milestones'} size={13} className="text-[var(--st-muted)] flex-shrink-0" />
                                <h3 className="text-[13px] font-semibold truncate">
                                  {isEn ? (STAGE_NAMES_EN[idx] || stage.label) : (MILESTONE_STAGES[idx]?.label || stage.label)}
                                </h3>
                              </div>
                              <span className={`badge-status !text-[10.5px] flex-shrink-0 ${badgeCls}`}>{summary.label}</span>
                            </div>

                            <p className="text-xs text-[var(--st-muted)] leading-relaxed">
                              {note || (isEn ? 'Awaiting execution…' : '等待执行…')}
                            </p>
                          </div>

                          <div className="pt-2.5 border-t border-[var(--st-line)] flex items-center justify-between gap-2 flex-wrap">
                            <div className="flex items-center gap-2 text-[11px] font-mono-tech text-[var(--st-muted)] tabular-nums">
                              {qualityVerdict && (
                                <span className={`badge-status !text-[10px] ${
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
                              <div className="flex items-center gap-1">
                                {latest.geometry_artifact && (
                                  <button
                                    type="button"
                                    data-stage-artifact="geometry"
                                    onMouseDown={(e) => e.preventDefault()}
                                    onClick={() => openStageArtifact('geometry', stage.label, latest.geometry_artifact)}
                                    className="chip-btn is-subtle-active !h-6 !px-2 text-[11px]"
                                  >
                                    <Layers size={11} /> {isEn ? 'Geometry' : '几何'}
                                  </button>
                                )}
                                {latest.quality_artifact && (
                                  <button
                                    type="button"
                                    data-stage-artifact="quality"
                                    onMouseDown={(e) => e.preventDefault()}
                                    onClick={() => openStageArtifact('quality', stage.label, latest.quality_artifact)}
                                    className="chip-btn is-subtle-active !h-6 !px-2 text-[11px]"
                                  >
                                    <Eye size={11} /> {isEn ? 'Quality' : '像质'}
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
                  <details open={pendingTasks.length > 0 || undefined} className="instrument-sheet">
                    <summary className="cursor-pointer px-4 py-2.5 text-xs font-medium text-[var(--st-muted)] hover:text-[var(--st-text)] flex items-center justify-between select-none">
                      <span>{isEn ? 'Handoff Task Queue' : '交接任务队列'} ({tasksPane.tasks.length})</span>
                      <ChevronDown size={14} />
                    </summary>
                    <div className="divide-y divide-[var(--st-line)] border-t border-[var(--st-line)]">
                      {tasksPane.tasks.map((taskItem) => {
                        const [label, cls] = taskBadgeMap[taskItem.status] || [taskItem.status, 'badge-info'];
                        return (
                          <div key={taskItem.request_id} className="px-4 py-2 flex items-center justify-between gap-3 text-xs bg-[var(--st-panel)]">
                            <div className="min-w-0 flex items-center gap-2">
                              <span className="font-mono-tech text-[10.5px] text-[var(--st-muted)] flex-shrink-0">
                                v{taskItem.version}
                              </span>
                              <span className="truncate">{humanTaskSummary(taskItem, isEn, draft)}</span>
                            </div>
                            <div className="flex items-center gap-1.5 flex-shrink-0">
                              <span className={`badge-status !text-[10.5px] ${cls}`}>{label}</span>
                              {taskItem.status === 'pending' && onOpenAgentWithPrompt && (
                                <button
                                  type="button"
                                  data-dispatch-task={taskItem.request_id}
                                  className="chip-btn is-active !h-6 !px-2.5 text-[11px]"
                                  title={t('workflow.dispatch_agent')}
                                  onClick={() => dispatchTaskToAgent(taskItem, v.project_name)}
                                >
                                  <Send size={10} />
                                  <span>{t('workflow.dispatch_agent')}</span>
                                </button>
                              )}
                              <button
                                type="button"
                                className="icon-btn !w-6 !h-6"
                                title={isEn ? 'Copy task instruction' : '复制任务指令'}
                                onClick={async () => {
                                  try {
                                    await navigator.clipboard.writeText(taskInstruction(taskItem, v.project_name));
                                    setCopiedId(taskItem.request_id);
                                    toast.success(isEn ? 'Copied task instruction' : '已复制任务指令');
                                    setTimeout(() => setCopiedId(''), 1400);
                                  } catch { /* ignore */ }
                                }}
                              >
                                {copiedId === taskItem.request_id ? <Check size={12} /> : <Copy size={12} />}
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
        <Modal className="workflow-dialog" title={isEn ? 'Switch or Create Project' : '切换或新建工程'} onClose={() => setModal(null)}>
          <div className="space-y-3 text-xs">
            {issue && <p className="text-[#ef4444]" role="alert">{issue}</p>}
            <div className="space-y-1.5">
              <label className="text-[11.5px] font-medium text-[var(--st-muted)] block">
                {isEn ? 'Create New Project' : '新建空白工程'}
              </label>
              <div className="flex items-center gap-1.5">
                <input
                  aria-label="新工程名称"
                  value={newProjectName}
                  onChange={(e) => setNewProjectName(e.target.value)}
                  onKeyDown={async (e) => {
                    if (e.key === 'Enter' && newProjectName.trim() && !busy && !dirty) {
                      e.preventDefault();
                      if (await perform('select', { create: true }, newProjectName.trim())) setModal(null);
                    }
                  }}
                  placeholder={isEn ? 'e.g. spectrometer_400_800nm' : '输入工程名，如 spectrometer_400_800nm'}
                  className="flex-1 h-8 px-3 rounded-lg bg-[var(--st-panel)] border border-[var(--st-line-strong)] font-mono-tech text-xs outline-none"
                />
                <button
                  type="button"
                  className="chip-btn is-active !h-8 !px-3 text-xs flex-shrink-0"
                  disabled={!newProjectName.trim() || busy || dirty}
                  onClick={async () => {
                    if (await perform('select', { create: true }, newProjectName.trim())) setModal(null);
                  }}
                >
                  <Plus size={12} />
                  <span>{isEn ? 'Create' : '新建并切换'}</span>
                </button>
              </div>
            </div>

            {Array.isArray(v.projects) && v.projects.length > 0 && (
              <div className="space-y-1.5">
                <div className="text-[11.5px] font-medium text-[var(--st-muted)]">
                  {isEn ? 'Existing Projects' : '已有工程工作区'} ({v.projects.length})
                </div>
                <div className="instrument-cell max-h-[240px] overflow-y-auto divide-y divide-[var(--st-line)]">
                  {v.projects.map((item) => {
                    const isCurrent = item.project_name === v.project_name;
                    return (
                      <button
                        key={item.project_name}
                        type="button"
                        disabled={busy || dirty || isCurrent}
                        onClick={async () => {
                          if (await perform('select', { create: false }, item.project_name)) setModal(null);
                        }}
                        className={`w-full px-3 py-2 text-left flex items-center justify-between gap-2 transition-colors ${
                          isCurrent ? 'bg-[var(--st-accent-soft)] cursor-default' : 'hover:bg-[var(--st-soft)] cursor-pointer'
                        }`}
                      >
                        <span className="font-mono-tech font-medium truncate">{item.project_name}</span>
                        {isCurrent && (
                          <span className="badge-status badge-pass !text-[10px]">
                            {isEn ? 'Active' : '当前'}
                          </span>
                        )}
                      </button>
                    );
                  })}
                </div>
              </div>
            )}
            {dirty && (
              <div className="text-[11px] text-[#b45309] dark:text-[#fbbf24]">
                {isEn ? 'Save or clear current unsaved changes before switching projects.' : '当前工程有未保存修改，请先保存或清空后再切换工程。'}
              </div>
            )}
          </div>
        </Modal>
      )}

      {(modal === 'revision' || modal === 'question') && (
        <Modal className="workflow-dialog" title={modal === 'question' ? `${isEn ? 'Ask Agent' : '向 Agent 提问'} · S${review.selected}` : (isEn ? 'Request Proposal Revision' : '退回修改方案')} onClose={() => setModal(null)}>
          <div className="space-y-3 text-xs">
            {issue && <p className="text-[#ef4444]" role="alert">{issue}</p>}
            <textarea
              rows={3}
              aria-label="任务内容"
              value={message}
              onChange={(e) => setMessage(e.target.value)}
              placeholder={isEn ? 'Describe desired optical changes or questions…' : '描述需要调整的光路结构、边界或疑问…'}
              className="w-full rounded-lg bg-[var(--st-panel)] border border-[var(--st-line-strong)] px-3 py-2 text-xs outline-none"
            />
            <button
              type="button"
              className="chip-btn is-active w-full justify-center !h-8 text-xs"
              disabled={busy || !message.trim()}
              onClick={() => submit(modal === 'question' ? 'surface_question' : 'proposal_revision')}
            >
              {isEn ? 'Send to Agent' : '提交并派发给 Agent'}
            </button>
          </div>
        </Modal>
      )}

      {modal === 'confirm' && (
        <Modal className="workflow-dialog" title={isEn ? 'Approve Proposal Gate' : '确认方案门禁'} onClose={() => setModal(null)}>
          <div className="space-y-3 text-xs">
            <p className="text-[var(--st-muted)] leading-relaxed">
              {isEn
                ? `Approve Proposal v${review.proposal?.proposal_revision} (Specs v${review.draft.revision}) to unlock optical modeling & automatic optimization.`
                : `确认提案 v${review.proposal?.proposal_revision}（需求 v${review.draft.revision}），解锁建模与四阶段仿真优化权限，并自动派发给右侧 Agent 执行。`}
            </p>
            {issue && <p className="text-[#ef4444]" role="alert">{issue}</p>}
            <button
              type="button"
              className="chip-btn is-active w-full justify-center !h-8 text-xs"
              disabled={busy}
              onClick={async () => {
                const usedReqId = requestId;
                const next = await perform('confirm', { request_id: usedReqId }, review.project_name, review);
                if (next) {
                  setModal(null);
                  setTab('milestones');
                  setRequestId(newId());
                  const handoffTask = (next.tasks || []).find((item) => item.request_id === usedReqId && item.status === 'pending')
                    || (next.tasks || []).find((item) => item.status === 'pending');
                  if (handoffTask && onOpenAgentWithPrompt) {
                    dispatchTaskToAgent(handoffTask, next.project_name);
                  }
                }
              }}
            >
              <Check size={13} />
              <span>{isEn ? 'Approve & Unlock Simulation' : '确认并解锁仿真'}</span>
            </button>
          </div>
        </Modal>
      )}
    </div>
  );
}
