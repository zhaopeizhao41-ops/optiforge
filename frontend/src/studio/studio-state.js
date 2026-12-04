import { powerScaleToInverseMeters } from './optical-metrics.js';

export const STUDIO_PREFS_KEY = 'optiforge-studio-prefs-v2';

export const VIEWS = ['layout', 'analysis', 'workflow', 'deliverables'];

export const VIEW_LABELS = {
  layout: '光路',
  analysis: '像质',
  workflow: '流程',
  deliverables: '交付',
};

export const PAGE_TO_VIEW = {
  design: 'layout',
  analysis: 'analysis',
  workflow: 'workflow',
};

export const DEFAULT_PREFS = {
  inspectorOpen: true,
  ldeOpen: false,
  agentOpen: false,
};

export function loadStudioPrefs(storage = globalThis.localStorage) {
  if (!storage) return { ...DEFAULT_PREFS };
  try {
    const raw = storage.getItem(STUDIO_PREFS_KEY);
    if (!raw) return { ...DEFAULT_PREFS };
    const parsed = JSON.parse(raw);
    return {
      inspectorOpen: typeof parsed?.inspectorOpen === 'boolean' ? parsed.inspectorOpen : DEFAULT_PREFS.inspectorOpen,
      ldeOpen: typeof parsed?.ldeOpen === 'boolean' ? parsed.ldeOpen : DEFAULT_PREFS.ldeOpen,
      agentOpen: typeof parsed?.agentOpen === 'boolean' ? parsed.agentOpen : DEFAULT_PREFS.agentOpen,
    };
  } catch {
    return { ...DEFAULT_PREFS };
  }
}

export function saveStudioPrefs(prefs, storage = globalThis.localStorage) {
  if (!storage) return false;
  try {
    storage.setItem(STUDIO_PREFS_KEY, JSON.stringify({
      inspectorOpen: Boolean(prefs?.inspectorOpen),
      ldeOpen: Boolean(prefs?.ldeOpen),
      agentOpen: Boolean(prefs?.agentOpen),
    }));
    return true;
  } catch {
    return false;
  }
}

export const AGENT_WIDTH_KEY = 'optiforge-studio-agent-width-v1';
export const DEFAULT_AGENT_WIDTH = 420;
export const MIN_AGENT_WIDTH = 340;
export const MAX_AGENT_WIDTH = 720;

export function clampAgentWidth(width, viewportWidth = null) {
  const n = Number(width);
  const dynamicMax = (typeof viewportWidth === 'number' && Number.isFinite(viewportWidth) && viewportWidth > 0)
    ? Math.max(MIN_AGENT_WIDTH, Math.min(MAX_AGENT_WIDTH, Math.floor(viewportWidth - 420)))
    : MAX_AGENT_WIDTH;
  if (!Number.isFinite(n)) return Math.min(DEFAULT_AGENT_WIDTH, dynamicMax);
  return Math.round(Math.max(MIN_AGENT_WIDTH, Math.min(dynamicMax, n)));
}

export function loadAgentDrawerWidth(storage = globalThis.localStorage) {
  if (!storage) return DEFAULT_AGENT_WIDTH;
  try {
    const raw = storage.getItem(AGENT_WIDTH_KEY);
    return raw ? clampAgentWidth(Number(raw)) : DEFAULT_AGENT_WIDTH;
  } catch {
    return DEFAULT_AGENT_WIDTH;
  }
}

export function saveAgentDrawerWidth(width, storage = globalThis.localStorage) {
  if (!storage) return false;
  try {
    storage.setItem(AGENT_WIDTH_KEY, String(clampAgentWidth(width)));
    return true;
  } catch {
    return false;
  }
}

export const VIEWPORT_MODE_KEY = 'optiforge-studio-viewport-mode-v1';

export function loadViewportMode(storage = globalThis.localStorage) {
  if (!storage) return '2d';
  try {
    return storage.getItem(VIEWPORT_MODE_KEY) === '3d' ? '3d' : '2d';
  } catch {
    return '2d';
  }
}

export function saveViewportMode(mode, storage = globalThis.localStorage) {
  if (!storage) return false;
  try {
    storage.setItem(VIEWPORT_MODE_KEY, mode === '3d' ? '3d' : '2d');
    return true;
  } catch {
    return false;
  }
}

export const OPTICAL_SLASH_COMMANDS = [
  {
    cmd: '/dfm',
    labelZh: 'DFM 制造红线诊断',
    labelEn: 'DFM Manufacturability Audit',
    promptZh: '请结合当前镜头处方与 DFM 体检结果，逐项核对中心厚、净口径+1mm 边缘厚、Karow 定心因子 Z、陡度比及空气间隙，并给出低风险改进建议。',
    promptEn: 'Audit the active lens prescription against DFM rules (CT, ET at CA+1mm, Karow Z, steepness ratio, and air gaps) and propose safe fixes.',
  },
  {
    cmd: '/mtf',
    labelZh: '像质与 MTF 短板分析',
    labelEn: 'MTF & Wavefront Bottleneck Analysis',
    promptZh: '请解读当前系统的 RMS 波前误差、Strehl 比与 30 lp/mm MTF，区分球差/彗差/像散/色差主导项，并给出针对性校正思路。',
    promptEn: 'Analyze current RMS wavefront error, Strehl ratio, and 30 lp/mm MTF. Identify dominant aberrations (spherical/coma/astigmatism/chromatic) and mitigation steps.',
  },
  {
    cmd: '/optimize',
    labelZh: '四阶段评价函数策略',
    labelEn: '4-Stage Merit Function Plan',
    promptZh: '请按 OptiForge 四阶段渐进优化路径（曲率→厚度与硬边界→波前/换玻→公差钝化），为当前镜头生成评价函数边界操作数清单（MNCA/MXCA/MNEA/MNEG/RAID）。',
    promptEn: 'Propose a 4-stage progressive optimization strategy and boundary operand matrix (MNCA/MXCA/MNEA/MNEG/RAID) for this lens.',
  },
  {
    cmd: '/glass',
    labelZh: '首选玻璃替换与复消色差',
    labelEn: 'Glass Substitution & APO Review',
    promptZh: '请检查当前镜头材料组合的阿贝数配对与二级光谱平衡，建议 CDGM / Schott 工业优选替代玻璃并说明耐候与成本权衡。',
    promptEn: 'Review current glass pairings (nd/Vd & secondary spectrum) and suggest preferred Schott/CDGM substitutes with cost and durability trade-offs.',
  },
  {
    cmd: '/tolerance',
    labelZh: '公差敏感度与蒙特卡洛方案',
    labelEn: 'Tolerance & Monte Carlo Plan',
    promptZh: '请为当前镜头制定逐面制造公差预算（曲率光圈 N/ΔN、中心厚、偏心、倾斜与补偿器），并指出最敏感表面与钝化建议。',
    promptEn: 'Design a surface-by-surface tolerance budget (fringes N/ΔN, thickness, decenter, tilt, compensators) and identify high-sensitivity elements.',
  },
  {
    cmd: '/drawing',
    labelZh: 'GB/T 13323 / ISO 10110 出图核对',
    labelEn: 'Fabrication Drawing Spec Check',
    promptZh: '请核对当前镜头出图所需的外径机械余量（MEMA）、凹面平直台阶（Flat Land）与凸面相切锥面支撑条件，准备标准单体系光学工程图参数。',
    promptEn: 'Verify mechanical outer diameter margin (MEMA), concave flat land vs convex conical seat rules, and single-standard optical drawing specs.',
  },
  {
    cmd: '/step',
    labelZh: '光机装配与 STEP 导出前检',
    labelEn: 'Optomech & STEP Pre-Export Check',
    promptZh: '请核对镜筒装配方向（单向落入式一体止口优先）、隔圈光线包络净空、轴向公差防挂台余量及 -10~+50°C 热膨胀间隙。',
    promptEn: 'Check barrel drop-in direction, monolithic stop shoulder eligibility, 3D ray-envelope clearance, axial stack-up margin, and thermal expansion clearance.',
  },
  {
    cmd: '/compare',
    labelZh: '对比历史像质修订 (A→B)',
    labelEn: 'Compare A→B Analysis Revisions',
    promptZh: '请对比最近两次像质分析修订的波前 RMS、Strehl、MTF@30 与畸变变化，指出哪些视场改善或退化，并定位引发变化的镜面参数。',
    promptEn: 'Compare the latest two analysis revisions across Wavefront RMS, Strehl, MTF@30, and Distortion. Highlight improved vs regressed fields and trace root surface changes.',
  },
  {
    cmd: '/paraxial',
    labelZh: '逐面近轴光线与光焦度诊断',
    labelEn: 'Per-Surface Paraxial & RAID Audit',
    promptZh: '请逐面审阅当前镜头的近轴边缘光线高度 y、入射角 i（RAID 风险 > 30°/45°）、表面光焦度 φ 与 Petzval 贡献，评估 APO 玻璃力臂与拆片必要性。',
    promptEn: 'Review per-surface paraxial marginal height y, incidence angle i (RAID risk > 30°/45°), surface power φ, and Petzval contribution to evaluate APO glass leverage and element splitting.',
  },
];

export function filterSlashCommands(inputText) {
  const trimmed = String(inputText || '').trimStart();
  if (!trimmed.startsWith('/')) return [];
  const token = trimmed.split(/\s+/)[0].toLowerCase();
  if (trimmed.includes(' ')) return [];
  const query = token.slice(1);
  if (!query) return [...OPTICAL_SLASH_COMMANDS];
  const exactPrefix = [];
  const labelMatch = [];
  for (const item of OPTICAL_SLASH_COMMANDS) {
    if (item.cmd.startsWith(token)) {
      exactPrefix.push(item);
    } else if (
      item.labelEn.toLowerCase().split(/[^a-z0-9]+/).some((w) => w.startsWith(query))
      || item.labelZh.includes(query)
    ) {
      labelMatch.push(item);
    }
  }
  return [...exactPrefix, ...labelMatch];
}

/**
 * Format an Agent chat transcript into clean, shareable engineering Markdown.
 */
export function formatConversationMarkdown(messages = [], { agentName = 'Agent', modelName = '', projectName = '', locale = 'zh' } = {}) {
  const isEn = locale === 'en';
  const header = isEn
    ? `# OptiForge Agent Session (${agentName}${modelName ? ` · ${modelName}` : ''})`
    : `# OptiForge Agent 对话纪要（${agentName}${modelName ? ` · ${modelName}` : ''}）`;
  const lines = [header, ''];
  if (projectName) {
    lines.push(`- **${isEn ? 'Project' : '工程'}**: \`${projectName}\``);
  }
  lines.push(`- **${isEn ? 'Exported' : '导出时间'}**: ${new Date().toISOString()}`);
  lines.push(`- **${isEn ? 'Turns' : '消息数'}**: ${messages.length}`);
  lines.push('', '---', '');

  for (const msg of messages) {
    const roleLabel = msg.role === 'user'
      ? (isEn ? '### User' : '### 用户')
      : `### ${agentName}`;
    lines.push(roleLabel, '');
    if (Array.isArray(msg.tool_calls) && msg.tool_calls.length > 0) {
      const toolNames = msg.tool_calls.map((tc) => `\`${tc.title || tc.name || 'tool'}\` (${tc.status || 'done'})`).join(', ');
      lines.push(`> **${isEn ? 'Tools' : '工具调用'}**: ${toolNames}`, '');
    }
    if (msg.content) {
      lines.push(String(msg.content).trim(), '');
    }
    lines.push('---', '');
  }
  return lines.join('\n').trimEnd() + '\n';
}

/**
 * Build a concise Markdown engineering summary of the active optical prescription,
 * first-order paraxial telemetry, and DFM audit status.
 */
export function formatOpticalSummaryMarkdown({ model = null, telemetry = null, dfm = null, projectName = '', revision = null, locale = 'zh' } = {}) {
  if (!model) return '';
  const isEn = locale === 'en';
  const u = model.units || 'mm';
  const fmt = (v, d = 2) => (typeof v === 'number' && Number.isFinite(v) ? v.toFixed(d) : '—');
  const title = isEn
    ? `## Optical Model Summary: ${model.name || projectName || 'Active Lens'}${revision != null ? ` (r${revision})` : ''}`
    : `## 光学系统摘要：${model.name || projectName || '当前镜头'}${revision != null ? ` (r${revision})` : ''}`;
  const lines = [title, ''];

  if (projectName) lines.push(`- **${isEn ? 'Project' : '工程'}**: \`${projectName}\``);
  lines.push(`- **${isEn ? 'Surfaces / Elements' : '面数 / 透镜片数'}**: ${model.surfaces?.length || 0} / ${telemetry?.elementCount ?? '—'}`);
  if (telemetry?.paraxialEfl != null) {
    lines.push(`- **${isEn ? 'Paraxial EFL / F/#' : '近轴焦距 / 工作 F/#'}**: ${fmt(telemetry.paraxialEfl, 2)} ${u}${telemetry.workingFNumber != null ? ` · F/${fmt(telemetry.workingFNumber, 2)}` : ''}`);
  }
  if (telemetry?.totalTrack != null) {
    lines.push(`- **TOTR / BFL / L/D**: ${fmt(telemetry.totalTrack, 2)} ${u} / ${fmt(telemetry.bfl, 2)} ${u} / ${fmt(telemetry.barrelAspectRatio, 2)}`);
  }
  if (telemetry?.petzvalSum != null) {
    const pScale = powerScaleToInverseMeters(u);
    lines.push(`- **Petzval Σ(φ/n)**: ${(telemetry.petzvalSum * pScale).toFixed(2)} m⁻¹${telemetry.maxIncidenceDeg != null ? ` · **Max |i|**: ${telemetry.maxIncidenceDeg.toFixed(1)}°` : ''}`);
  }
  if (telemetry?.glassesUsed?.length) {
    const pairing = telemetry.glassesUsed.map((g) => `${g.label} ${g.material}${g.elementEfl != null ? ` (f=${g.elementEfl > 0 ? '+' : ''}${g.elementEfl.toFixed(1)})` : ''}`).join(', ');
    lines.push(`- **${isEn ? 'Glass Pairing' : '材料配对'}**: ${pairing}`);
  }
  if (telemetry?.cementedGroups?.length) {
    const grps = telemetry.cementedGroups.map((g) => `${g.label} [${g.elements.join('+')} · f=${g.efl != null ? g.efl.toFixed(1) : '—'} ${u}]`).join(', ');
    lines.push(`- **${isEn ? 'Cemented Groups' : '胶合镜组'}**: ${grps}`);
  }
  if (dfm?.status === 'success' && dfm.summary) {
    lines.push(`- **DFM**: ${dfm.summary.pass} PASS · ${dfm.summary.warn} WARN · ${dfm.summary.critical} CRITICAL`);
  }
  return lines.join('\n') + '\n';
}
