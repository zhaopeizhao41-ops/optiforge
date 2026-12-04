/**
 * Studio v3 — Precision Optical Instrument Plotting Options (Zeiss / Zygo Calibrated Palette)
 * Separates scientific plotting from bright "crayon" fills using Ink, Cobalt, Teal, Ochre, and Fabio Crameri `vik`.
 */

export const WAVE_COLORS_LIGHT = ['#255290', '#167262', '#b8532a', '#64488b', '#7a6332'];
export const WAVE_COLORS_DARK = ['#6da1f5', '#4dc3ae', '#e49b66', '#b29df0', '#d8be7e'];

const FIELD_COLORS_LIGHT = ['#14171a', '#255290', '#b8532a', '#167262', '#64488b', '#7a6332'];
const FIELD_COLORS_DARK = ['#edf2f7', '#6da1f5', '#e49b66', '#4dc3ae', '#b29df0', '#d8be7e'];

const MONO_FONT = '"JetBrains Mono", "Cascadia Mono", "Consolas", ui-monospace, monospace';

export function fieldColor(fieldIndex, isDark = false) {
  const palette = isDark ? FIELD_COLORS_DARK : FIELD_COLORS_LIGHT;
  return palette[(Math.max(1, Number(fieldIndex || 1)) - 1) % palette.length];
}

export function wavelengthColor(waveIndex, isDark = false) {
  const palette = isDark ? WAVE_COLORS_DARK : WAVE_COLORS_LIGHT;
  return palette[Math.max(0, Number(waveIndex || 0)) % palette.length];
}

/**
 * Fabio Crameri `vik` diverging scientific colormap (perceptually uniform, CVD-safe).
 * Endpoints: t=0 Deep Navy (#001260), t=0.5 Warm Porcelain (#ece8e1), t=1 Deep Crimson-Umber (#590007).
 */
const CRAMERI_VIK_STOPS = [
  [0, 18, 96],
  [4, 50, 121],
  [24, 87, 140],
  [71, 125, 164],
  [123, 166, 190],
  [236, 232, 225],
  [216, 180, 137],
  [201, 152, 98],
  [174, 103, 53],
  [143, 65, 24],
  [89, 0, 7],
];

export const CRAMERI_VIK_GRADIENT =
  'linear-gradient(to bottom, #590007 0%, #8f4118 12%, #c99862 28%, #ece8e1 50%, #7ba6be 72%, #18578c 88%, #001260 100%)';

export function wavefrontColorRgba(t) {
  const clamped = Math.max(0, Math.min(1, Number.isFinite(t) ? t : 0.5));
  const scaled = clamped * (CRAMERI_VIK_STOPS.length - 1);
  const idx = Math.min(CRAMERI_VIK_STOPS.length - 2, Math.floor(scaled));
  const frac = scaled - idx;
  const a = CRAMERI_VIK_STOPS[idx];
  const b = CRAMERI_VIK_STOPS[idx + 1];
  return [
    Math.round(a[0] + (b[0] - a[0]) * frac),
    Math.round(a[1] + (b[1] - a[1]) * frac),
    Math.round(a[2] + (b[2] - a[2]) * frac),
    255,
  ];
}

function themeTokens(isDark) {
  return isDark
    ? {
        text: '#dbe2ea',
        muted: '#8b949e',
        axis: 'rgba(241, 244, 248, 0.28)',
        grid: 'rgba(241, 244, 248, 0.08)',
        gridMinor: 'rgba(241, 244, 248, 0.032)',
        tooltipBg: 'rgba(20, 23, 27, 0.96)',
        tooltipBorder: 'rgba(255, 255, 255, 0.14)',
        gate: 'rgba(228, 155, 102, 0.65)',
        refZero: 'rgba(241, 244, 248, 0.34)',
      }
    : {
        text: '#14171a',
        muted: '#64748b',
        axis: 'rgba(15, 23, 42, 0.28)',
        grid: 'rgba(15, 23, 42, 0.07)',
        gridMinor: 'rgba(15, 23, 42, 0.028)',
        tooltipBg: 'rgba(255, 255, 255, 0.97)',
        tooltipBorder: 'rgba(15, 23, 42, 0.14)',
        gate: 'rgba(184, 83, 42, 0.72)',
        refZero: 'rgba(15, 23, 42, 0.32)',
      };
}

function baseTooltip(t, trigger = 'axis') {
  return {
    trigger,
    backgroundColor: t.tooltipBg,
    borderColor: t.tooltipBorder,
    borderWidth: 1,
    padding: [6, 10],
    textStyle: { color: t.text, fontSize: 11, fontFamily: MONO_FONT },
    extraCssText: 'box-shadow: 0 6px 20px -6px rgba(0, 0, 0, 0.18); border-radius: 6px;',
  };
}

function precisionAxis(t, name, extra = {}) {
  return {
    type: 'value',
    name,
    nameLocation: 'middle',
    nameGap: 25,
    nameTextStyle: { color: t.muted, fontSize: 11, fontFamily: MONO_FONT },
    axisLine: { show: true, onZero: false, lineStyle: { color: t.axis, width: 1 } },
    axisTick: { show: true, length: 4, lineStyle: { color: t.axis, width: 1 } },
    minorTick: { show: true, splitNumber: 5, length: 2.5, lineStyle: { color: t.axis, width: 0.75 } },
    splitLine: { show: true, lineStyle: { color: t.grid, width: 1 } },
    minorSplitLine: { show: true, lineStyle: { color: t.gridMinor, width: 1 } },
    axisLabel: { color: t.muted, fontSize: 10.5, fontFamily: MONO_FONT },
    ...extra,
  };
}

export function buildMtfOption(
  mtfItem,
  { selectedField = 'all', maxFrequency = 100, threshold30 = null, showT = true, showS = true, isDark = false } = {},
) {
  const t = themeTokens(isDark);
  const curves = (mtfItem?.curves || []).filter((c) => {
    if (selectedField !== 'all' && String(c.field_index) !== String(selectedField)) return false;
    if (c.kind === 'tangential' && !showT) return false;
    if (c.kind === 'sagittal' && !showS) return false;
    return true;
  });

  const series = curves.map((curve, idx) => {
    const kindCode = curve.kind === 'tangential' ? 'T' : 'S';
    const data = (curve.x || []).map((x, i) => [x, curve.y?.[i]]);
    const base = {
      name: `F${curve.field_index} ${kindCode}`,
      type: 'line',
      smooth: 0.18,
      showSymbol: false,
      symbolSize: 4,
      data,
      lineStyle: {
        width: curve.kind === 'tangential' ? 1.7 : 1.5,
        type: curve.kind === 'sagittal' ? 'dashed' : 'solid',
        color: fieldColor(curve.field_index, isDark),
      },
      itemStyle: { color: fieldColor(curve.field_index, isDark) },
      emphasis: { focus: 'series', lineStyle: { width: 2.3 } },
    };
    if (idx === 0 && threshold30 !== null && threshold30 !== undefined) {
      base.markLine = {
        symbol: 'none',
        silent: true,
        lineStyle: { color: t.gate, type: [4, 3], width: 1 },
        label: { color: t.gate, fontSize: 10, fontFamily: MONO_FONT },
        data: [
          { xAxis: 30, label: { formatter: '30 lp/mm', position: 'insideEndTop' } },
          { yAxis: threshold30, label: { formatter: `Gate ≥ ${threshold30}`, position: 'insideStartTop' } },
        ],
      };
    }
    return base;
  });

  return {
    animationDuration: 260,
    animationEasing: 'cubicOut',
    tooltip: {
      ...baseTooltip(t, 'axis'),
      axisPointer: { type: 'cross', lineStyle: { color: t.axis, width: 1, type: 'dashed' }, crossStyle: { color: t.axis } },
    },
    legend: {
      bottom: 4,
      type: 'scroll',
      icon: 'rect',
      itemWidth: 14,
      itemHeight: 2,
      itemGap: 14,
      textStyle: { color: t.muted, fontSize: 11, fontFamily: MONO_FONT },
    },
    grid: { left: 50, right: 20, top: 18, bottom: 62 },
    xAxis: precisionAxis(t, 'Spatial Freq (lp/mm)', { min: 0, max: maxFrequency }),
    yAxis: precisionAxis(t, 'MTF Modulus', { nameGap: 36, min: 0, max: 1 }),
    series,
  };
}

export function buildSpotOption(spotField, { airyRadiusUm = null, isDark = false, showLegend = false } = {}) {
  const t = themeTokens(isDark);
  const series = (spotField?.series || []).map((s, idx) => ({
    name: `${s.wavelength_um} μm`,
    type: 'scatter',
    symbolSize: 3.2,
    large: true,
    largeThreshold: 600,
    data: s.points || [],
    itemStyle: { color: wavelengthColor(idx, isDark), opacity: 0.84 },
  }));

  if (Number.isFinite(airyRadiusUm) && airyRadiusUm > 0) {
    const circle = Array.from({ length: 73 }, (_, i) => {
      const a = (i / 72) * Math.PI * 2;
      return [Math.cos(a) * airyRadiusUm, Math.sin(a) * airyRadiusUm];
    });
    series.push({
      name: `Airy r=${airyRadiusUm.toFixed(2)} μm (INFO)`,
      type: 'line',
      showSymbol: false,
      silent: true,
      data: circle,
      lineStyle: { color: t.text, width: 1, type: [4, 3], opacity: 0.65 },
    });
  }

  const allPts = (spotField?.series || []).flatMap((s) => s.points || []);
  const maxExt = Math.max(
    airyRadiusUm ? airyRadiusUm * 1.35 : 5,
    ...allPts.map(([x, y]) => Math.max(Math.abs(x || 0), Math.abs(y || 0)) * 1.15),
  );
  const bound = Number(maxExt.toPrecision(2));

  return {
    animationDuration: 220,
    tooltip: {
      ...baseTooltip(t, 'item'),
      formatter: (p) => `${p.seriesName}<br/>x=${Number(p.value[0]).toFixed(2)} μm, y=${Number(p.value[1]).toFixed(2)} μm`,
    },
    legend: showLegend
      ? { bottom: 2, textStyle: { color: t.muted, fontSize: 10.5, fontFamily: MONO_FONT }, itemWidth: 10, itemHeight: 6 }
      : { show: false },
    grid: { left: 44, right: 18, top: 18, bottom: showLegend ? 46 : 42, containLabel: false },
    xAxis: precisionAxis(t, 'X / μm', { nameGap: 22, min: -bound, max: bound, splitNumber: 4, minorTick: { show: false } }),
    yAxis: precisionAxis(t, 'Y / μm', { nameGap: 30, min: -bound, max: bound, splitNumber: 4, minorTick: { show: false } }),
    series,
  };
}

export function buildRayFanOption(curves, { xLabel = 'Pupil', yLabel = 'Ab / μm', yHalf = 20, isDark = false } = {}) {
  const t = themeTokens(isDark);
  const waveIndexMap = new Map();
  const series = (curves || []).map((c, idx) => {
    const key = String(c.wavelength_um ?? idx);
    if (!waveIndexMap.has(key)) waveIndexMap.set(key, waveIndexMap.size);
    const col = wavelengthColor(waveIndexMap.get(key), isDark);
    const data = (c.x || []).map((x, i) => [x, c.y?.[i]]);
    const base = {
      name: `${c.wavelength_um} μm`,
      type: 'line',
      smooth: 0.14,
      showSymbol: false,
      data,
      lineStyle: { width: 1.6, color: col },
      itemStyle: { color: col },
    };
    if (idx === 0) {
      base.markLine = {
        symbol: 'none',
        silent: true,
        label: { show: false },
        lineStyle: { color: t.refZero, width: 1, type: 'dashed' },
        data: [{ xAxis: 0 }, { yAxis: 0 }],
      };
    }
    return base;
  });

  return {
    animationDuration: 240,
    tooltip: baseTooltip(t, 'axis'),
    legend: {
      bottom: 4,
      icon: 'rect',
      itemWidth: 12,
      itemHeight: 2,
      itemGap: 14,
      textStyle: { color: t.muted, fontSize: 11, fontFamily: MONO_FONT },
    },
    grid: { left: 54, right: 18, top: 16, bottom: 62 },
    xAxis: precisionAxis(t, xLabel, { min: -1, max: 1, interval: 0.5 }),
    yAxis: precisionAxis(t, yLabel, { nameGap: 38, min: -yHalf, max: yHalf }),
    series,
  };
}

export function buildVerticalOpticalOption(curves, { xLabel, yLabel = '+Y Field', isDark = false } = {}) {
  const t = themeTokens(isDark);
  const waveIndexMap = new Map();
  let maxField = 1;
  let maxAbsX = 0.05;
  for (const c of curves || []) {
    for (const v of c.x || []) if (Number.isFinite(v)) maxField = Math.max(maxField, v);
    for (const v of c.y || []) if (Number.isFinite(v)) maxAbsX = Math.max(maxAbsX, Math.abs(v));
  }
  const boundX = Number((maxAbsX * 1.2).toPrecision(2)) || 0.1;

  const series = (curves || []).map((c, idx) => {
    const key = String(c.wavelength_um ?? idx);
    if (!waveIndexMap.has(key)) waveIndexMap.set(key, waveIndexMap.size);
    const col = wavelengthColor(waveIndexMap.get(key), isDark);
    const isSagittal = c.kind === 'sagittal';
    const data = (c.x || []).map((fieldVal, i) => [c.y?.[i], fieldVal]);
    const wl = Number.isFinite(Number(c.wavelength_um)) ? Number(c.wavelength_um).toFixed(3) : String(c.wavelength_um ?? '');
    const label = c.kind === 'distortion'
      ? `${wl} μm`
      : `${wl} ${isSagittal ? 'S' : 'T'}`;
    const base = {
      name: label,
      type: 'line',
      smooth: 0.18,
      showSymbol: false,
      data,
      lineStyle: { width: 1.6, type: isSagittal ? 'dashed' : 'solid', color: col },
      itemStyle: { color: col },
    };
    if (idx === 0) {
      base.markLine = {
        symbol: 'none',
        silent: true,
        label: { show: false },
        lineStyle: { color: t.refZero, width: 1, type: 'dashed' },
        data: [{ xAxis: 0 }],
      };
    }
    return base;
  });

  return {
    animationDuration: 240,
    tooltip: {
      ...baseTooltip(t, 'axis'),
      axisPointer: { type: 'cross', lineStyle: { color: t.axis } },
    },
    legend: {
      bottom: 4,
      type: 'plain',
      icon: 'rect',
      itemWidth: 11,
      itemHeight: 2,
      itemGap: 10,
      textStyle: { color: t.muted, fontSize: 10, fontFamily: MONO_FONT },
    },
    grid: { left: 50, right: 18, top: 16, bottom: 62 },
    xAxis: precisionAxis(t, xLabel, { min: -boundX, max: boundX }),
    yAxis: precisionAxis(t, yLabel, { nameGap: 34, min: 0, max: maxField }),
    series,
  };
}

export function buildLineCurvesOption(curves, { xLabel, yLabel, xMin = null, xMax = null, yMin = null, yMax = null, isDark = false } = {}) {
  const t = themeTokens(isDark);
  const series = (curves || []).map((c, idx) => ({
    name: `${c.wavelength_um ?? ''} μm ${c.kind === 'sagittal' ? 'S' : c.kind === 'tangential' ? 'T' : ''}`.trim(),
    type: 'line',
    smooth: 0.16,
    showSymbol: false,
    data: (c.x || []).map((x, i) => [x, c.y?.[i]]),
    lineStyle: { width: 1.6, type: c.kind === 'sagittal' ? 'dashed' : 'solid', color: wavelengthColor(idx, isDark) },
    itemStyle: { color: wavelengthColor(idx, isDark) },
  }));
  return {
    animationDuration: 240,
    tooltip: baseTooltip(t, 'axis'),
    legend: { bottom: 4, type: 'scroll', textStyle: { color: t.muted, fontSize: 11, fontFamily: MONO_FONT } },
    grid: { left: 50, right: 18, top: 18, bottom: 62 },
    xAxis: precisionAxis(t, xLabel, { min: xMin, max: xMax }),
    yAxis: precisionAxis(t, yLabel, { nameGap: 36, min: yMin, max: yMax }),
    series,
  };
}
