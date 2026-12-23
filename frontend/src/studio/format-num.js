/** Shared compact number formatters for OptiForge Studio components. */

const isFiniteNum = (v) => typeof v === 'number' && Number.isFinite(v);

/**
 * Format optical prescription numbers (radius, thickness, semi-diameter, conic),
 * preserving ±Infinity glyphs and clean decimal precision.
 */
export function fmtOpticalValue(value, { digits = null, maxFractionDigits = 5, empty = '—', passthrough = false } = {}) {
  if (value === 'Infinity' || value === Infinity) return '∞';
  if (value === '-Infinity' || value === -Infinity) return '−∞';
  if (value === null || value === undefined || value === '') return empty;
  if (digits !== null) {
    const n = Number(value);
    return Number.isFinite(n) ? n.toFixed(digits) : empty;
  }
  if (typeof value === 'number') {
    return Number.isFinite(value)
      ? value.toLocaleString('en-US', { useGrouping: false, maximumFractionDigits: maxFractionDigits })
      : empty;
  }
  return passthrough ? value : empty;
}

/** Format scientific optical metrics (WFE RMS, MTF, merit function, spot RMS). */
export function fmtMetric(v, empty = '—') {
  if (v === null || v === undefined) return empty;
  const n = Number(v);
  if (!Number.isFinite(n)) return empty;
  if (n === 0) return '0';
  if (Math.abs(n) < 0.0001) return n.toExponential(2);
  return n.toLocaleString(undefined, { maximumSignificantDigits: 4 });
}

/** Format Maréchal / Strehl ratio with `< 0.001` floor. */
export function fmtStrehl(v, empty = '—') {
  if (v === null || v === undefined) return empty;
  const n = Number(v);
  if (!Number.isFinite(n)) return empty;
  return n < 0.001 ? '< 0.001' : n.toFixed(3);
}

/** Fixed-decimal formatter for telemetry, reports, and A/B comparisons. */
export function fmtFixed(v, digits = 2, empty = '—') {
  return isFiniteNum(v) ? Number(v).toFixed(digits) : empty;
}

/** Signed fixed-decimal formatter for deltas. */
export function fmtSigned(v, digits = 4, empty = '—') {
  return isFiniteNum(v) ? `${v > 0 ? '+' : ''}${Number(v).toFixed(digits)}` : empty;
}
