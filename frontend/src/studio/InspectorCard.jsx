import React, { useEffect, useState } from 'react';
import { AnimatePresence, motion } from 'motion/react';
import { ChevronLeft, ChevronRight, MessageSquare, PanelRightClose, RefreshCw } from 'lucide-react';
import { SurfacePicker } from '../SurfacePicker.jsx';
import { useLocale } from './i18n.js';
import { lookupOpticalGlass, parseSurfaceFromScope, powerScaleToInverseMeters } from './optical-metrics.js';

const PILL_SPRING = { type: 'spring', stiffness: 520, damping: 38, mass: 0.7 };
const TAB_EASE = [0.22, 1, 0.36, 1];

const format = (value) => value === 'Infinity' ? '∞' : value === '-Infinity' ? '−∞'
  : typeof value === 'number' ? value.toLocaleString('en-US', { useGrouping: false, maximumFractionDigits: 5 }) : '—';
const dotClass = (status) => status === 'critical' ? 'dot-fail' : status === 'warn' ? 'dot-warn' : status === 'info' ? 'dot-muted' : 'dot-pass';

export default function InspectorCard({
  sync,
  selected,
  onSelect,
  onCollapse,
  dfm: externalDfm = undefined,
  loadingDfm: externalLoadingDfm = false,
  onReloadDfm = null,
  telemetry = null,
  tabRequest = null,
  onAskAgent = null,
}) {
  const { locale, t } = useLocale();
  const isEn = locale === 'en';
  const model = sync.snapshot?.model;
  const [tab, setTab] = useState('props');
  const [localDfm, setLocalDfm] = useState(null);
  const [localLoadingDfm, setLocalLoadingDfm] = useState(false);

  const dfm = externalDfm !== undefined ? externalDfm : localDfm;
  const loadingDfm = externalDfm !== undefined ? externalLoadingDfm : localLoadingDfm;

  useEffect(() => {
    if (tabRequest?.tab) setTab(tabRequest.tab);
  }, [tabRequest]);

  const surfaceName = (surface, last) =>
    surface.index === 0 ? t('inspector.object')
      : surface.index === last ? t('inspector.image')
        : surface.comment || (surface.is_stop ? t('inspector.stop') : t('inspector.surface'));

  const loadDfm = async () => {
    if (onReloadDfm) {
      await onReloadDfm();
      return;
    }
    setLocalLoadingDfm(true);
    try {
      setLocalDfm(await sync.api.checkDfm());
    } catch {
      setLocalDfm(null);
    } finally {
      setLocalLoadingDfm(false);
    }
  };

  useEffect(() => {
    if (externalDfm !== undefined) return;
    if (sync.engine?.model_revision) loadDfm();
    else setLocalDfm(null);
  }, [externalDfm, sync.engine?.service_instance_id, sync.engine?.model_id, sync.engine?.model_revision]);

  const surfaces = model?.surfaces || [];
  const position = surfaces.findIndex((s) => s.index === selected);
  const surface = surfaces[position];
  const last = surfaces.at(-1)?.index;
  const step = (delta) => {
    if (!surfaces.length) return;
    const base = position >= 0 ? position : 0;
    onSelect(surfaces[(base + delta + surfaces.length) % surfaces.length].index);
  };

  const glassInfo = surface ? lookupOpticalGlass(surface.material) : null;
  const elemMetrics = surface
    ? (telemetry?.glassesUsed || []).find((g) => g.surfaceIndex === surface.index)
      || (telemetry?.glassesUsed || []).find((g) => g.backSurfaceIndex === surface.index)
      || null
    : null;
  const paraxialRow = surface
    ? (telemetry?.paraxialSurfaces || []).find((row) => row.index === surface.index) || null
    : null;
  const powerScale = powerScaleToInverseMeters(model?.units || 'mm');
  const dfmDot = dfm?.summary ? (dfm.summary.critical > 0 ? 'dot-fail' : dfm.summary.warn > 0 ? 'dot-warn' : 'dot-pass') : null;

  const askAboutSurface = () => {
    if (!onAskAgent || !surface) return;
    const prompt = isEn
      ? `Review surface S${surface.index} (${surface.comment || surface.type}, R=${format(surface.radius)}, T=${format(surface.thickness)}, Mat=${surface.material || 'AIR'}, SD=${format(surface.semi_diameter)}): evaluate aberration contribution, ray incidence angle risk, and DFM margin.`
      : `请分析 S${surface.index}（${surface.comment || surface.type}，R=${format(surface.radius)}，T=${format(surface.thickness)}，材料=${surface.material || 'AIR'}，半口径=${format(surface.semi_diameter)}）的像差贡献、光线入射角风险与加工余量，并给出优化建议。`;
    onAskAgent(prompt);
  };

  const askAboutDfm = () => {
    if (!onAskAgent || !dfm) return;
    const issues = (dfm.findings || []).filter((f) => f.level === 'critical' || f.level === 'warn').slice(0, 5);
    const summary = issues.map((f) => `${f.scope}: ${f.message}`).join('; ');
    const prompt = isEn
      ? `Diagnose the active DFM findings (${dfm.summary.critical} critical, ${dfm.summary.warn} warnings): ${summary || 'full DFM review'}. Suggest minimal optical prescription adjustments to clear all violations without degrading image quality.`
      : `请针对当前 DFM 体检发现的问题（严重 ${dfm.summary.critical} 项、警告 ${dfm.summary.warn} 项：${summary || '全面制造体检'}），给出兼顾像质与可制造性的最小改动修复建议。`;
    onAskAgent(prompt);
  };

  return (
    <aside className="glass-surface rounded-2xl w-[264px] max-h-full flex flex-col overflow-hidden" aria-label="Inspector">
      <div className="px-2.5 py-2 flex items-center justify-between border-b border-[var(--st-line)]">
        <div className="seg-control !p-0.5">
          {[
            ['props', t('inspector.props'), null],
            ['dfm', t('inspector.dfm'), dfmDot],
          ].map(([tid, tlbl, dot]) => (
            <button
              key={tid}
              type="button"
              onMouseDown={(e) => e.preventDefault()}
              className={`seg-item !h-6 !px-2.5 text-[11.5px] ${tab === tid ? 'is-active' : ''}`}
              onClick={() => setTab(tid)}
            >
              {tab === tid && <motion.span className="seg-pill-bg" layoutId="inspector-tab-pill" transition={PILL_SPRING} />}
              <span className="inline-flex items-center gap-1.5">
                <span>{tlbl}</span>
                {dot && <span className={`status-dot ${dot}`} />}
              </span>
            </button>
          ))}
        </div>
        <div className="flex items-center gap-0.5">
          {tab === 'dfm' && (
            <button type="button" onMouseDown={(e) => e.preventDefault()} className="icon-btn" title={t('inspector.recheck_dfm')} onClick={loadDfm} disabled={loadingDfm}>
              <RefreshCw size={13} className={loadingDfm ? 'animate-spin' : ''} />
            </button>
          )}
          <button type="button" onMouseDown={(e) => e.preventDefault()} className="icon-btn" title={t('inspector.collapse')} onClick={onCollapse}>
            <PanelRightClose size={14} />
          </button>
        </div>
      </div>

      <div className="p-3 overflow-y-auto text-xs">
        <AnimatePresence mode="wait" initial={false}>
        {tab === 'props' ? (
          <motion.div
            key="inspector-props"
            initial={{ opacity: 0, y: 4 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -3 }}
            transition={{ duration: 0.14, ease: TAB_EASE }}
            className="space-y-3"
          >
          {!model || !surface ? (
            <div className="py-6 text-center text-[var(--st-muted)]">{t('inspector.no_model')}</div>
          ) : (
            <>
              <div className="flex items-center justify-between gap-1.5">
                <SurfacePicker
                  key={model.filepath || model.name}
                  value={selected}
                  onChange={onSelect}
                  options={surfaces.map((item) => ({ value: item.index, label: `S${item.index} · ${surfaceName(item, last)}` }))}
                />
                <div className="flex items-center flex-shrink-0">
                  <button type="button" onMouseDown={(e) => e.preventDefault()} className="icon-btn" aria-label="Prev" onClick={() => step(-1)}><ChevronLeft size={14} /></button>
                  <button type="button" onMouseDown={(e) => e.preventDefault()} className="icon-btn" aria-label="Next" onClick={() => step(1)}><ChevronRight size={14} /></button>
                </div>
              </div>

              <div className="grid grid-cols-2 gap-1.5">
                {[
                  [t('inspector.radius'), format(surface.radius), model.units, null],
                  [t('inspector.thickness'), format(surface.thickness), model.units, null],
                  [t('inspector.material'), surface.material || 'AIR', '', glassInfo ? `${glassInfo.nd.toFixed(3)} / ${glassInfo.vd.toFixed(1)}` : null],
                  [t('inspector.semi_dia'), format(surface.semi_diameter), model.units, null],
                  [t('inspector.conic'), format(surface.conic), '', null],
                  [t('inspector.type'), String(surface.type).split('.').at(-1), '', null],
                ].map(([label, val, unit, sub]) => (
                  <div key={label} className="px-2.5 py-2 rounded-xl bg-[var(--st-soft)] border border-[var(--st-line)]">
                    <div className="text-[10px] text-[var(--st-muted)]">{label}</div>
                    <div className="font-semibold font-mono-tech text-[12.5px] mt-0.5 truncate" title={`${val} ${unit}`}>
                      {val}{unit ? <span className="text-[10px] font-normal text-[var(--st-muted)] ml-0.5">{unit}</span> : null}
                    </div>
                    {sub && <div className="text-[9.5px] font-mono-tech text-[var(--st-muted)] mt-0.5 truncate">{sub}</div>}
                  </div>
                ))}
              </div>

              {elemMetrics?.elementEfl != null && (
                <div className="px-2.5 py-1.5 rounded-xl bg-[var(--st-soft)]/70 border border-[var(--st-line)] space-y-1 text-[10.5px] font-mono-tech">
                  <div className="flex items-center justify-between gap-1.5">
                    <span className="text-[var(--st-muted)] truncate">
                      {elemMetrics.label} · {elemMetrics.shape}
                      {elemMetrics.isCemented && (
                        <span className="ml-1 badge-status badge-info !py-0 !px-1 !text-[9.5px]">
                          {t('inspector.cemented_badge')} {elemMetrics.cementedGroup}
                        </span>
                      )}
                    </span>
                    <span className="font-semibold text-[var(--st-text)] flex-shrink-0">
                      f {elemMetrics.elementEfl > 0 ? '+' : ''}{elemMetrics.elementEfl.toFixed(1)} {model.units}
                    </span>
                  </div>
                  {elemMetrics.isCemented && elemMetrics.groupEfl != null && (
                    <div className="flex items-center justify-between text-[10px] text-[var(--st-muted)]">
                      <span>{elemMetrics.cementedGroup} (ABCD)</span>
                      <span>f {elemMetrics.groupEfl > 0 ? '+' : ''}{elemMetrics.groupEfl.toFixed(1)} {model.units}</span>
                    </div>
                  )}
                </div>
              )}

              {paraxialRow && !paraxialRow.isImage && (
                <div
                  data-testid="inspector-paraxial-card"
                  className="px-2.5 py-2 rounded-xl bg-[var(--st-soft)]/70 border border-[var(--st-line)] space-y-1 text-[10.5px] font-mono-tech"
                >
                  <div className="flex items-center justify-between gap-1.5">
                    <span className="text-[10px] text-[var(--st-muted)] font-sans">{t('inspector.paraxial_readout')}</span>
                    {paraxialRow.raidRisk === 'high' || paraxialRow.raidRisk === 'warn' ? (
                      <span className={`badge-status !py-0 !px-1.5 !text-[9.5px] ${paraxialRow.raidRisk === 'high' ? 'badge-fail' : 'badge-warn'}`}>
                        RAID {Math.abs(paraxialRow.incidenceDeg).toFixed(1)}°
                      </span>
                    ) : paraxialRow.isCemented ? (
                      <span className="badge-status badge-info !py-0 !px-1.5 !text-[9.5px]">{t('inspector.cemented_badge')}</span>
                    ) : null}
                  </div>
                  <div className="grid grid-cols-2 gap-x-2 gap-y-0.5 text-[10.5px]">
                    <span className="text-[var(--st-muted)]">
                      y <strong className="text-[var(--st-text)] font-medium">{paraxialRow.y.toFixed(3)}</strong>
                    </span>
                    <span className="text-[var(--st-muted)]">
                      i <strong className="text-[var(--st-text)] font-medium">{paraxialRow.incidenceDeg.toFixed(1)}°</strong>
                    </span>
                    <span className="text-[var(--st-muted)]">
                      u′ <strong className="text-[var(--st-text)] font-medium">{paraxialRow.uAfter.toFixed(4)}</strong>
                    </span>
                    <span className="text-[var(--st-muted)]">
                      φ <strong className="text-[var(--st-text)] font-medium">{(paraxialRow.surfacePower * powerScale).toFixed(1)} m⁻¹</strong>
                    </span>
                    <span className="text-[var(--st-muted)] col-span-2">
                      Petzval <strong className="text-[var(--st-text)] font-medium">{(paraxialRow.petzval * powerScale).toFixed(2)} m⁻¹</strong>
                    </span>
                  </div>
                </div>
              )}

              <details className="pt-1 border-t border-[var(--st-line)]">
                <summary className="cursor-pointer text-[11px] font-medium text-[var(--st-muted)] py-1">
                  {model.settings.aperture_type.split('.').at(-1)} {format(model.settings.aperture_value)} · {model.fields.length}F / {model.wavelengths.length}λ
                </summary>
                <div className="mt-1.5 space-y-1.5 text-[11px] text-[var(--st-muted)] tabular-nums">
                  <div>{t('inspector.solve')}：{surface.radius_solve || 'Fixed'} / {surface.thickness_solve || 'Fixed'}</div>
                  <div>{t('inspector.aiming')}：{model.settings.ray_aiming.split('.').at(-1)}</div>
                  <div>{t('inspector.waves')}：{model.wavelengths.map((w) => `${w.wavelength_um}μm`).join(' · ')}</div>
                </div>
              </details>

              {onAskAgent && (
                <button
                  type="button"
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={askAboutSurface}
                  className="w-full chip-btn is-subtle-active justify-center !h-7 text-[11px]"
                >
                  <MessageSquare size={12} />
                  <span>{t('layout.ask_surface_agent')}</span>
                </button>
              )}
            </>
          )}
          </motion.div>
        ) : (
          <motion.div
            key="inspector-dfm"
            initial={{ opacity: 0, y: 4 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -3 }}
            transition={{ duration: 0.14, ease: TAB_EASE }}
          >
          {!dfm || dfm.status !== 'success' ? (
            <div className="py-6 text-center text-[var(--st-muted)]">{t('inspector.no_dfm')}</div>
          ) : (
            <div className="space-y-2.5">
              <div className="flex items-center gap-1.5">
                <span className="badge-status badge-pass">{t('inspector.pass')} {dfm.summary.pass}</span>
                <span className="badge-status badge-warn">{t('inspector.warn')} {dfm.summary.warn}</span>
                <span className="badge-status badge-fail">{t('inspector.critical')} {dfm.summary.critical}</span>
              </div>

              <div className="space-y-1">
                {dfm.elements.map((el) => (
                  <button
                    key={el.label}
                    type="button"
                    onMouseDown={(e) => e.preventDefault()}
                    onClick={() => onSelect(el.front_surface)}
                    className="w-full text-left px-2.5 py-2 rounded-xl bg-[var(--st-soft)] border border-[var(--st-line)] hover:bg-[var(--st-tint)] flex items-center justify-between gap-2 transition-colors"
                  >
                    <div>
                      <div className="font-semibold">{el.label} <span className="font-normal text-[var(--st-muted)]">· {el.material}</span></div>
                      <div className="text-[10px] font-mono-tech text-[var(--st-muted)] mt-0.5">
                        CT {el.ct ?? '—'} · ET {el.et_ca_plus_1mm ?? '—'} · Z {el.karow_z ?? '—'}
                      </div>
                    </div>
                    <span className={`status-dot ${dotClass(el.status)}`} />
                  </button>
                ))}
              </div>

              {dfm.findings.length > 0 && (
                <div className="space-y-1 pt-1 border-t border-[var(--st-line)]">
                  {dfm.findings.map((f, i) => {
                    const targetSurf = parseSurfaceFromScope(f.scope, dfm.elements);
                    if (targetSurf != null) {
                      return (
                        <button
                          key={i}
                          type="button"
                          onMouseDown={(e) => e.preventDefault()}
                          onClick={() => onSelect(targetSurf)}
                          className="w-full text-left px-2 py-1.5 rounded-lg hover:bg-[var(--st-soft)] flex items-start gap-2 text-[11px] transition-colors cursor-pointer"
                          title={isEn ? `Jump to S${targetSurf}` : `跳转至 S${targetSurf}`}
                        >
                          <span className={`status-dot mt-1.5 ${dotClass(f.level)}`} />
                          <span><strong>{f.scope}</strong> {f.message}</span>
                        </button>
                      );
                    }
                    return (
                      <div key={i} className="px-2 py-1 flex items-start gap-2 text-[11px]">
                        <span className={`status-dot mt-1.5 ${dotClass(f.level)}`} />
                        <span><strong>{f.scope}</strong> {f.message}</span>
                      </div>
                    );
                  })}
                </div>
              )}

              {onAskAgent && (
                <button
                  type="button"
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={askAboutDfm}
                  className="w-full chip-btn is-subtle-active justify-center !h-7 text-[11px]"
                >
                  <MessageSquare size={12} />
                  <span>{t('layout.ask_dfm_agent')}</span>
                </button>
              )}
            </div>
          )}
          </motion.div>
        )}
        </AnimatePresence>
      </div>
    </aside>
  );
}
