/**
 * Quantitative A/B Analysis Revision Comparison & Localization Helpers.
 * Computes signed deltas, relative percentages, improvement/regression classifications,
 * per-field side-by-side comparison tables, and structured Agent diagnostic prompts.
 */
import { qualityMetrics } from '../stage-quality-artifact.js';
import { historicalMetrics } from '../workbench-analysis-history.js';
import { fmtFixed, fmtSigned } from './format-num.js';

const REASON_EN_MAP = {
  '请选择两条完整历史记录': 'Select two complete historical analysis records to compare.',
  '同一缓存记录不能作为两次独立结果对比': 'Cannot compare the same cached record with itself.',
  '服务、工程、模型或配置不同': 'Service instance, project, model, or configuration differs.',
  '分析引擎不同或未知': 'Analysis engine differs or is unknown.',
  '采样、视场、阈值或其他分析设置不同': 'Sampling, fields, thresholds, or other analysis settings differ.',
  '缺少可核对的视场、波长或单位元数据，可单独回看': 'Missing verifiable field, wavelength, or unit metadata; inspect records individually.',
  '物理视场、波长权重、单位或模型统计口径不同': 'Physical fields, wavelength weights, units, or model statistics conventions differ.',
  '存在未完成分析项目，可单独回看': 'One or both records have incomplete analyses; inspect individually.',
  '存在缺失或未完成分析项目，可单独回看': 'Missing or incomplete analysis items; inspect individually.',
  '缺少有效采样或统计口径，可单独回看': 'Missing effective sampling or statistical conventions; inspect individually.',
  '覆盖范围、有效采样或统计口径不同': 'Coverage, effective sampling, or statistical conventions differ.',
};

const HISTORY_ERROR_EN_MAP = {
  '无法读取分析历史': 'Failed to load analysis history.',
  '无法读取分析记录': 'Failed to load analysis record.',
  '记录已淘汰或不可用，请刷新分析历史': 'Record was evicted or is unavailable; refresh analysis history.',
  '分析历史协议或工程来源不匹配': 'Analysis history protocol or project scope mismatch.',
  '分析历史目录不完整或包含重复记录': 'Analysis history index is incomplete or contains duplicate records.',
  '分析历史条目已变化，请刷新目录': 'Analysis history entry changed; refresh the index.',
  '分析结果与所选历史条目不一致': 'Analysis result does not match the selected history entry.',
  '连接已断开，显示上次读取': 'Connection lost; showing last read.',
  '无法读取工程服务响应': 'Failed to parse local service response.',
  '工程服务暂不可用': 'Local workbench service is temporarily unavailable.',
};

export function localizeComparisonReason(reason, locale = 'zh') {
  if (!reason) return '';
  if (locale !== 'en') return reason;
  return REASON_EN_MAP[reason] || reason;
}

export function localizeHistoryError(message, locale = 'zh') {
  if (!message) return '';
  if (locale !== 'en') return message;
  if (HISTORY_ERROR_EN_MAP[message]) return HISTORY_ERROR_EN_MAP[message];
  if (/[\u4e00-\u9fff]/.test(String(message))) {
    return 'Unable to read analysis history record (refresh and try again).';
  }
  return String(message);
}

const CRITERIA_EN = {
  mtf: '30 lp/mm T/S; exact sample or linear interpolation',
  wavefront: 'RMS ≤ 1/14 λ & Est. Strehl ≥ 0.80 over active fields',
  spot: 'Diagnostic data (INFO — Airy comparison is not a pass/fail gate)',
  ray_fan: 'Diagnostic data (INFO — transverse ray fan aberrations)',
  seidel: 'Third-order Seidel aberration decomposition',
  huygens_psf: 'Huygens-Fresnel point spread function',
  chromatic_focal_shift: 'Paraxial chromatic focal shift vs wavelength',
  through_focus_mtf: 'Through-focus MTF at 30 lp/mm',
  footprint: 'Surface beam footprint distribution',
};

const CRITERIA_ZH = {
  mtf: '30 lp/mm 切向/弧矢（精确采样或线性插值）',
  wavefront: '活动视场 RMS ≤ 1/14 λ 且马雷夏尔 Strehl ≥ 0.80',
  spot: '诊断参考（INFO — 点列斑与艾里斑对比不作验收门禁）',
  ray_fan: '诊断参考（INFO — 垂轴光线扇像差）',
  seidel: '三阶塞德尔像差分解',
  huygens_psf: '惠更斯-菲涅耳点扩散函数（PSF）',
  chromatic_focal_shift: '近轴色焦移（随波长变化）',
  through_focus_mtf: '30 lp/mm 离焦 MTF',
  footprint: '各表面光束足迹分布',
};

export function localizeVerdictCriteria(verdict, isEn, isSimulated = false) {
  const raw = String(verdict?.criteria || '');
  const key = verdict?.analysis;
  if (!isEn) {
    if (key === 'field_curvature') {
      const zh = /[\u4e00-\u9fff]/.test(raw) ? raw : '|畸变| %；原生 +Y 视场扫描';
      return isSimulated ? zh.replace(/原生/g, '模拟') : zh;
    }
    if (/[\u4e00-\u9fff]/.test(raw)) {
      return isSimulated ? raw.replace(/原生/g, '模拟') : raw;
    }
    return CRITERIA_ZH[key] || raw;
  }
  if (key === 'field_curvature') {
    return isSimulated ? '|Distortion| %; simulated +Y field scan' : '|Distortion| %; native +Y field scan';
  }
  return CRITERIA_EN[key] || raw;
}

export function localizeCoverageWarning(warning, isEn) {
  const raw = String(warning || '');
  if (!raw || !isEn) return raw;
  if (/仅覆盖所选视场|未覆盖全部视场|所选视场/.test(raw)) {
    return 'Partial field coverage — active fields only';
  }
  if (/[\u4e00-\u9fff]/.test(raw)) {
    return 'Partial optical coverage notice (inspect raw evidence)';
  }
  return raw;
}

const isFin = (v) => typeof v === 'number' && Number.isFinite(v);

function computeMetricDelta(a, b, { lowerIsBetter = false, absMode = false, eps = 1e-6 } = {}) {
  if (!isFin(a) || !isFin(b)) {
    return {
      a: isFin(a) ? a : null,
      b: isFin(b) ? b : null,
      delta: null,
      pct: null,
      direction: 'na',
    };
  }
  const valA = absMode ? Math.abs(a) : a;
  const valB = absMode ? Math.abs(b) : b;
  const delta = b - a;
  const magDelta = valB - valA;
  const pct = Math.abs(valA) > eps ? (magDelta / Math.abs(valA)) * 100 : null;
  let direction = 'unchanged';
  if (Math.abs(magDelta) > eps) {
    const better = lowerIsBetter ? magDelta < 0 : magDelta > 0;
    direction = better ? 'improved' : 'regressed';
  }
  return { a, b, delta, pct, direction };
}

function extractSnapshot(result) {
  const q = qualityMetrics(result);
  const h = historicalMetrics(result);
  const rms = isFin(h.rms) ? h.rms : (isFin(q.worstWavefrontRms) ? q.worstWavefrontRms : null);
  const strehl = isFin(h.strehl)
    ? h.strehl
    : (isFin(rms) ? Math.max(0, Math.exp(-Math.pow(2 * Math.PI * rms, 2))) : null);
  const mtf30 = isFin(h.mtf) ? h.mtf : (isFin(q.minMtf30) ? q.minMtf30 : null);
  const maxDistortion = isFin(q.maxDistortion) ? q.maxDistortion : null;
  return {
    rms,
    strehl,
    mtf30,
    maxDistortion,
    fields: q.fields || [],
    perField: q.perField || {},
  };
}

/**
 * Compute quantitative A -> B deltas across aggregate KPIs and per-field optical metrics.
 */
export function computeAnalysisComparison(resultA, resultB) {
  if (!resultA || !resultB) return null;
  const snapA = extractSnapshot(resultA);
  const snapB = extractSnapshot(resultB);

  const summary = {
    wavefrontRms: computeMetricDelta(snapA.rms, snapB.rms, { lowerIsBetter: true }),
    strehl: computeMetricDelta(snapA.strehl, snapB.strehl, { lowerIsBetter: false }),
    mtf30: computeMetricDelta(snapA.mtf30, snapB.mtf30, { lowerIsBetter: false }),
    maxDistortion: computeMetricDelta(snapA.maxDistortion, snapB.maxDistortion, { lowerIsBetter: true, absMode: true }),
  };

  const fieldSet = new Set([...(snapA.fields || []), ...(snapB.fields || [])]);
  const sortedFields = [...fieldSet].sort((x, y) => x - y);
  const fields = sortedFields.map((fIdx) => {
    const rowA = snapA.perField[fIdx] || {};
    const rowB = snapB.perField[fIdx] || {};
    return {
      field: fIdx,
      wavefrontRms: computeMetricDelta(rowA.wavefrontRms, rowB.wavefrontRms, { lowerIsBetter: true }),
      strehl: computeMetricDelta(rowA.strehl, rowB.strehl, { lowerIsBetter: false }),
      mtf30: computeMetricDelta(rowA.mtf30, rowB.mtf30, { lowerIsBetter: false }),
      spotRms: computeMetricDelta(rowA.spotRms, rowB.spotRms, { lowerIsBetter: true }),
    };
  });

  return {
    revA: resultA.source?.model_revision ?? null,
    revB: resultB.source?.model_revision ?? null,
    summary,
    fields,
  };
}

export function formatComparisonAgentPrompt(resultA, resultB, comparison, locale = 'zh') {
  const isEn = locale === 'en';
  const comp = comparison || computeAnalysisComparison(resultA, resultB);
  if (!comp) return '';
  const { wavefrontRms, strehl, mtf30, maxDistortion } = comp.summary;
  const revA = comp.revA ?? '?';
  const revB = comp.revB ?? '?';
  const fieldLines = comp.fields.map((row) => (
    `F${row.field}: WFE ${fmtFixed(row.wavefrontRms.a, 4)}→${fmtFixed(row.wavefrontRms.b, 4)}λ (${fmtSigned(row.wavefrontRms.delta, 4)}), `
    + `Strehl ${fmtFixed(row.strehl.a, 3)}→${fmtFixed(row.strehl.b, 3)}, `
    + `MTF@30 ${fmtFixed(row.mtf30.a, 3)}→${fmtFixed(row.mtf30.b, 3)}`
  )).join('; ');

  if (isEn) {
    return `Analyze the A→B optical revision change from r${revA} to r${revB}:\n`
      + `- Wavefront RMS: ${fmtFixed(wavefrontRms.a, 4)} → ${fmtFixed(wavefrontRms.b, 4)} λ (Δ ${fmtSigned(wavefrontRms.delta, 4)} λ)\n`
      + `- Est. Strehl: ${fmtFixed(strehl.a, 3)} → ${fmtFixed(strehl.b, 3)} (Δ ${fmtSigned(strehl.delta, 3)})\n`
      + `- Min MTF@30: ${fmtFixed(mtf30.a, 3)} → ${fmtFixed(mtf30.b, 3)} (Δ ${fmtSigned(mtf30.delta, 3)})\n`
      + `- Max Distortion: ${fmtFixed(maxDistortion.a, 2)}% → ${fmtFixed(maxDistortion.b, 2)}% (Δ ${fmtSigned(maxDistortion.delta, 2)}%)\n`
      + (fieldLines ? `- Per-field: ${fieldLines}\n` : '')
      + `Identify which aberrations improved or regressed and recommend the next optimization step.`;
  }
  return `请分析镜头从修订 r${revA} 到 r${revB} 的像质 A→B 变化：\n`
    + `- 最差波前 RMS：${fmtFixed(wavefrontRms.a, 4)} → ${fmtFixed(wavefrontRms.b, 4)} λ（Δ ${fmtSigned(wavefrontRms.delta, 4)} λ）\n`
    + `- Strehl 估计：${fmtFixed(strehl.a, 3)} → ${fmtFixed(strehl.b, 3)}（Δ ${fmtSigned(strehl.delta, 3)}）\n`
    + `- 最低 MTF@30：${fmtFixed(mtf30.a, 3)} → ${fmtFixed(mtf30.b, 3)}（Δ ${fmtSigned(mtf30.delta, 3)}）\n`
    + `- 最大几何畸变：${fmtFixed(maxDistortion.a, 2)}% → ${fmtFixed(maxDistortion.b, 2)}%（Δ ${fmtSigned(maxDistortion.delta, 2)}%）\n`
    + (fieldLines ? `- 分视场变化：${fieldLines}\n` : '')
    + `请定位哪些像差改善或退化，并给出下一步优化与公差平衡建议。`;
}
