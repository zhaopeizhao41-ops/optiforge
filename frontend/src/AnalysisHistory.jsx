import React, { useMemo } from 'react';
import { GitCompareArrows, MessageSquare, RefreshCw } from 'lucide-react';
import { Button } from './ui.jsx';
import { SurfacePicker } from './SurfacePicker.jsx';
import { analysisNames } from './workbench-analysis.js';
import { analysisComparisonReason, historicalMetrics } from './workbench-analysis-history.js';
import { useWorkbenchAnalysisHistory } from './use-workbench-analysis-history.js';
import { useLocale } from './studio/i18n.js';
import {
  computeAnalysisComparison,
  formatComparisonAgentPrompt,
  localizeComparisonReason,
  localizeCoverageWarning,
  localizeHistoryError,
  localizeVerdictCriteria,
} from './studio/analysis-comparison.js';
import { isSimulatedEngine } from './studio/optical-metrics.js';
import './analysis-history.css';

const ANALYSIS_NAMES_EN = {
  mtf: 'MTF',
  wavefront: 'Wavefront',
  spot: 'Spot Diagram',
  ray_fan: 'Ray Aberration',
  field_curvature: 'Field Curvature & Distortion',
};

const time = (value, isEn = false) => new Date(value).toLocaleString(isEn ? 'en-US' : 'zh-CN');
const fmtNum = (value, isEn, digits = 4) => {
  if (typeof value !== 'number' || !Number.isFinite(value)) return isEn ? 'N/A' : '未提供';
  return value.toLocaleString(undefined, { maximumSignificantDigits: digits });
};
const fmtDelta = (deltaObj, { unit = '', digits = 4, showPct = true } = {}) => {
  if (!deltaObj || deltaObj.delta === null) return '—';
  const sign = deltaObj.delta > 0 ? '+' : '';
  const base = `${sign}${deltaObj.delta.toFixed(digits)}${unit ? ` ${unit}` : ''}`;
  if (showPct && deltaObj.pct !== null && Number.isFinite(deltaObj.pct)) {
    const pSign = deltaObj.pct > 0 ? '+' : '';
    return `${base} (${pSign}${deltaObj.pct.toFixed(1)}%)`;
  }
  return base;
};
const deltaBadgeCls = (dir) => (
  dir === 'improved' ? 'badge-pass' : dir === 'regressed' ? 'badge-fail' : 'badge-info'
);

const optionLabel = (entry, isEn) => (isEn
  ? `Rev ${entry.source.model_revision} · Config ${entry.source.configuration} · ${time(entry.finished_at, true)}${entry.status === 'partial' ? ' · Partial' : ''}`
  : `修订 ${entry.source.model_revision} · 配置 ${entry.source.configuration} · ${time(entry.finished_at, false)}${entry.status === 'partial' ? ' · 部分结果' : ''}`);

function SourceSettings({ result, isEn }) {
  const source = result.source;
  const rows = isEn
    ? [
      ['Result', result.result_id], ['Engine', result.engine], ['Project', source.model_project],
      ['Instance', source.service_instance_id], ['Model', source.model_id], ['Revision', source.model_revision],
      ['Config', source.configuration], ['State Ver.', source.source_state_version], ['Finished', time(result.finished_at, true)],
    ]
    : [
      ['结果', result.result_id], ['引擎', result.engine], ['工程', source.model_project],
      ['服务实例', source.service_instance_id], ['模型', source.model_id], ['模型修订', source.model_revision],
      ['配置', source.configuration], ['观察状态版本', source.source_state_version], ['完成时间', time(result.finished_at, false)],
    ];
  return (
    <details className="quality-history-source">
      <summary>{isEn ? 'Source & Settings' : '来源与设置'}</summary>
      <dl aria-label={isEn ? 'Analysis record source' : '分析记录来源'}>
        {rows.map(([key, value]) => <div key={key}><dt>{key}</dt><dd>{value}</dd></div>)}
      </dl>
      <h4>{isEn ? 'Recorded Settings & Physical Coverage' : '记录时设置与物理覆盖范围'}</h4>
      <pre>{JSON.stringify({
        settings: result.settings,
        comparison_context: result.comparison_context ?? (isEn ? 'Missing — cannot compare directly' : '缺失，不能直接比较'),
        model_metadata: result.model_metadata
          ? {
            units: result.model_metadata.units,
            configuration: result.model_metadata.configuration,
            fields: result.model_metadata.fields,
            wavelengths: result.model_metadata.wavelengths,
          }
          : (isEn ? 'N/A' : '未提供'),
        items: Object.fromEntries(Object.entries(result.items).map(([kind, item]) => [kind, {
          status: item?.status,
          coverage: item?.coverage,
          effective_settings: item?.effective_settings,
          fields: Array.isArray(item?.fields) ? item.fields.filter((field) => field && typeof field === 'object').map((field) => ({
            field_index: field.field_index,
            effective_settings: field.effective_settings,
            statistics_comparison: field.statistics_comparison,
            grid: field.grid
              ? {
                unit: field.grid.unit,
                coordinates: field.grid.coordinates,
                orientation: field.grid.orientation,
                statistics_source: field.grid.statistics_source,
                mask_source: field.grid.mask_source,
                strehl_method: field.grid.strehl_method,
              }
              : undefined,
          })) : undefined,
        }])),
      }, null, 2)}</pre>
    </details>
  );
}

function HistoryResult({ value, side, numeric, isEn, demoMode = false }) {
  const result = value.result;
  const metrics = historicalMetrics(result);
  const simulated = isSimulatedEngine(result.engine, demoMode);
  return (
    <article className="quality-history-card" data-analysis-history-id={result.result_id} data-analysis-history-side={side}>
      <div className="quality-history-card-heading">
        <h3>{side} · {isEn ? 'Snapshot' : '历史记录'}</h3>
        <div className="flex items-center gap-1.5">
          <span className={`badge-status !text-[10px] !py-0 ${simulated ? 'badge-warn' : 'badge-info'}`} data-history-engine-badge={simulated ? 'SIM' : 'NATIVE'}>
            {simulated ? 'SIM' : 'NATIVE'}
          </span>
          <span className="quality-history-verdict">{isEn ? `Original ${result.overall}` : `原判据 ${result.overall}`}</span>
        </div>
      </div>
      <p className="quality-history-meta">
        {isEn
          ? `Rev ${result.source.model_revision} · Config ${result.source.configuration} · ${time(result.finished_at, true)}`
          : `修订 ${result.source.model_revision} · 配置 ${result.source.configuration} · ${time(result.finished_at, false)}`}
      </p>
      {result.status === 'partial' && (
        <p className="quality-history-warning" role="status">
          {isEn ? 'Partial result · Some analysis items did not complete' : '部分结果 · 存在未完成分析项目'}
        </p>
      )}
      {numeric ? (
        <>
          <dl className="quality-history-metrics" data-analysis-history-numeric>
            <div><dt>{isEn ? 'Min MTF · 30 lp/mm' : '最低 MTF · 30 lp/mm'}</dt><dd>{fmtNum(metrics.mtf, isEn, 6)}</dd></div>
            <div><dt>{isEn ? 'Worst Field RMS / λ' : '最差覆盖视场 RMS / λ'}</dt><dd>{fmtNum(metrics.rms, isEn, 6)}</dd></div>
            <div><dt>{isEn ? 'Est. Strehl' : 'Strehl · 估算'}</dt><dd>{fmtNum(metrics.strehl, isEn, 6)}</dd></div>
          </dl>
          <p className="quality-history-meta">
            {isEn ? 'Native statistics verified: ' : '原生统计核验：'}
            {metrics.verified === true ? (isEn ? 'Verified' : '已核对') : metrics.verified === false ? (isEn ? 'Unverified' : '未通过') : (isEn ? 'Unknown' : '未知')}
            {metrics.worstField ? (isEn ? ` · Worst Field F${metrics.worstField}` : ` · 最差覆盖视场 F${metrics.worstField}`) : ''}
          </p>
          <p className="quality-history-meta">
            {isEn ? 'MTF Threshold: ' : 'MTF 阈值：'}
            {metrics.mtfThreshold === null
              ? (isEn ? 'Not specified; original verdict preserved' : '未指定或未提供，保留原判据')
              : fmtNum(metrics.mtfThreshold, isEn, 6)}
          </p>
          <ol className="quality-history-verdicts" aria-label={isEn ? 'Original analysis verdicts' : '原始分析判据'}>
            {result.settings.analyses.map((kind) => {
              const row = result.verdicts.find((item) => item.analysis === kind);
              const item = result.items[kind];
              const name = isEn ? (ANALYSIS_NAMES_EN[kind] || kind) : (analysisNames[kind] || kind);
              return (
                <li key={kind}>
                  <div>
                    <strong>{name}</strong>
                    <span>{row?.verdict ?? (isEn ? 'N/A' : '未提供')}</span>
                  </div>
                  <p>
                    {item?.status === 'error'
                      ? (typeof item.message === 'string' && item.message) || (isEn ? 'Item failed' : '此项未完成')
                      : item?.status !== 'success'
                        ? (isEn ? 'Not computed or incomplete' : '此项未计算或未完成')
                        : localizeVerdictCriteria(row, isEn, simulated) || (isEn ? 'No criteria recorded' : '未提供判据')}
                  </p>
                  {typeof row?.coverage_warning === 'string' && row.coverage_warning && (
                    <p>{localizeCoverageWarning(row.coverage_warning, isEn)}</p>
                  )}
                  {row?.evidence?.full_field_table === false && <p>{isEn ? 'Selected fields only' : '仅覆盖所选视场'}</p>}
                  {row?.evidence !== undefined && (
                    <details>
                      <summary>{isEn ? 'Raw Verdict Evidence' : '原始判据证据'}</summary>
                      <pre>{JSON.stringify(row.evidence, null, 2)}</pre>
                    </details>
                  )}
                </li>
              );
            })}
          </ol>
          <p className="quality-history-meta">
            {isEn
              ? 'Spot & Ray Fan remain diagnostic (INFO is not a pass gate). Strehl is Maréchal-estimated.'
              : '点列与光线像差保持诊断项；INFO 不代表验收通过。Strehl 数值为估算。'}
          </p>
        </>
      ) : (
        <p className="quality-history-meta">
          {isEn
            ? 'Numeric comparison hidden for incompatible pair. Clear comparison B to inspect individually.'
            : '当前组合不显示数值对比，可取消对比后单独回看。'}
        </p>
      )}
      <SourceSettings result={result} isEn={isEn} />
    </article>
  );
}

function ResultSlot({ value, side, status, error, numeric, isEn, demoMode = false }) {
  const locale = isEn ? 'en' : 'zh';
  return value
    ? <HistoryResult key={value.result.result_id} value={value} side={side} numeric={numeric} isEn={isEn} demoMode={demoMode} />
    : (
      <div className="quality-history-empty" role={error ? 'alert' : 'status'}>
        {localizeHistoryError(error, locale) || (status === 'loading' ? (isEn ? 'Loading analysis record…' : '正在读取分析记录') : (isEn ? 'Select an analysis record' : '请选择分析记录'))}
      </div>
    );
}

export default function AnalysisHistory({ sync, onAskAgent = null, onClose = null }) {
  const { locale, t } = useLocale();
  const isEn = locale === 'en';
  const history = useWorkbenchAnalysisHistory(sync);
  const comparing = Boolean(history.compare);
  const rawReason = comparing ? analysisComparisonReason(history.left?.result, history.right?.result) : '';
  const reason = localizeComparisonReason(rawReason, locale);
  const numeric = !comparing || !rawReason;

  const comparison = useMemo(() => {
    if (!comparing || !numeric || !history.left?.result || !history.right?.result) return null;
    return computeAnalysisComparison(history.left.result, history.right.result);
  }, [comparing, numeric, history.left?.result, history.right?.result]);

  const handleAskCompare = () => {
    if (!onAskAgent || !comparison || !history.left?.result || !history.right?.result) return;
    const prompt = formatComparisonAgentPrompt(history.left.result, history.right.result, comparison, locale);
    onClose?.();
    onAskAgent(prompt);
  };

  const quickCompareSecond = () => {
    const other = history.entries.find((e) => e.id !== history.selected);
    if (other) history.compareWith(other.id);
  };

  return (
    <section className="quality-history" aria-label={isEn ? 'Analysis History & A/B Comparison' : '历史像质回看'}>
      <div className="quality-history-heading">
        <div>
          <p>{isEn ? 'Session Analysis History · Read-Only' : '本次服务会话 · 历史分析只读'}</p>
          <p>{isEn ? 'Historical records reflect the model and settings at capture time.' : '历史记录只对应当时模型与设置，不代表当前像质或阶段验收。'}</p>
        </div>
        <div className="flex items-center gap-1.5 flex-shrink-0">
          {!comparing && history.entries.length >= 2 && (
            <button
              type="button"
              data-action="quick-compare-ab"
              onMouseDown={(e) => e.preventDefault()}
              onClick={quickCompareSecond}
              className="chip-btn is-active !h-8 !px-3 text-xs"
            >
              <GitCompareArrows size={13} />
              <span>{t('analysis.compare_ab')}</span>
            </button>
          )}
          <Button
            aria-label={isEn ? 'Refresh analysis history' : '刷新分析历史'}
            disabled={['loading', 'offline', 'unavailable'].includes(history.status)}
            onClick={history.refresh}
          >
            <RefreshCw size={15} />{isEn ? 'Refresh' : '刷新'}
          </Button>
        </div>
      </div>

      <p className="quality-history-note">
        {isEn
          ? 'Caches up to 8 session entries (cleared on service restart). Viewing never runs analysis or mutates the model.'
          : '本会话最多缓存 8 项；较早结果可能被淘汰，重启服务后清空。回看不会运行分析或恢复模型。'}
      </p>

      {history.status === 'offline' ? (
        <p className="quality-history-empty" role="status">
          {isEn ? 'Connection or project scope changed; analysis history unavailable.' : '连接或工程来源已变化，分析历史暂不显示。'}
        </p>
      ) : history.status === 'unavailable' ? (
        <p className="quality-history-empty" role="status">
          {isEn ? 'Current service does not expose session analysis history.' : '当前服务未提供分析历史目录，请更新服务后重新读取。'}
        </p>
      ) : history.error ? (
        <p className="quality-history-empty" role="alert">{localizeHistoryError(history.error, locale)}</p>
      ) : !history.entries.length ? (
        <p className="quality-history-empty" role="status">
          {history.status === 'loading'
            ? (isEn ? 'Loading analysis history…' : '正在读取分析历史')
            : (isEn ? 'No analysis records in this session yet.' : '本次服务会话暂无可用分析记录。')}
        </p>
      ) : (
        <>
          <div className="quality-history-selectors">
            <div>
              <span>{isEn ? 'Baseline Record (A)' : '查看分析记录 (A)'}</span>
              <SurfacePicker
                label={isEn ? 'Baseline Record (A)' : '查看分析记录 (A)'}
                value={history.selected}
                options={history.entries.map((entry) => ({ value: entry.id, label: optionLabel(entry, isEn) }))}
                onChange={history.select}
              />
            </div>
            <div>
              <span>{isEn ? 'Compare With (B)' : '对比分析记录 (B)'}</span>
              <SurfacePicker
                label={isEn ? 'Compare With (B)' : '对比分析记录 (B)'}
                value={history.compare || ''}
                options={[
                  { value: '', label: isEn ? 'None (Single View)' : '不对比' },
                  ...history.entries.filter((entry) => entry.id !== history.selected).map((entry) => ({ value: entry.id, label: optionLabel(entry, isEn) })),
                ]}
                onChange={history.compareWith}
              />
            </div>
          </div>

          {comparing && (
            <p className="quality-history-comparison" role="status">
              {reason || (isEn ? 'Matching source & statistics conventions · Quantitative A → B comparison enabled.' : '来源与统计口径一致 · 已启用 A → B 定量像质对比。')}
            </p>
          )}

          {/* Quantitative A -> B Delta Summary + Per-Field Comparison Matrix */}
          {comparison && (
            <div className="space-y-3 mb-5" data-testid="analysis-ab-delta">
              <div className="instrument-sheet divide-y divide-[var(--st-line)]">
                <div className="px-4 py-2.5 flex items-center justify-between flex-wrap gap-2">
                  <div className="flex items-center gap-2 text-xs">
                    <GitCompareArrows size={14} className="text-[var(--st-muted)]" />
                    <span className="font-semibold">{t('analysis.compare_delta_title')}</span>
                    <span className="font-mono-tech text-[11px] text-[var(--st-muted)]">
                      A (r{comparison.revA ?? '?'}) → B (r{comparison.revB ?? '?'})
                    </span>
                  </div>
                  {onAskAgent && (
                    <button
                      type="button"
                      data-action="ask-agent-compare"
                      onMouseDown={(e) => e.preventDefault()}
                      onClick={handleAskCompare}
                      className="chip-btn is-active !h-7 !px-2.5 text-[11px]"
                    >
                      <MessageSquare size={12} />
                      <span>{t('analysis.ask_compare_agent')}</span>
                    </button>
                  )}
                </div>

                <div className="grid grid-cols-2 lg:grid-cols-4 divide-y lg:divide-y-0 lg:divide-x divide-[var(--st-line)]">
                  {[
                    {
                      label: isEn ? 'Wavefront RMS' : '波前 RMS',
                      d: comparison.summary.wavefrontRms,
                      unit: 'λ',
                      digits: 4,
                    },
                    {
                      label: isEn ? 'Est. Strehl' : 'Strehl 估计',
                      d: comparison.summary.strehl,
                      unit: '',
                      digits: 3,
                    },
                    {
                      label: 'MTF @ 30 lp/mm',
                      d: comparison.summary.mtf30,
                      unit: '',
                      digits: 3,
                    },
                    {
                      label: isEn ? 'Max Distortion' : '最大几何畸变',
                      d: comparison.summary.maxDistortion,
                      unit: '%',
                      digits: 2,
                    },
                  ].map(({ label, d, unit, digits }) => (
                    <div key={label} className="px-4 py-3 space-y-1.5">
                      <div className="text-[11px] text-[var(--st-muted)]">{label}</div>
                      <div className="text-[12.5px] font-mono-tech font-semibold">
                        {d.a != null ? d.a.toFixed(digits) : '—'} → {d.b != null ? d.b.toFixed(digits) : '—'}{unit ? ` ${unit}` : ''}
                      </div>
                      <span className={`badge-status font-mono-tech !text-[10.5px] ${deltaBadgeCls(d.direction)}`}>
                        Δ {fmtDelta(d, { unit, digits })}
                      </span>
                    </div>
                  ))}
                </div>
              </div>

              {comparison.fields.length > 0 && (
                <div className="instrument-sheet" data-testid="analysis-ab-field-table">
                  <div className="px-4 py-2 border-b border-[var(--st-line)] flex items-center justify-between text-xs">
                    <span className="font-semibold">{t('analysis.compare_field_title')}</span>
                    <span className="font-mono-tech text-[11px] text-[var(--st-muted)]">
                      {comparison.fields.length} {isEn ? 'fields' : '个视场'}
                    </span>
                  </div>
                  <div className="overflow-x-auto">
                    <table className="lde-table">
                      <thead>
                        <tr>
                          <th>{isEn ? 'Field' : '视场'}</th>
                          <th>{isEn ? 'Wavefront RMS (λ)' : '波前 RMS (λ)'}</th>
                          <th>Strehl</th>
                          <th>MTF @ 30</th>
                          <th>{isEn ? 'Spot RMS (μm · INFO)' : '点列 RMS (μm · 诊断)'}</th>
                        </tr>
                      </thead>
                      <tbody>
                        {comparison.fields.map((row) => (
                          <tr key={row.field}>
                            <td className="font-semibold font-mono-tech">F{row.field}</td>
                            <td className="font-mono-tech">
                              <span className="text-[var(--st-muted)]">
                                {row.wavefrontRms.a != null ? row.wavefrontRms.a.toFixed(4) : '—'} → {row.wavefrontRms.b != null ? row.wavefrontRms.b.toFixed(4) : '—'}
                              </span>
                              {row.wavefrontRms.delta !== null && (
                                <span className={`ml-1.5 badge-status !text-[10px] !py-0 ${deltaBadgeCls(row.wavefrontRms.direction)}`}>
                                  {fmtDelta(row.wavefrontRms, { digits: 4, showPct: false })}
                                </span>
                              )}
                            </td>
                            <td className="font-mono-tech">
                              <span className="text-[var(--st-muted)]">
                                {row.strehl.a != null ? row.strehl.a.toFixed(3) : '—'} → {row.strehl.b != null ? row.strehl.b.toFixed(3) : '—'}
                              </span>
                              {row.strehl.delta !== null && (
                                <span className={`ml-1.5 badge-status !text-[10px] !py-0 ${deltaBadgeCls(row.strehl.direction)}`}>
                                  {fmtDelta(row.strehl, { digits: 3, showPct: false })}
                                </span>
                              )}
                            </td>
                            <td className="font-mono-tech">
                              <span className="text-[var(--st-muted)]">
                                {row.mtf30.a != null ? row.mtf30.a.toFixed(3) : '—'} → {row.mtf30.b != null ? row.mtf30.b.toFixed(3) : '—'}
                              </span>
                              {row.mtf30.delta !== null && (
                                <span className={`ml-1.5 badge-status !text-[10px] !py-0 ${deltaBadgeCls(row.mtf30.direction)}`}>
                                  {fmtDelta(row.mtf30, { digits: 3, showPct: false })}
                                </span>
                              )}
                            </td>
                            <td className="font-mono-tech text-[var(--st-muted)]">
                              <span>
                                {row.spotRms.a != null ? row.spotRms.a.toFixed(2) : '—'} → {row.spotRms.b != null ? row.spotRms.b.toFixed(2) : '—'}
                              </span>
                              {row.spotRms.delta !== null && (
                                <span className="ml-1.5 badge-status badge-info !text-[10px] !py-0">
                                  {fmtDelta(row.spotRms, { digits: 2, showPct: false })}
                                </span>
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}
            </div>
          )}

          <div className={`quality-history-results ${comparing ? 'is-comparing' : ''}`}>
            <ResultSlot value={history.left} side="A" status={history.leftStatus} error={history.leftError} numeric={numeric} isEn={isEn} demoMode={Boolean(sync?.demoMode)} />
            {comparing && <ResultSlot value={history.right} side="B" status={history.rightStatus} error={history.rightError} numeric={numeric} isEn={isEn} demoMode={Boolean(sync?.demoMode)} />}
          </div>
        </>
      )}
    </section>
  );
}
