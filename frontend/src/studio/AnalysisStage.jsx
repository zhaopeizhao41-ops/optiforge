import React, { useEffect, useMemo, useRef, useState } from 'react';
import { AnimatePresence, motion } from 'motion/react';
import { ArrowUpRight, ChevronDown, Copy, Download, Focus, Info, MessageSquare, Play, RefreshCw, Settings2 } from 'lucide-react';
import { toast } from 'sonner';
import { Modal } from '../ui.jsx';
import { SurfacePicker } from '../SurfacePicker.jsx';
import { analysisNames, defaultAnalysisSettings } from '../workbench-analysis.js';
import { qualityMetrics } from '../stage-quality-artifact.js';
import AnalysisHistory from '../AnalysisHistory.jsx';
import EChartBox from './EChartBox.jsx';
import { MtfCurveIcon, WavefrontMarkIcon } from './OpticalIcons.jsx';
import { useLocale } from './i18n.js';
import { buildGlassMapOption, computeOpticalTelemetry, isSimulatedEngine, powerScaleToInverseMeters, resolveEngineBadge } from './optical-metrics.js';
import { localizeVerdictCriteria } from './analysis-comparison.js';
import {
  CRAMERI_VIK_GRADIENT,
  WAVE_COLORS_DARK,
  WAVE_COLORS_LIGHT,
  buildMtfOption,
  buildRayFanOption,
  buildSpotOption,
  buildVerticalOpticalOption,
  wavefrontColorRgba,
} from './echarts-options.js';

const TAB_TRANSITION = { duration: 0.22, ease: [0.23, 1, 0.32, 1] };

const ANALYSIS_NAMES_EN = {
  mtf: 'MTF',
  wavefront: 'Wavefront',
  spot: 'Spot Diagram',
  ray_fan: 'Ray Aberration',
  field_curvature: 'Field Curvature & Distortion',
};

const fmt = (v) => {
  if (v === null || v === undefined) return '—';
  const n = Number(v);
  if (!Number.isFinite(n)) return '—';
  if (n === 0) return '0';
  if (Math.abs(n) < 0.0001) return n.toExponential(2);
  return n.toLocaleString(undefined, { maximumSignificantDigits: 4 });
};

const fmtStrehl = (v) => {
  if (v === null || v === undefined) return '—';
  const n = Number(v);
  if (!Number.isFinite(n)) return '—';
  return n < 0.001 ? '< 0.001' : n.toFixed(3);
};

function WavefrontViewer({ item, fields, field, onSelectField, isDark }) {
  const { t } = useLocale();
  const f = item.fields.find((x) => x.field_index === field) || item.fields[0];
  const canvas = useRef(null);
  const pupilBoxRef = useRef(null);
  const [zoom, setZoom] = useState(1);
  const [contours, setContours] = useState(true);
  const [point, setPoint] = useState(null);
  const g = f.grid;

  // Native non-passive wheel zoom listener so scrolling inside the pupil map zooms cleanly without scrolling the page
  useEffect(() => {
    const el = pupilBoxRef.current;
    if (!el) return undefined;
    const onWheel = (e) => {
      if (!e.deltaY || !Number.isFinite(e.deltaY)) return;
      e.preventDefault();
      e.stopPropagation();
      setZoom((v) => Math.min(4, Math.max(1, v * (e.deltaY < 0 ? 1.12 : 0.89))));
    };
    el.addEventListener('wheel', onWheel, { passive: false });
    return () => el.removeEventListener('wheel', onWheel);
  }, []);

  const [minimum, maximum] = useMemo(
    () => g.values.reduce(([lo, hi], row) => row.reduce(([a, b], v) => (Number.isFinite(v) ? [Math.min(a, v), Math.max(b, v)] : [a, b]), [lo, hi]), [Infinity, -Infinity]),
    [g],
  );

  useEffect(() => {
    const c = canvas.current;
    if (!c) return;
    const size = 360;
    const ctx = c.getContext('2d');
    c.width = size;
    c.height = size;
    const image = ctx.createImageData(size, size);
    const span = maximum - minimum || 1;
    const step = span > 0.6 ? 0.25 : 0.1;

    const fieldValues = new Float32Array(size * size);
    const fieldAlpha = new Float32Array(size * size);

    for (let py = 0; py < size; py++) {
      const nyNorm = 1 - ((py + 0.5) / size) * 2;
      const gyF = ((size - 1 - py + 0.5) / size) * (g.ny - 1);
      const y0 = Math.min(g.ny - 1, Math.max(0, Math.floor(gyF)));
      const y1 = Math.min(g.ny - 1, y0 + 1);
      const fy = gyF - y0;

      for (let px = 0; px < size; px++) {
        const nxNorm = ((px + 0.5) / size) * 2 - 1;
        const rNorm = Math.hypot(nxNorm, nyNorm);
        const idx = py * size + px;
        if (rNorm > 1.0) {
          fieldAlpha[idx] = 0;
          continue;
        }
        const gxF = ((px + 0.5) / size) * (g.nx - 1);
        const x0 = Math.min(g.nx - 1, Math.max(0, Math.floor(gxF)));
        const x1 = Math.min(g.nx - 1, x0 + 1);
        const fx = gxF - x0;

        const samples = [
          [g.valid_mask[y0]?.[x0] ? g.values[y0][x0] : NaN, (1 - fx) * (1 - fy)],
          [g.valid_mask[y0]?.[x1] ? g.values[y0][x1] : NaN, fx * (1 - fy)],
          [g.valid_mask[y1]?.[x0] ? g.values[y1][x0] : NaN, (1 - fx) * fy],
          [g.valid_mask[y1]?.[x1] ? g.values[y1][x1] : NaN, fx * fy],
        ];
        let wSum = 0;
        let vSum = 0;
        for (const [val, w] of samples) {
          if (Number.isFinite(val)) {
            wSum += w;
            vSum += val * w;
          }
        }
        if (wSum <= 0.05) {
          fieldAlpha[idx] = 0;
          continue;
        }
        fieldValues[idx] = vSum / wSum;
        const edgeFeather = rNorm > 0.985 ? Math.max(0, (1.0 - rNorm) / 0.015) : 1;
        fieldAlpha[idx] = edgeFeather;
      }
    }

    for (let py = 0; py < size; py++) {
      for (let px = 0; px < size; px++) {
        const idx = py * size + px;
        const alpha = fieldAlpha[idx];
        if (alpha <= 0) continue;

        const val = fieldValues[idx];
        const tNorm = (val - minimum) / span;
        let [r, gr, b] = wavefrontColorRgba(tNorm);

        if (contours) {
          const right = px + 1 < size && fieldAlpha[idx + 1] > 0.5 ? fieldValues[idx + 1] : val;
          const down = py + 1 < size && fieldAlpha[idx + size] > 0.5 ? fieldValues[idx + size] : val;
          const grad = Math.hypot(right - val, down - val) / step;
          const phase = val / step;
          const dist = Math.abs(phase - Math.round(phase));
          const aaWidth = Math.max(grad * 1.35, 0.055);
          if (dist < aaWidth) {
            const fringeWeight = (1 - dist / aaWidth) * 0.34;
            r = Math.round(r * (1 - fringeWeight));
            gr = Math.round(gr * (1 - fringeWeight));
            b = Math.round(b * (1 - fringeWeight));
          }
        }

        const dest = idx * 4;
        image.data[dest] = r;
        image.data[dest + 1] = gr;
        image.data[dest + 2] = b;
        image.data[dest + 3] = Math.round(alpha * 255);
      }
    }

    ctx.putImageData(image, 0, 0);
    setZoom(1);
    setPoint(null);
  }, [g, minimum, maximum, contours]);

  const exportWavefrontPng = () => {
    const c = canvas.current;
    if (!c) return;
    try {
      const a = document.createElement('a');
      a.href = c.toDataURL('image/png');
      a.download = `optiforge_wavefront_F${f.field_index}.png`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      toast.success(t('analysis.exported_png'));
    } catch { /* ignore */ }
  };

  const rmsPass = g.rms_waves <= 0.0714;
  const pvPass = g.pv_waves <= 0.25;
  const strehlPass = g.strehl_estimate >= 0.8;
  const reticleStroke = isDark ? 'rgba(241, 244, 248, 0.26)' : 'rgba(15, 23, 42, 0.24)';
  const reticleSub = isDark ? 'rgba(241, 244, 248, 0.14)' : 'rgba(15, 23, 42, 0.14)';

  return (
    <div className="instrument-sheet">
      <div className="px-4 py-2.5 border-b border-[var(--st-line)] flex items-center justify-between flex-wrap gap-2">
        <div className="flex items-center gap-1.5 flex-wrap">
          <WavefrontMarkIcon size={14} className="text-[var(--st-muted)] mr-0.5" />
          {fields.map((idx) => (
            <button
              key={idx}
              type="button"
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => onSelectField(idx)}
              className={`chip-btn ${f.field_index === idx ? 'is-active' : 'is-subtle-active'}`}
            >
              F{idx}
            </button>
          ))}
          <span className="ml-2 text-[11.5px] text-[var(--st-muted)] font-mono-tech">
            λ={f.wavelength_um} μm · {g.nx}×{g.ny}
          </span>
        </div>
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onMouseDown={(e) => e.preventDefault()}
            className={`chip-btn ${contours ? 'is-active' : 'is-subtle-active'}`}
            onClick={() => setContours((v) => !v)}
          >
            {t('analysis.fringes')}
          </button>
          <button type="button" onMouseDown={(e) => e.preventDefault()} className="chip-btn is-subtle-active" title={t('analysis.reset_zoom')} onClick={() => setZoom(1)}>
            <Focus size={13} /> {t('analysis.reset_zoom')} ({Math.round(zoom * 100)}%)
          </button>
          <button type="button" onMouseDown={(e) => e.preventDefault()} className="icon-btn" title={t('analysis.export_png')} onClick={exportWavefrontPng}>
            <Download size={13} />
          </button>
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-[1fr_292px] divide-y lg:divide-y-0 lg:divide-x divide-[var(--st-line)]">
        <div className="p-5 flex items-center justify-center gap-6 bg-[var(--inst-plot-bg)]">
          <div
            ref={pupilBoxRef}
            data-testid="wavefront-pupil-box"
            data-wf-zoom={zoom.toFixed(3)}
            className="relative w-[332px] h-[332px] rounded-xl bg-[var(--st-bg)] border border-[var(--st-line)] overflow-hidden flex items-center justify-center select-none"
          >
            <canvas
              ref={canvas}
              className="w-[266px] h-[266px] cursor-crosshair transition-transform duration-100"
              style={{ transform: `scale(${zoom})`, imageRendering: 'auto' }}
              onPointerMove={(e) => {
                const b = e.currentTarget.getBoundingClientRect();
                const nx = Math.min(g.nx - 1, Math.max(0, Math.floor(((e.clientX - b.left) / b.width) * g.nx)));
                const ny = Math.min(g.ny - 1, Math.max(0, g.ny - 1 - Math.floor(((e.clientY - b.top) / b.height) * g.ny)));
                const px = ((e.clientX - b.left) / b.width) * 2 - 1;
                const py = 1 - ((e.clientY - b.top) / b.height) * 2;
                setPoint(g.valid_mask[ny]?.[nx] ? { px, py, value: g.values[ny][nx] } : null);
              }}
              onPointerLeave={() => setPoint(null)}
            />
            <svg viewBox="0 0 100 100" className="pointer-events-none absolute inset-0 w-full h-full">
              <circle cx="50" cy="50" r="40.1" fill="none" stroke={reticleStroke} strokeWidth="0.65" />
              <circle cx="50" cy="50" r="28.4" fill="none" stroke={reticleSub} strokeWidth="0.45" strokeDasharray="1.4 1.6" />
              <circle cx="50" cy="50" r="20.0" fill="none" stroke={reticleSub} strokeWidth="0.45" strokeDasharray="1.4 1.6" />
              <line x1="10" y1="50" x2="90" y2="50" stroke={reticleSub} strokeWidth="0.45" />
              <line x1="50" y1="10" x2="50" y2="90" stroke={reticleSub} strokeWidth="0.45" />
            </svg>
            <span className="pointer-events-none absolute top-2.5 left-1/2 -translate-x-1/2 text-[10px] font-mono-tech text-[var(--st-muted)]">+Py</span>
            <span className="pointer-events-none absolute right-2.5 top-1/2 -translate-y-1/2 text-[10px] font-mono-tech text-[var(--st-muted)]">+Px</span>
          </div>

          <div className="flex items-stretch gap-2.5 h-[284px]">
            <div className="w-3 rounded-sm border border-[var(--st-line)]" style={{ background: CRAMERI_VIK_GRADIENT }} />
            <div className="flex flex-col justify-between text-[11px] font-mono-tech text-[var(--st-muted)] py-0.5">
              <span>{maximum >= 0 ? `+${fmt(maximum)}` : fmt(maximum)} λ</span>
              <span>{fmt((maximum + (maximum + minimum) / 2) / 2)} λ</span>
              <span>{fmt((maximum + minimum) / 2)} λ</span>
              <span>{fmt((minimum + (maximum + minimum) / 2) / 2)} λ</span>
              <span>{fmt(minimum)} λ</span>
            </div>
          </div>
        </div>

        <div className="flex flex-col justify-between divide-y divide-[var(--st-line)]">
          <div className="divide-y divide-[var(--st-line)]">
            {[
              [t('analysis.rms_wavefront'), `${fmt(g.rms_waves)} λ`, 'Maréchal ≤ 0.0714 λ', rmsPass],
              [t('analysis.pv_wavefront'), `${fmt(g.pv_waves)} λ`, 'Rayleigh ≤ 0.25 λ', pvPass],
              [t('analysis.strehl_ratio'), fmtStrehl(g.strehl_estimate), t('analysis.diffraction_limit'), strehlPass],
            ].map(([label, value, rule, ok]) => (
              <div key={label} className="px-4 py-3.5 flex items-center justify-between gap-3">
                <div>
                  <div className="text-[11.5px] text-[var(--st-muted)]">{label}</div>
                  <div className="text-[19px] font-semibold font-mono-tech mt-0.5">{value}</div>
                  <div className="text-[10.5px] font-mono-tech text-[var(--st-muted)] mt-0.5">{rule}</div>
                </div>
                <span className={`badge-status ${ok ? 'badge-pass' : 'badge-warn'}`}>
                  <span className={`status-dot ${ok ? 'dot-pass' : 'dot-warn'}`} />
                  {ok ? 'PASS' : 'WARN'}
                </span>
              </div>
            ))}
          </div>

          <div className="px-4 py-3 bg-[var(--st-soft)]/50 text-[11.5px] font-mono-tech text-[var(--st-muted)]">
            {point
              ? `(${point.px.toFixed(2)}, ${point.py.toFixed(2)}) · OPD ${fmt(point.value)} λ`
              : t('analysis.hover_opd')}
          </div>
        </div>
      </div>
    </div>
  );
}

function SettingsModal({ model, settings, onChange, onClose }) {
  const { locale, t } = useLocale();
  const isEn = locale === 'en';
  const [draft, setDraft] = useState(settings);
  const put = (k, v) => setDraft((s) => ({ ...s, [k]: v }));
  const toggle = (key, value) => put(key, draft[key].includes(value) ? draft[key].filter((v) => v !== value) : [...draft[key], value]);

  return (
    <Modal title={t('analysis.settings')} className="analysis-settings" onClose={onClose}>
      <fieldset><legend>{isEn ? 'Analyses' : '分析项'}</legend><div className="analysis-checks">
        {Object.entries(analysisNames).map(([k, label]) => (
          <label key={k}><input type="checkbox" checked={draft.analyses.includes(k)} onChange={() => toggle('analyses', k)} />{isEn ? (ANALYSIS_NAMES_EN[k] || label) : label}</label>
        ))}
      </div></fieldset>
      <fieldset><legend>{isEn ? 'Fields (1–5)' : '视场 (1–5)'}</legend><div className="analysis-checks">
        {(model.trace_fields || model.fields).filter((f) => !f.ignore && f.is_active !== false).map((f) => (
          <label key={f.index}><input type="checkbox" checked={draft.fields.includes(f.index)} onChange={() => toggle('fields', f.index)} />F{f.index}</label>
        ))}
      </div></fieldset>
      <div className="analysis-setting-grid">
        <div className="analysis-setting-picker"><span>MTF</span>
          <SurfacePicker label="MTF" value={draft.sample_size} options={[128, 256, 512].map((n) => ({ value: `${n}x${n}`, label: `${n}x${n}` }))} onChange={(v) => put('sample_size', v)} />
        </div>
        <label>Max Freq (lp/mm)<input type="number" min=".001" max="100000" value={draft.max_frequency} onChange={(e) => put('max_frequency', Number(e.target.value))} /></label>
        <div className="analysis-setting-picker"><span>{isEn ? 'Wavefront' : '波前网格'}</span>
          <SurfacePicker label="Wavefront" value={draft.wavefront_size} options={[128, 256].map((v) => ({ value: v, label: `${v}×${v}` }))} onChange={(v) => put('wavefront_size', v)} />
        </div>
        <div className="analysis-setting-picker"><span>{isEn ? 'Spot Rings' : '点列环数'}</span>
          <SurfacePicker label="Rings" value={draft.spot_rings} options={[3, 6, 9, 12].map((v) => ({ value: v, label: String(v) }))} onChange={(v) => put('spot_rings', v)} />
        </div>
      </div>
      <details><summary>{isEn ? 'Quality Gates' : '验收门禁'}<ChevronDown size={15} /></summary><div className="analysis-setting-grid">
        <label>30 lp/mm MTF ≥<input type="number" min="0" max="1" step=".01" value={draft.mtf_min_at_30lp_mm ?? ''} onChange={(e) => put('mtf_min_at_30lp_mm', e.target.value === '' ? null : Number(e.target.value))} /></label>
        <label>Max Dist % ≤<input type="number" min="0" value={draft.distortion_max_pct ?? ''} onChange={(e) => put('distortion_max_pct', e.target.value === '' ? null : Number(e.target.value))} /></label>
      </div></details>
      <button
        type="button"
        className="analysis-run chip-btn is-active justify-center h-9 disabled:opacity-45"
        disabled={!draft.analyses.length || !draft.fields.length}
        onClick={() => {
          if (!draft.analyses.length || !draft.fields.length) return;
          onChange(draft);
          onClose();
          toast.success(t('analysis.applied_toast'));
        }}
      >
        {t('analysis.apply')}
      </button>
    </Modal>
  );
}

const PARAXIAL_SKIP_REASON_MAP = {
  zh: {
    no_refractive_elements: '模型不含折射玻璃元件，无法执行共轴折射近轴追迹。',
    non_standard_surface: '模型包含非共轴或非标准面型（如 CoordinateBreak、Paraxial、光栅），共轴近轴追迹已自动跳过以避免误报。',
    mirror_surface: '模型包含反射镜（MIRROR）面型，纯折射近轴追迹已跳过。',
    unknown_glass: '模型包含未收录在 Schott / CDGM 目录中的自定义材料，无法确定 d 光折射率。',
    unknown_object_medium: '物方介质为未知自定义材料，无法确定初始折射率。',
    non_finite_thickness: '存在非有限厚度参数，无法完成近轴传递计算。',
  },
  en: {
    no_refractive_elements: 'Model contains no refractive glass elements for coaxial paraxial tracing.',
    non_standard_surface: 'Model contains non-coaxial or non-standard surface types (e.g. CoordinateBreak, Paraxial, Grating); coaxial paraxial trace skipped to avoid invalid numbers.',
    mirror_surface: 'Model contains reflective (MIRROR) surfaces; refractive-only paraxial trace skipped.',
    unknown_glass: 'Model uses custom glass not present in the built-in Schott / CDGM catalog, so d-line refractive index is unknown.',
    unknown_object_medium: 'Object-space medium is an unrecognized custom material.',
    non_finite_thickness: 'Non-finite surface thickness prevents paraxial transfer computation.',
  },
};

export default function AnalysisStage({
  sync,
  analysis,
  resolvedTheme,
  tab,
  setTab,
  field,
  setField,
  onAskAgent = null,
  onJumpToSurface = null,
  openHistoryRequest = null,
}) {
  const { locale, t } = useLocale();
  const isEn = locale === 'en';
  const isDark = resolvedTheme === 'dark';
  const model = sync.engine?.snapshot?.model;
  const identity = `${sync.engine?.service_instance_id}:${sync.engine?.model_id}`;
  const [draft, setDraft] = useState(null);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [sourceOpen, setSourceOpen] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [mtfFieldMode, setMtfFieldMode] = useState('all');
  const [showT, setShowT] = useState(true);
  const [showS, setShowS] = useState(true);

  useEffect(() => {
    if (openHistoryRequest?.seq) setHistoryOpen(true);
  }, [openHistoryRequest]);

  const mtfChartRef = useRef(null);
  const rayTChartRef = useRef(null);
  const fieldCurvChartRef = useRef(null);
  const glassMapChartRef = useRef(null);

  const r = analysis.result;
  const simulatedRun = isSimulatedEngine(r?.engine, sync.demoMode);
  const analysisEngineBadge = resolveEngineBadge(r?.engine, sync.engineBackend, sync.demoMode);
  const settings = draft?.identity === identity ? draft.settings : r?.settings || (model ? defaultAnalysisSettings(model) : null);
  const busy = ['running', 'queued'].includes(analysis.status);
  const resultFields = r?.settings.fields || [];
  const currentField = resultFields.includes(field) ? field : resultFields[0];
  const item = r?.items[tab];
  const notice = analysis.blocked || analysis.error;

  const telemetry = useMemo(() => computeOpticalTelemetry(model, null), [model]);
  const powerScale = powerScaleToInverseMeters(telemetry?.units || model?.units || 'mm');
  const glassMapOption = useMemo(
    () => (tab === 'glass_map' ? buildGlassMapOption(telemetry?.glassesUsed || [], { isDark, locale }) : null),
    [tab, telemetry, isDark, locale],
  );

  const metrics = useMemo(() => (r ? qualityMetrics(r) : null), [r]);
  const strehlEst = useMemo(() => {
    const w = metrics?.worstWavefrontRms;
    return Number.isFinite(w) ? Math.max(0, Math.exp(-Math.pow(2 * Math.PI * w, 2))) : null;
  }, [metrics]);

  const mtfOption = useMemo(() => (tab === 'mtf' && item?.status === 'success'
    ? buildMtfOption(item, {
      selectedField: mtfFieldMode,
      maxFrequency: r.settings.max_frequency || 100,
      threshold30: r.settings.mtf_min_at_30lp_mm,
      showT,
      showS,
      isDark,
    })
    : null), [tab, item, mtfFieldMode, r?.settings, showT, showS, isDark]);

  const spotFields = r?.items?.spot?.fields || [];
  const spotWaves = spotFields[0]?.series || [];
  const wavePalette = isDark ? WAVE_COLORS_DARK : WAVE_COLORS_LIGHT;

  const rayCurves = useMemo(() => (item?.curves || []).filter((c) => !c.field_index || c.field_index === currentField), [item, currentField]);
  const rayHalf = useMemo(() => {
    const ys = rayCurves.flatMap((c) => c.y || []).filter(Number.isFinite);
    return ys.length ? Number((Math.max(1, ...ys.map(Math.abs)) * 1.15).toPrecision(3)) : 20;
  }, [rayCurves]);

  const fieldCurvOption = useMemo(() => (tab === 'field_curvature' && item?.status === 'success'
    ? buildVerticalOpticalOption((item.curves || []).filter((c) => c.kind !== 'distortion'), {
      xLabel: 'Focus Shift (mm)',
      yLabel: '+Y Field',
      isDark,
    })
    : null), [tab, item, isDark]);

  const distortionOption = useMemo(() => (tab === 'field_curvature' && item?.status === 'success'
    ? buildVerticalOpticalOption((item.curves || []).filter((c) => c.kind === 'distortion'), {
      xLabel: 'F-Tan(θ) Distortion (%)',
      yLabel: '+Y Field',
      isDark,
    })
    : null), [tab, item, isDark]);

  const exportRef = (chartRefObj, name) => {
    const ok = chartRefObj.current?.exportPng(`optiforge_${name}.png`, isDark ? '#0f1114' : '#ffffff');
    if (ok) toast.success(t('analysis.exported_png'));
  };

  const copySummaryMarkdown = async () => {
    if (!r || !metrics) return;
    const engineTag = analysisEngineBadge.longLabel;
    const lines = [
      `## Optical Analysis Summary (${model?.name || r.source?.model_project || 'Model'} · r${r.source?.model_revision ?? 0} · ${engineTag})`,
      '',
      `- **Worst Wavefront RMS**: ${fmt(metrics.worstWavefrontRms)} λ (Maréchal ≤ 0.0714 λ)`,
      `- **Est. Strehl**: ${fmtStrehl(strehlEst)}`,
      `- **Min MTF @ 30 lp/mm**: ${fmt(metrics.minMtf30)}`,
      `- **Max Distortion**: ${fmt(metrics.maxDistortion)}%`,
      '',
      '| Field | Wavefront RMS (λ) | Strehl | MTF@30 | Spot RMS (μm · INFO) |',
      '| :--- | ---: | ---: | ---: | ---: |',
      ...(metrics.fields || []).map((fIdx) => {
        const row = metrics.perField[fIdx] || {};
        return `| F${fIdx} | ${fmt(row.wavefrontRms)} | ${fmtStrehl(row.strehl)} | ${fmt(row.mtf30)} | ${fmt(row.spotRms)} |`;
      }),
    ];
    try {
      await navigator.clipboard.writeText(lines.join('\n'));
      toast.success(t('analysis.exported_md'));
    } catch { /* ignore */ }
  };

  const askDiagnoseVerdict = (v) => {
    if (!onAskAgent) return;
    const title = isEn ? (ANALYSIS_NAMES_EN[v.analysis] || v.analysis) : (analysisNames[v.analysis] || v.analysis);
    const prompt = isEn
      ? `Analysis gate "${title}" returned ${v.verdict} (Wavefront RMS=${fmt(metrics?.worstWavefrontRms)} λ, Est. Strehl=${fmtStrehl(strehlEst)}, min MTF@30=${fmt(metrics?.minMtf30)}). Diagnose the dominant aberration source and propose targeted optimization adjustments.`
      : `当前像质「${title}」判定为 ${v.verdict}（最差波前 RMS=${fmt(metrics?.worstWavefrontRms)} λ，Strehl=${fmtStrehl(strehlEst)}，最低 MTF@30=${fmt(metrics?.minMtf30)}）。请诊断主导像差来源并给出针对性优化建议。`;
    onAskAgent(prompt);
  };

  const askDiagnoseParaxial = () => {
    if (!onAskAgent || !telemetry?.paraxialSurfaces?.length) return;
    const hot = telemetry.paraxialSurfaces
      .filter((row) => !row.isImage && (row.raidRisk === 'high' || row.raidRisk === 'warn'))
      .map((row) => `S${row.index}(i=${row.incidenceDeg.toFixed(1)}°, φ=${(row.surfacePower * powerScale).toFixed(1)}m⁻¹)`)
      .join(', ');
    const prompt = isEn
      ? `Review the per-surface paraxial breakdown (EFL=${fmt(telemetry.paraxialEfl)} ${telemetry.units}, Petzval=${telemetry.petzvalSum != null ? (telemetry.petzvalSum * powerScale).toFixed(2) : '—'} m⁻¹, Max |i|=${telemetry.maxIncidenceDeg != null ? telemetry.maxIncidenceDeg.toFixed(1) : '—'}°${hot ? `; high-incidence surfaces: ${hot}` : ''}). Assess APO glass marginal height leverage and whether element splitting or incidence relaxation is needed.`
      : `请审阅逐面近轴光线与光焦度分解（EFL=${fmt(telemetry.paraxialEfl)} ${telemetry.units}，Petzval=${telemetry.petzvalSum != null ? (telemetry.petzvalSum * powerScale).toFixed(2) : '—'} m⁻¹，最大入射角 |i|=${telemetry.maxIncidenceDeg != null ? telemetry.maxIncidenceDeg.toFixed(1) : '—'}°${hot ? `；高入射角表面：${hot}` : ''}），评估 APO 玻璃边缘光线高度 y 力臂与拆片/入射角钝化建议。`;
    onAskAgent(prompt);
  };

  const modelOnlyTab = tab === 'glass_map' || tab === 'paraxial';

  const kpis = metrics ? [
    {
      label: isEn ? 'Wavefront RMS' : '波前 RMS',
      val: metrics.worstWavefrontRms,
      unit: 'λ',
      note: 'λ/14 ≤ 0.0714',
      ratio: metrics.worstWavefrontRms != null ? Math.min(1, 0.0714 / Math.max(metrics.worstWavefrontRms, 0.001)) : 0,
      ok: metrics.worstWavefrontRms != null ? metrics.worstWavefrontRms <= 0.0714 : null,
    },
    {
      label: isEn ? 'Strehl Est.' : 'Strehl 估计',
      val: strehlEst,
      display: fmtStrehl(strehlEst),
      unit: '',
      note: '≥ 0.80',
      ratio: strehlEst ?? 0,
      ok: strehlEst != null ? strehlEst >= 0.80 : null,
    },
    {
      label: 'MTF @ 30 lp/mm',
      val: metrics.minMtf30,
      unit: '',
      note: metrics.mtfThreshold !== null ? `≥ ${fmt(metrics.mtfThreshold)}` : 'INFO',
      ratio: metrics.minMtf30 ?? 0,
      ok: metrics.mtfThreshold !== null && metrics.minMtf30 !== null ? metrics.minMtf30 >= metrics.mtfThreshold : null,
    },
    {
      label: isEn ? 'Max Distortion' : '最大几何畸变',
      val: metrics.maxDistortion,
      unit: '%',
      note: 'INFO',
      ratio: null,
      ok: null,
    },
  ] : [];

  return (
    <div className="h-full overflow-y-auto px-6 py-4" data-view="analysis">
      <div className="max-w-[1180px] mx-auto space-y-4">
        {/* Sticky floating toolbar with sliding segmented indicator */}
        <div className="sticky top-0 z-10 py-1.5 -mt-1.5 bg-[var(--st-bg)]/92 backdrop-blur-md flex items-center justify-between flex-wrap gap-2.5">
          <div className="seg-control overflow-x-auto max-w-full">
            {[
              ['overview', t('analysis.overview')],
              ['mtf', t('analysis.mtf')],
              ['wavefront', t('analysis.wavefront')],
              ['spot', t('analysis.spot')],
              ['ray_fan', t('analysis.ray_fan')],
              ['field_curvature', t('analysis.field_curvature')],
              ['glass_map', t('analysis.glass_map')],
              ['paraxial', t('analysis.paraxial')],
            ].map(([id, label]) => (
              <button
                key={id}
                type="button"
                data-analysis-tab={id}
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => setTab(id)}
                className={`seg-item ${tab === id ? 'is-active' : ''}`}
              >
                {tab === id && <motion.span className="seg-pill-bg" layoutId="analysis-v3-tab" transition={TAB_TRANSITION} />}
                <span>{label}</span>
              </button>
            ))}
          </div>

          <div className="flex items-center gap-1.5">
            {r && (
              <>
                <button type="button" onMouseDown={(e) => e.preventDefault()} className="icon-btn" title={t('analysis.export_md')} onClick={copySummaryMarkdown}><Copy size={13} /></button>
                <button type="button" onMouseDown={(e) => e.preventDefault()} className="icon-btn" title={t('analysis.source')} onClick={() => setSourceOpen(true)}><Info size={14} /></button>
              </>
            )}
            <button type="button" data-action="open-analysis-history" onMouseDown={(e) => e.preventDefault()} className="chip-btn is-subtle-active" onClick={() => setHistoryOpen(true)}>{t('analysis.history')}</button>
            <button type="button" onMouseDown={(e) => e.preventDefault()} className="icon-btn" title={t('analysis.settings')} disabled={!model || busy} onClick={() => setSettingsOpen(true)}><Settings2 size={14} /></button>
            <button
              type="button"
              onMouseDown={(e) => e.preventDefault()}
              className="chip-btn is-active h-8 px-3.5"
              disabled={!settings || Boolean(analysis.blocked) || busy}
              onClick={() => analysis.run(settings)}
            >
              {r ? <RefreshCw size={13} className={busy ? 'animate-spin' : ''} /> : <Play size={13} />}
              <span>{busy ? t('analysis.running') : r ? t('analysis.rerun') : t('analysis.run')}</span>
            </button>
          </div>
        </div>

        {/* Compact Persistent Telemetry Strip on Detail Tabs */}
        {r && tab !== 'overview' && !modelOnlyTab && (
          <div className="instrument-sheet grid grid-cols-2 md:grid-cols-4 divide-y md:divide-y-0 md:divide-x divide-[var(--st-line)]">
            {kpis.map((kpi) => (
              <div key={kpi.label} className="px-4 py-2 flex items-center justify-between gap-2">
                <span className="text-[11.5px] text-[var(--st-muted)]">{kpi.label}</span>
                <span className="text-[12.5px] font-semibold font-mono-tech inline-flex items-center gap-1.5">
                  {kpi.ok !== null && <span className={`status-dot ${kpi.ok ? 'dot-pass' : 'dot-fail'}`} />}
                  <span>{kpi.display ?? fmt(kpi.val)}{kpi.val !== null && kpi.unit ? ` ${kpi.unit}` : ''}</span>
                </span>
              </div>
            ))}
          </div>
        )}

        {(notice || (r && !analysis.current)) && !modelOnlyTab && (
          <div className="px-3.5 py-2 rounded-lg bg-[var(--st-soft)] border border-[var(--st-line)] text-xs flex items-center gap-2" role="status">
            <span className="status-dot dot-warn" />
            <span>{notice || t('analysis.stale')}</span>
          </div>
        )}

        <AnimatePresence mode="wait" initial={false}>
          <motion.div
            key={modelOnlyTab ? tab : (r ? tab : 'empty')}
            initial={{ opacity: 0, y: 5 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -4 }}
            transition={{ duration: 0.16, ease: [0.23, 1, 0.32, 1] }}
          >
            {tab === 'paraxial' ? (
              <div className="space-y-4" data-testid="analysis-paraxial-view">
                <div className="instrument-sheet divide-y divide-[var(--st-line)]">
                  <div className="px-4 py-2.5 flex items-center justify-between flex-wrap gap-2">
                    <div className="flex items-center gap-2 flex-wrap">
                      <span className="text-xs font-semibold">{t('analysis.paraxial_title')}</span>
                      {telemetry?.paraxialEfl != null && (
                        <span className="badge-status badge-info font-mono-tech !text-[10.5px]">
                          EFL {telemetry.paraxialEfl.toFixed(2)} {telemetry.units}
                          {telemetry.workingFNumber != null ? ` · F/${telemetry.workingFNumber.toFixed(2)}` : ''}
                        </span>
                      )}
                      {telemetry?.petzvalSum != null && (
                        <span className="badge-status badge-info font-mono-tech !text-[10.5px]">
                          {t('analysis.petzval_sum')} {telemetry.petzvalSum >= 0 ? '+' : ''}{(telemetry.petzvalSum * powerScale).toFixed(2)} m⁻¹
                        </span>
                      )}
                      {telemetry?.maxIncidenceDeg != null && (
                        <span className={`badge-status font-mono-tech !text-[10.5px] ${telemetry.maxIncidenceDeg >= 45 ? 'badge-fail' : telemetry.maxIncidenceDeg >= 30 ? 'badge-warn' : 'badge-pass'}`}>
                          Max |i| {telemetry.maxIncidenceDeg.toFixed(1)}°
                        </span>
                      )}
                    </div>
                    <div className="flex items-center gap-1.5">
                      {telemetry?.paraxialSurfaces?.length > 0 && (
                        <span className="text-[11px] font-mono-tech text-[var(--st-muted)]">
                          {telemetry.paraxialRayScaled
                            ? `y₁ = ${telemetry.entrancePupilRadius.toFixed(2)} ${telemetry.units}`
                            : (isEn ? 'Normalized y₁ = 1.0' : '归一化 y₁ = 1.0')}
                        </span>
                      )}
                      {onAskAgent && telemetry?.paraxialSurfaces?.length > 0 && (
                        <button
                          type="button"
                          onMouseDown={(e) => e.preventDefault()}
                          onClick={askDiagnoseParaxial}
                          className="chip-btn is-subtle-active !h-7 text-[11px]"
                        >
                          <MessageSquare size={12} />
                          <span>{t('analysis.paraxial_ask_agent')}</span>
                        </button>
                      )}
                    </div>
                  </div>

                  {!model || !telemetry?.paraxialSurfaces?.length ? (
                    <div className="p-8 text-center space-y-1.5" data-testid="analysis-paraxial-unavailable">
                      <div className="text-xs font-semibold text-[var(--st-text)]">{t('analysis.paraxial_unavail')}</div>
                      <div className="text-xs text-[var(--st-muted)] max-w-[540px] mx-auto">
                        {telemetry?.paraxialSkipReason
                          ? (PARAXIAL_SKIP_REASON_MAP[locale]?.[telemetry.paraxialSkipReason] || telemetry.paraxialSkipReason)
                          : (isEn ? 'Load an optical prescription model first.' : '请先载入光学模型。')}
                      </div>
                    </div>
                  ) : (
                    <div className="overflow-x-auto">
                      <table className="lde-table" data-testid="analysis-paraxial-table">
                        <thead>
                          <tr>
                            <th>{isEn ? 'Surf' : '表面'}</th>
                            <th>{isEn ? 'Medium (n → n′)' : '介质 (n → n′)'}</th>
                            <th>{isEn ? `Radius (${telemetry.units})` : `半径 (${telemetry.units})`}</th>
                            <th>{telemetry.paraxialRayScaled ? `y (${telemetry.units})` : 'y (norm)'}</th>
                            <th>u′ (rad)</th>
                            <th>{isEn ? 'Incidence i (°)' : '入射角 i (°)'}</th>
                            <th>{isEn ? 'Power φ (m⁻¹)' : '光焦度 φ (m⁻¹)'}</th>
                            <th>{isEn ? 'Petzval (m⁻¹)' : '场曲 (m⁻¹)'}</th>
                          </tr>
                        </thead>
                        <tbody>
                          {telemetry.paraxialSurfaces.map((row) => (
                            <tr key={row.index} onClick={() => onJumpToSurface?.(row.index)}>
                              <td className="font-semibold font-mono-tech">
                                <span className="inline-flex items-center gap-1.5">
                                  <span>S{row.index}</span>
                                  {row.isStop && <span className="badge-status badge-warn !py-0 !text-[9.5px]">STOP</span>}
                                  {row.isImage && <span className="badge-status badge-info !py-0 !text-[9.5px]">IMA</span>}
                                  {row.isCemented && <span className="badge-status badge-info !py-0 !text-[9.5px]">{t('inspector.cemented_badge')}</span>}
                                </span>
                              </td>
                              <td className="font-mono-tech text-[var(--st-muted)]">
                                <span className="text-[var(--st-text)]">{row.material}</span>
                                <span className="ml-1.5 text-[10.5px] opacity-75">
                                  ({row.nBefore.toFixed(3)} → {row.nAfter.toFixed(3)})
                                </span>
                              </td>
                              <td className="font-mono-tech text-[var(--st-muted)]">
                                {row.radius === Infinity ? '∞' : row.radius === -Infinity ? '−∞' : fmt(row.radius)}
                              </td>
                              <td className="font-mono-tech">{row.y.toFixed(3)}</td>
                              <td className="font-mono-tech text-[var(--st-muted)]">{row.uAfter.toFixed(4)}</td>
                              <td className="font-mono-tech">
                                <span className="inline-flex items-center gap-1.5">
                                  <span>{row.incidenceDeg.toFixed(2)}°</span>
                                  {row.raidRisk === 'high' && <span className="badge-status badge-fail !py-0 !text-[9.5px]">RAID &gt;45°</span>}
                                  {row.raidRisk === 'warn' && <span className="badge-status badge-warn !py-0 !text-[9.5px]">RAID &gt;30°</span>}
                                </span>
                              </td>
                              <td className="font-mono-tech">
                                {Math.abs(row.surfacePower) > 1e-8 ? `${row.surfacePower > 0 ? '+' : ''}${(row.surfacePower * powerScale).toFixed(2)}` : '0.00'}
                              </td>
                              <td className="font-mono-tech text-[var(--st-muted)]">
                                {Math.abs(row.petzval) > 1e-8 ? `${row.petzval > 0 ? '+' : ''}${(row.petzval * powerScale).toFixed(2)}` : '0.00'}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </div>

                {telemetry?.cementedGroups?.length > 0 && (
                  <div className="instrument-sheet" data-testid="analysis-cemented-groups-table">
                    <div className="px-4 py-2.5 border-b border-[var(--st-line)] flex items-center justify-between text-xs">
                      <span className="font-semibold">{t('analysis.cemented_groups')}</span>
                      <span className="font-mono-tech text-[11px] text-[var(--st-muted)]">
                        {telemetry.cementedGroups.length} {isEn ? 'groups' : '组'}
                      </span>
                    </div>
                    <div className="overflow-x-auto">
                      <table className="lde-table">
                        <thead>
                          <tr>
                            <th>{isEn ? 'Group' : '镜组'}</th>
                            <th>{isEn ? 'Elements' : '组成元件'}</th>
                            <th>{isEn ? 'Surfaces' : '表面区间'}</th>
                            <th>{isEn ? 'Ambient (n_in → n_out)' : '边界介质'}</th>
                            <th>{isEn ? `Group f (${telemetry.units})` : `组合焦距 f (${telemetry.units})`}</th>
                            <th>{isEn ? 'Power Φ (m⁻¹)' : '组合光焦度 Φ (m⁻¹)'}</th>
                            <th>{isEn ? 'Petzval (m⁻¹)' : '场曲和 (m⁻¹)'}</th>
                          </tr>
                        </thead>
                        <tbody>
                          {telemetry.cementedGroups.map((grp) => (
                            <tr key={grp.label} onClick={() => onJumpToSurface?.(grp.surfaceRange[0])}>
                              <td className="font-semibold font-mono-tech">{grp.label}</td>
                              <td className="font-mono-tech">{grp.elements.join(' + ')} ({grp.materials.join(' / ')})</td>
                              <td className="font-mono-tech text-[var(--st-muted)]">S{grp.surfaceRange[0]}–S{grp.surfaceRange[1]}</td>
                              <td className="font-mono-tech text-[var(--st-muted)]">
                                {grp.nIn != null ? grp.nIn.toFixed(3) : '—'} → {grp.nOut != null ? grp.nOut.toFixed(3) : '—'}
                              </td>
                              <td className="font-mono-tech font-semibold">
                                {grp.efl != null ? `${grp.efl > 0 ? '+' : ''}${grp.efl.toFixed(2)}` : '—'}
                              </td>
                              <td className="font-mono-tech">
                                {grp.power != null ? `${grp.power > 0 ? '+' : ''}${(grp.power * powerScale).toFixed(2)}` : '—'}
                              </td>
                              <td className="font-mono-tech text-[var(--st-muted)]">
                                {grp.petzval != null ? `${grp.petzval > 0 ? '+' : ''}${(grp.petzval * powerScale).toFixed(2)}` : '—'}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                )}
              </div>
            ) : tab === 'glass_map' ? (
              <div className="space-y-4" data-testid="analysis-glass-map">
                <div className="instrument-sheet divide-y divide-[var(--st-line)]">
                  <div className="px-4 py-2.5 flex items-center justify-between flex-wrap gap-2">
                    <div className="flex items-center gap-2 flex-wrap">
                      <span className="text-xs font-semibold">{t('analysis.glass_map_title')}</span>
                      <span className="text-[11px] font-mono-tech text-[var(--st-muted)]">
                        Schott / CDGM · {telemetry?.glassesUsed?.length || 0} {isEn ? 'elements' : '片透镜'}
                      </span>
                      {telemetry?.petzvalSum != null && (
                        <span className="badge-status badge-info font-mono-tech !text-[10.5px]">
                          {t('analysis.petzval_sum')} {telemetry.petzvalSum >= 0 ? '+' : ''}{(telemetry.petzvalSum * powerScale).toFixed(2)} m⁻¹
                        </span>
                      )}
                      {telemetry?.chromaticSum != null && (
                        <span className="badge-status badge-info font-mono-tech !text-[10.5px]">
                          {t('analysis.axial_color')} {(telemetry.chromaticSum * powerScale).toFixed(3)} m⁻¹
                        </span>
                      )}
                    </div>
                    <button
                      type="button"
                      onMouseDown={(e) => e.preventDefault()}
                      className="chip-btn is-subtle-active !h-7 text-[11px]"
                      onClick={() => exportRef(glassMapChartRef, 'abbe_glass_map')}
                    >
                      <Download size={12} /> {t('analysis.export_png')}
                    </button>
                  </div>
                  <div className="grid grid-cols-1 lg:grid-cols-[1fr_292px] divide-y lg:divide-y-0 lg:divide-x divide-[var(--st-line)] bg-[var(--inst-plot-bg)]">
                    <div className="p-3">
                      <EChartBox
                        ref={glassMapChartRef}
                        option={glassMapOption}
                        height={440}
                        ariaLabel="Abbe Glass Map"
                        onPointClick={(params) => {
                          if (Number.isInteger(params?.data?.surfaceIndex)) {
                            onJumpToSurface?.(params.data.surfaceIndex);
                          }
                        }}
                      />
                    </div>
                    <div className="p-4 bg-[var(--inst-bg)] space-y-2.5 overflow-y-auto max-h-[464px]">
                      <div className="text-[11.5px] font-semibold text-[var(--st-muted)] flex items-center justify-between">
                        <span>{isEn ? 'Active Glass Pairing' : '当前镜片材料清单'}</span>
                        {onJumpToSurface && <span className="text-[10px] font-normal">{t('analysis.jump_layout')}</span>}
                      </div>
                      {!telemetry?.glassesUsed?.length ? (
                        <div className="text-xs text-[var(--st-muted)] py-6 text-center">{t('analysis.glass_map_empty')}</div>
                      ) : (
                        <div className="space-y-1.5">
                          {telemetry.glassesUsed.map((g) => (
                            <button
                              key={g.label}
                              type="button"
                              onMouseDown={(e) => e.preventDefault()}
                              onClick={() => onJumpToSurface?.(g.surfaceIndex)}
                              className="group w-full text-left px-2.5 py-2 rounded-xl bg-[var(--st-soft)] hover:bg-[var(--st-tint)] border border-[var(--st-line)] text-xs transition-colors cursor-pointer"
                            >
                              <div className="flex items-center justify-between gap-1.5">
                                <span className="font-semibold font-mono-tech inline-flex items-center gap-1">
                                  <span>{g.label} · {g.material}</span>
                                  <ArrowUpRight size={11} className="opacity-0 group-hover:opacity-80 transition-opacity" />
                                </span>
                                <span className="badge-status badge-info !text-[10px] !py-0">{g.catalog}</span>
                              </div>
                              <div className="text-[11px] font-mono-tech text-[var(--st-muted)] mt-1 flex items-center justify-between gap-2">
                                <span>{g.known ? `nd ${g.nd.toFixed(4)} · Vd ${g.vd.toFixed(2)}` : (isEn ? 'Custom glass' : '自定义目录玻璃')}</span>
                                {g.elementEfl != null && (
                                  <span className="text-[var(--st-text)]">f {g.elementEfl > 0 ? '+' : ''}{g.elementEfl.toFixed(1)}</span>
                                )}
                              </div>
                            </button>
                          ))}
                        </div>
                      )}
                    </div>
                  </div>
                </div>

                {telemetry?.glassesUsed?.length > 0 && (
                  <div className="instrument-sheet" data-testid="analysis-element-power-table">
                    <div className="px-4 py-2.5 border-b border-[var(--st-line)] flex items-center justify-between text-xs">
                      <span className="font-semibold">{t('analysis.element_power_title')}</span>
                      <span className="text-[11px] font-mono-tech text-[var(--st-muted)]">
                        {telemetry.paraxialEfl != null ? `Sys EFL ${telemetry.paraxialEfl.toFixed(2)} ${telemetry.units}` : `${telemetry.elementCount} ${isEn ? 'elements' : '片透镜'}`}
                      </span>
                    </div>
                    <div className="overflow-x-auto">
                      <table className="lde-table">
                        <thead>
                          <tr>
                            <th>{isEn ? 'Element' : '元件'}</th>
                            <th>{isEn ? 'Surfaces' : '表面'}</th>
                            <th>{isEn ? 'Glass' : '材料'}</th>
                            <th>{isEn ? 'Shape' : '构型'}</th>
                            <th>{isEn ? `CT (${telemetry.units})` : `中心厚 (${telemetry.units})`}</th>
                            <th>{isEn ? `f (${telemetry.units})` : `焦距 f (${telemetry.units})`}</th>
                            <th>{isEn ? 'Power φ (m⁻¹)' : '光焦度 φ (m⁻¹)'}</th>
                            <th>{isEn ? 'Petzval φ/n' : '场曲 φ/n'}</th>
                          </tr>
                        </thead>
                        <tbody>
                          {telemetry.glassesUsed.map((g) => (
                            <tr key={g.label} onClick={() => onJumpToSurface?.(g.surfaceIndex)}>
                              <td className="font-semibold font-mono-tech">
                                <span>{g.label}</span>
                                {g.cementedGroup && <span className="ml-1 badge-status badge-info !py-0 !px-1 !text-[9.5px]">{g.cementedGroup}</span>}
                              </td>
                              <td className="font-mono-tech text-[var(--st-muted)]">S{g.surfaceIndex}–S{g.backSurfaceIndex}</td>
                              <td><span className="badge-status badge-info font-mono-tech">{g.material}</span></td>
                              <td className="text-[var(--st-muted)]">{g.shape || '—'}</td>
                              <td className="font-mono-tech">{fmt(g.ct)}</td>
                              <td className="font-mono-tech">{g.elementEfl != null ? `${g.elementEfl > 0 ? '+' : ''}${g.elementEfl.toFixed(2)}` : '—'}</td>
                              <td className="font-mono-tech">{g.power != null ? `${g.power > 0 ? '+' : ''}${(g.power * powerScale).toFixed(2)}` : '—'}</td>
                              <td className="font-mono-tech text-[var(--st-muted)]">{g.petzval != null ? `${(g.petzval * powerScale).toFixed(2)}` : '—'}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                )}
              </div>
            ) : !r ? (
              <div className="py-24 text-center text-sm text-[var(--st-muted)] border border-dashed border-[var(--st-line)] rounded-xl">
                {t('analysis.empty')}
              </div>
            ) : tab === 'overview' ? (
              <div className="space-y-4">
                <div className="instrument-sheet divide-y divide-[var(--st-line)]">
                  {/* Top Telemetry Grid (4 Hairline Cells) */}
                  <div className="grid grid-cols-2 lg:grid-cols-4 divide-y lg:divide-y-0 lg:divide-x divide-[var(--st-line)]">
                    {kpis.map((kpi) => (
                      <div key={kpi.label} className="px-5 py-4 flex flex-col justify-between gap-2.5">
                        <div className="flex items-center justify-between text-[11.5px] text-[var(--st-muted)]">
                          <span>{kpi.label}</span>
                          <span className="inline-flex items-center gap-1.5 font-mono-tech text-[11px]">
                            {kpi.ok !== null && <span className={`status-dot ${kpi.ok ? 'dot-pass' : 'dot-fail'}`} />}
                            {kpi.note}
                          </span>
                        </div>
                        <div className="text-[24px] leading-tight font-semibold font-mono-tech tracking-tight">
                          {kpi.display ?? fmt(kpi.val)}
                          {kpi.val !== null && kpi.unit ? <span className="text-xs font-normal text-[var(--st-muted)] ml-1">{kpi.unit}</span> : null}
                        </div>
                        {kpi.ratio !== null && (
                          <div className="h-[2px] bg-[var(--st-soft)] overflow-hidden">
                            <div
                              className="h-full transition-all"
                              style={{
                                width: `${Math.round(Math.max(4, Math.min(100, kpi.ratio * 100)))}%`,
                                background: kpi.ok === false ? '#c93b47' : kpi.ok === true ? '#167262' : 'var(--st-muted)',
                              }}
                            />
                          </div>
                        )}
                      </div>
                    ))}
                  </div>

                  {/* Hairline Inspection Matrix (100% localized ZH/EN + Diagnose with Agent) */}
                  <div className="grid grid-cols-1 md:grid-cols-2 bg-[var(--st-line)] gap-px">
                    {r.verdicts.map((v) => {
                      const canDiag = onAskAgent && (v.verdict === 'FAIL' || v.verdict === 'WARN');
                      return (
                        <div
                          key={v.analysis}
                          className="group px-5 py-4 bg-[var(--inst-bg)] hover:bg-[var(--st-soft)]/70 flex items-center justify-between gap-3 transition-colors"
                        >
                          <button
                            type="button"
                            onMouseDown={(e) => e.preventDefault()}
                            onClick={() => setTab(v.analysis)}
                            className="min-w-0 flex-1 text-left cursor-pointer"
                          >
                            <div className="text-[13.5px] font-semibold flex items-center gap-1.5">
                              <span>{isEn ? (ANALYSIS_NAMES_EN[v.analysis] || v.analysis) : (analysisNames[v.analysis] || v.analysis)}</span>
                              <ArrowUpRight size={13} className="text-[var(--st-muted)] opacity-0 group-hover:opacity-100 transition-opacity" />
                            </div>
                            <div className="text-[11.5px] font-mono-tech text-[var(--st-muted)] leading-snug mt-1">
                              {r.items[v.analysis]?.status === 'error' ? r.items[v.analysis].message : localizeVerdictCriteria(v, isEn, simulatedRun)}
                            </div>
                          </button>
                          <div className="flex items-center gap-1.5 flex-shrink-0">
                            {canDiag && (
                              <button
                                type="button"
                                onMouseDown={(e) => e.preventDefault()}
                                onClick={() => askDiagnoseVerdict(v)}
                                title={t('analysis.diagnose_agent')}
                                className="chip-btn is-subtle-active !h-6 !px-2 text-[10.5px] opacity-85 hover:opacity-100"
                              >
                                <MessageSquare size={11} />
                                <span>{t('analysis.diagnose_agent')}</span>
                              </button>
                            )}
                            <span className={`badge-status ${v.verdict === 'PASS' ? 'badge-pass' : v.verdict === 'WARN' ? 'badge-warn' : v.verdict === 'INFO' ? 'badge-info' : 'badge-fail'}`}>
                              {v.verdict}
                            </span>
                          </div>
                        </div>
                      );
                    })}
                    {/* Always render Specs & Engine Provenance badge regardless of even/odd verdict count */}
                    <div
                      data-testid="analysis-specs-card"
                      className={`px-5 py-4 bg-[var(--inst-bg)] flex items-center justify-between gap-4 ${r.verdicts.length % 2 === 0 ? 'md:col-span-2' : ''}`}
                    >
                      <div className="min-w-0">
                        <div className="text-[13.5px] font-semibold">{t('analysis.compute_specs')}</div>
                        <div className="text-[11.5px] font-mono-tech text-[var(--st-muted)] truncate mt-1">
                          F{resultFields.join('/')} · MTF {r.settings.sample_size} · {isEn ? 'WFE' : '波前'} {r.settings.wavefront_size}×{r.settings.wavefront_size}
                        </div>
                      </div>
                      <span
                        data-testid="analysis-engine-badge"
                        className={`badge-status flex-shrink-0 ${analysisEngineBadge.tone === 'pass' ? 'badge-pass' : analysisEngineBadge.tone === 'warn' ? 'badge-warn' : 'badge-info'}`}
                      >
                        {analysisEngineBadge.label}
                      </span>
                    </div>
                  </div>
                </div>

                {/* Per-Field Quick Comparison Matrix */}
                {metrics?.fields?.length > 0 && (
                  <div className="instrument-sheet">
                    <div className="px-5 py-2.5 border-b border-[var(--st-line)] flex items-center justify-between text-xs">
                      <span className="font-semibold">{t('analysis.per_field_summary')}</span>
                      <span className="text-[11px] font-mono-tech text-[var(--st-muted)]">
                        {metrics.fields.length} {isEn ? 'fields' : '个视场'}
                      </span>
                    </div>
                    <div className="overflow-x-auto">
                      <table className="lde-table">
                        <thead>
                          <tr>
                            <th>{isEn ? 'Field' : '视场'}</th>
                            <th>{isEn ? 'Wavefront RMS (λ)' : '波前 RMS (λ)'}</th>
                            <th>Strehl</th>
                            <th>MTF @ 30 lp/mm</th>
                            <th>{isEn ? 'Spot RMS (μm · INFO)' : '点列 RMS (μm · 诊断)'}</th>
                          </tr>
                        </thead>
                        <tbody>
                          {metrics.fields.map((fIdx) => {
                            const row = metrics.perField[fIdx] || {};
                            return (
                              <tr key={fIdx} onClick={() => { setField(fIdx); setTab('wavefront'); }}>
                                <td className="font-semibold font-mono-tech">F{fIdx}</td>
                                <td className="font-mono-tech">{fmt(row.wavefrontRms)}</td>
                                <td className="font-mono-tech">{fmtStrehl(row.strehl)}</td>
                                <td className="font-mono-tech">{fmt(row.mtf30)}</td>
                                <td className="font-mono-tech text-[var(--st-muted)]">{fmt(row.spotRms)}</td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                    </div>
                  </div>
                )}
              </div>
            ) : !item ? (
              <div className="py-16 text-center text-xs text-[var(--st-muted)]">{t('analysis.not_included')}</div>
            ) : item.status !== 'success' ? (
              <div className="instrument-sheet p-4 text-xs">{item.message}</div>
            ) : tab === 'mtf' ? (
              <div className="instrument-sheet">
                <div className="px-4 py-2.5 border-b border-[var(--st-line)] flex items-center justify-between flex-wrap gap-2">
                  <div className="flex items-center gap-1.5 flex-wrap">
                    <MtfCurveIcon size={14} className="text-[var(--st-muted)] mr-0.5" />
                    <button type="button" onMouseDown={(e) => e.preventDefault()} className={`chip-btn ${mtfFieldMode === 'all' ? 'is-active' : 'is-subtle-active'}`} onClick={() => setMtfFieldMode('all')}>{t('analysis.all_fields')}</button>
                    {resultFields.map((f) => (
                      <button key={f} type="button" onMouseDown={(e) => e.preventDefault()} className={`chip-btn ${mtfFieldMode === String(f) ? 'is-active' : 'is-subtle-active'}`} onClick={() => setMtfFieldMode(String(f))}>F{f}</button>
                    ))}
                    {metrics?.minMtf30 !== null && (
                      <span className="ml-2 text-[11.5px] font-mono-tech text-[var(--st-muted)]">min MTF@30 = {fmt(metrics.minMtf30)}</span>
                    )}
                  </div>
                  <div className="flex items-center gap-1">
                    <button type="button" onMouseDown={(e) => e.preventDefault()} className={`chip-btn ${showT ? 'is-active' : 'is-subtle-active'}`} onClick={() => setShowT((v) => !v)}>{t('analysis.t_solid')}</button>
                    <button type="button" onMouseDown={(e) => e.preventDefault()} className={`chip-btn ${showS ? 'is-active' : 'is-subtle-active'}`} onClick={() => setShowS((v) => !v)}>{t('analysis.s_dash')}</button>
                    <button type="button" onMouseDown={(e) => e.preventDefault()} className="icon-btn" title={t('analysis.export_png')} onClick={() => exportRef(mtfChartRef, 'mtf')}><Download size={13} /></button>
                  </div>
                </div>
                <div className="p-3 bg-[var(--inst-plot-bg)]">
                  <EChartBox ref={mtfChartRef} option={mtfOption} height={470} ariaLabel="Polychromatic FFT MTF" />
                </div>
              </div>
            ) : tab === 'wavefront' ? (
              <WavefrontViewer item={item} fields={resultFields} field={currentField} onSelectField={setField} isDark={isDark} />
            ) : tab === 'spot' ? (
              <div className="instrument-sheet divide-y divide-[var(--st-line)]">
                <div className="px-4 py-2.5 flex items-center justify-between flex-wrap gap-3 text-xs">
                  <div className="flex items-center gap-4 flex-wrap">
                    {spotWaves.map((w, idx) => (
                      <span key={w.wavelength_um} className="inline-flex items-center gap-1.5 font-mono-tech">
                        <span className="w-2 h-2 rounded-full" style={{ background: wavePalette[idx % wavePalette.length] }} />
                        {w.wavelength_um} μm
                      </span>
                    ))}
                    {Number.isFinite(r.model_metadata?.airy_radius_um) && (
                      <span className="inline-flex items-center gap-1.5 text-[var(--st-muted)] font-mono-tech">
                        <span className="w-4 border-t border-dashed border-[var(--st-text)]" />
                        Airy r={fmt(r.model_metadata.airy_radius_um)} μm (INFO)
                      </span>
                    )}
                  </div>
                  <span className="text-[11px] font-mono-tech text-[var(--st-muted)]">{t('analysis.spot_ratio')}</span>
                </div>

                <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 bg-[var(--st-line)] gap-px">
                  {spotFields.map((sf) => (
                    <div key={sf.field_index} className="p-4 bg-[var(--inst-plot-bg)]">
                      <div className="flex items-center justify-between text-xs mb-2">
                        <span className="font-semibold font-mono-tech">F{sf.field_index}</span>
                        <span className="font-mono-tech text-[11px] text-[var(--st-muted)]">
                          RMS {fmt(sf.rms_radius_um)} · GEO {fmt(sf.geo_radius_um)} μm
                        </span>
                      </div>
                      <div className="aspect-square max-w-[320px] mx-auto w-full">
                        <EChartBox
                          option={buildSpotOption(sf, { airyRadiusUm: r.model_metadata?.airy_radius_um, isDark, showLegend: false })}
                          height="100%"
                          className="h-full"
                          ariaLabel={`F${sf.field_index} Spot Diagram`}
                        />
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            ) : tab === 'ray_fan' ? (
              <div className="instrument-sheet divide-y divide-[var(--st-line)]">
                <div className="px-4 py-2.5 flex items-center justify-between flex-wrap gap-2">
                  <div className="flex items-center gap-1">
                    {resultFields.map((idx) => (
                      <button
                        key={idx}
                        type="button"
                        onMouseDown={(e) => e.preventDefault()}
                        onClick={() => setField(idx)}
                        className={`chip-btn ${currentField === idx ? 'is-active' : 'is-subtle-active'}`}
                      >
                        F{idx}
                      </button>
                    ))}
                  </div>
                  <div className="flex items-center gap-2">
                    <span className="text-[11.5px] font-mono-tech text-[var(--st-muted)]">{t('analysis.ray_scale', { half: rayHalf })}</span>
                    <button type="button" onMouseDown={(e) => e.preventDefault()} className="icon-btn" title={t('analysis.export_png')} onClick={() => exportRef(rayTChartRef, `rayfan_F${currentField}`)}><Download size={13} /></button>
                  </div>
                </div>
                <div className="grid grid-cols-1 lg:grid-cols-2 divide-y lg:divide-y-0 lg:divide-x divide-[var(--st-line)] bg-[var(--inst-plot-bg)]">
                  <div className="p-4">
                    <div className="text-[11.5px] font-medium text-[var(--st-muted)] mb-1">{t('analysis.tangential_fan')}</div>
                    <EChartBox ref={rayTChartRef} option={buildRayFanOption(rayCurves.filter((c) => c.kind === 'tangential'), { xLabel: 'Py (Normalized)', yLabel: 'Ey / μm', yHalf: rayHalf, isDark })} height={400} ariaLabel="Tangential Ray Fan" />
                  </div>
                  <div className="p-4">
                    <div className="text-[11.5px] font-medium text-[var(--st-muted)] mb-1">{t('analysis.sagittal_fan')}</div>
                    <EChartBox option={buildRayFanOption(rayCurves.filter((c) => c.kind === 'sagittal'), { xLabel: 'Px (Normalized)', yLabel: 'Ex / μm', yHalf: rayHalf, isDark })} height={400} ariaLabel="Sagittal Ray Fan" />
                  </div>
                </div>
              </div>
            ) : tab === 'field_curvature' ? (
              <div className="instrument-sheet grid grid-cols-1 lg:grid-cols-2 divide-y lg:divide-y-0 lg:divide-x divide-[var(--st-line)] bg-[var(--inst-plot-bg)]">
                <div className="p-4">
                  <div className="flex items-center justify-between text-xs mb-1">
                    <span className="font-semibold">{t('analysis.field_curv_title')}</span>
                    <div className="flex items-center gap-1.5">
                      <span className="font-mono-tech text-[11px] text-[var(--st-muted)]">{isEn ? 'T Solid · S Dashed' : 'T 实线 · S 虚线'}</span>
                      <button type="button" onMouseDown={(e) => e.preventDefault()} className="icon-btn" title={t('analysis.export_png')} onClick={() => exportRef(fieldCurvChartRef, 'field_curvature')}><Download size={13} /></button>
                    </div>
                  </div>
                  <EChartBox ref={fieldCurvChartRef} option={fieldCurvOption} height={450} ariaLabel="Field Curvature" />
                </div>
                <div className="p-4">
                  <div className="flex items-center justify-between text-xs mb-1">
                    <span className="font-semibold">{t('analysis.distortion_title')}</span>
                    <span className="font-mono-tech text-[11px] text-[var(--st-muted)]">%</span>
                  </div>
                  <EChartBox option={distortionOption} height={450} ariaLabel="Distortion" />
                </div>
              </div>
            ) : null}
          </motion.div>
        </AnimatePresence>
      </div>

      {settingsOpen && model && <SettingsModal model={model} settings={settings} onChange={(s) => setDraft({ identity, settings: s })} onClose={() => setSettingsOpen(false)} />}
      {historyOpen && (
        <Modal title={t('analysis.history_title')} className="analysis-history-dialog" onClose={() => setHistoryOpen(false)}>
          <AnalysisHistory sync={sync} onAskAgent={onAskAgent} onClose={() => setHistoryOpen(false)} />
        </Modal>
      )}
      {sourceOpen && r && (
        <Modal title={t('analysis.source_title')} onClose={() => setSourceOpen(false)} className="analysis-source">
          <dl className="studio-detail-list">
            <div><dt>{t('analysis.src_engine')}</dt><dd>{r.engine}</dd></div>
            <div><dt>{t('analysis.src_project')}</dt><dd>{r.source.model_project}</dd></div>
            <div><dt>{t('analysis.src_revision')}</dt><dd>{r.source.model_revision}</dd></div>
            <div><dt>{t('analysis.src_time')}</dt><dd>{new Date(r.finished_at).toLocaleString(isEn ? 'en-US' : 'zh-CN')}</dd></div>
          </dl>
        </Modal>
      )}
    </div>
  );
}
