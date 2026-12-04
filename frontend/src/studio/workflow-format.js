import { parseStructureDiagram } from '../proposal-structure.js';

const KIND_LABELS = {
  object: '物方',
  lens_group: '透镜组',
  stop: '光阑',
  mirror: '反射镜',
  grating: '光栅',
  module: '模块',
  image: '像方',
};

/** Normalize proposal topology nodes, stripping duplicate kind/label pairs (e.g. 物方/物方). */
export function normalizeTopologyNodes(structureDiagram) {
  const parsed = parseStructureDiagram(structureDiagram);
  if (parsed.status !== 'ok') return [];
  return parsed.diagram.nodes.map((node) => {
    const kindName = KIND_LABELS[node.kind] || node.kind;
    const rawLabel = (node.label || '').trim();
    const title = rawLabel || kindName;
    const parts = [];
    if (node.kind && !['object', 'image', 'stop'].includes(node.kind) && title !== kindName && !title.includes(kindName)) {
      parts.push(kindName);
    }
    if (node.element_count != null) {
      parts.push(`${node.element_count} 片`);
    }
    if (node.note) {
      parts.push(node.note.trim());
    }
    return {
      kind: node.kind,
      title,
      subtitle: parts.join(' · '),
    };
  });
}

/** Map raw milestone attempt state into clean 1-word engineering status for desktop UI. */
export function summarizeStageStatus(stage) {
  const latest = stage?.attempts?.[0];
  if (!latest || stage?.status === 'not_started') {
    return { label: '未开始', tone: 'muted' };
  }
  if (latest.status === 'running') {
    return { label: '进行中', tone: 'warn' };
  }
  if (latest.status === 'failed' || latest.declared_status === 'failed') {
    return { label: '失败', tone: 'fail' };
  }
  if (latest.status === 'needs_review') {
    return { label: '已完成', tone: 'pass' };
  }
  if (latest.status === 'stale') {
    const reasons = latest.stale_reasons || [];
    if (latest.declared_status === 'needs_review' && reasons.length === 1 && reasons[0] === 'model_revision_changed') {
      return { label: '已完成', tone: 'pass' };
    }
    return { label: '需复核', tone: 'warn' };
  }
  return { label: '待审阅', tone: 'info' };
}

/** Clean noisy prefixes/whitespace from stage optimization notes. */
export function cleanStageNote(note) {
  return String(note ?? '')
    .replace(/\s*\n+\s*/g, ' · ')
    .replace(/\s{2,}/g, ' ')
    .trim();
}

/** Format ISO timestamp concisely (HH:mm or MM/DD HH:mm). */
export function formatCompactTime(iso) {
  if (!iso) return '';
  const ts = Date.parse(iso);
  if (!Number.isFinite(ts)) return '';
  const d = new Date(ts);
  const now = new Date();
  const hh = String(d.getHours()).padStart(2, '0');
  const mm = String(d.getMinutes()).padStart(2, '0');
  if (d.getFullYear() === now.getFullYear() && d.getMonth() === now.getMonth() && d.getDate() === now.getDate()) {
    return `${hh}:${mm}`;
  }
  return `${d.getMonth() + 1}/${d.getDate()} ${hh}:${mm}`;
}

const MF_PAIR_RE = /([0-9]+(?:\.[0-9]+)?(?:e[+-]?\d+)?)\s*(?:→|->)\s*([0-9]+(?:\.[0-9]+)?(?:e[+-]?\d+)?)/i;

/** Extract stage-by-stage merit function convergence trajectory from milestone notes. */
export function extractMeritTrajectory(stages = []) {
  const points = [];
  for (let idx = 0; idx < stages.length; idx++) {
    const stage = stages[idx];
    const latest = stage?.attempts?.[0];
    const note = String(latest?.note || '');
    const m = note.match(MF_PAIR_RE);
    if (!m) continue;
    const before = Number(m[1]);
    const after = Number(m[2]);
    if (!Number.isFinite(before) || !Number.isFinite(after) || before <= 0 || after <= 0) continue;
    const dropPct = ((before - after) / before) * 100;
    points.push({
      stageId: stage.id,
      index: idx + 1,
      label: `S${idx + 1}`,
      stageLabel: stage.label || `Stage ${idx + 1}`,
      before,
      after,
      dropPct: Number(dropPct.toFixed(1)),
      geometryArtifact: latest?.geometry_artifact || null,
      qualityArtifact: latest?.quality_artifact || null,
      qualityOverall: latest?.quality_artifact?.analysis?.overall || null,
    });
  }
  if (!points.length) return null;
  const start = points[0].before;
  const end = points.at(-1).after;
  const totalReductionPct = start > 0 ? Number((((start - end) / start) * 100).toFixed(1)) : 0;
  return { points, start, end, totalReductionPct };
}

/** Format overall or per-stage merit function change with accurate direction and semantic badge tone. */
export function formatMeritDelta(reductionPct, locale = 'zh') {
  const isEn = locale === 'en';
  const val = Number(reductionPct);
  if (!Number.isFinite(val) || Math.abs(val) < 0.05) {
    return {
      direction: 'flat',
      badgeClass: 'badge-info',
      text: isEn ? 'Delta 0.0%' : '变化 0.0%',
      compact: '0.0%',
    };
  }
  if (val > 0) {
    const absStr = Math.abs(val).toFixed(1).replace(/\.0$/, '');
    return {
      direction: 'down',
      badgeClass: 'badge-pass',
      text: isEn ? `Drop −${absStr}%` : `累计降幅 −${absStr}%`,
      compact: `−${absStr}%`,
    };
  }
  const absStr = Math.abs(val).toFixed(1).replace(/\.0$/, '');
  return {
    direction: 'up',
    badgeClass: 'badge-fail',
    text: isEn ? `Rise +${absStr}%` : `累计上升 +${absStr}%`,
    compact: `+${absStr}%`,
  };
}

/** Bilingual milestone status badge while preserving summarizeStageStatus() compatibility. */
export function summarizeStageStatusLocalized(stage, locale = 'zh') {
  const base = summarizeStageStatus(stage);
  if (locale !== 'en') return base;
  const map = {
    '未开始': 'Pending',
    '进行中': 'Running',
    '失败': 'Failed',
    '已完成': 'Done',
    '需复核': 'Review',
    '待审阅': 'Review',
  };
  return { ...base, label: map[base.label] || base.label };
}
