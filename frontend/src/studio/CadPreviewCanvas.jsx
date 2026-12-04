import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Focus, Layers, Moon, RotateCcw, Ruler, Sun, ZoomIn, ZoomOut } from 'lucide-react';
import {
  CAMERA_PRESETS_3D,
  DEFAULT_3D_CAMERA,
  createProjector3D,
  orbitCamera3D,
  panCamera3D,
  rotateNormal3D,
  zoomCamera3D,
} from './optical-3d-math.js';
import { useLocale } from './i18n.js';

const MAX_COLLAPSED_LAYERS = 10;

/** Interactive High-DPI Vector DXF Blueprint Viewer (Cursor-Anchored Zoom, Pan, Layer Filters, Hatches, Aligned Text, Measure Tool). */
export function DxfBlueprintViewer({ data, resolvedTheme = 'light' }) {
  const { t } = useLocale();
  const hostRef = useRef(null);
  const canvasRef = useRef(null);
  const overlayRef = useRef(null);
  const dragRef = useRef(null);
  const sizeRef = useRef({ width: 760, height: 500 });

  const [blueprintDark, setBlueprintDark] = useState(resolvedTheme === 'dark');
  const [size, setSize] = useState({ width: 760, height: 500 });
  const [view, setView] = useState({ zoom: 1, panX: 0, panY: 0 });
  const [hiddenLayers, setHiddenLayers] = useState(() => new Set());
  const [layersExpanded, setLayersExpanded] = useState(false);
  const [cursorCoord, setCursorCoord] = useState(null);
  const [measureMode, setMeasureMode] = useState(false);
  const [measurePts, setMeasurePts] = useState([]);

  sizeRef.current = size;

  useEffect(() => {
    setView({ zoom: 1, panX: 0, panY: 0 });
    setHiddenLayers(new Set());
    setLayersExpanded(false);
    setMeasurePts([]);
  }, [data]);

  useEffect(() => {
    const el = hostRef.current;
    if (!el) return undefined;
    const update = () => {
      const r = el.getBoundingClientRect();
      if (r.width > 20 && r.height > 20) setSize({ width: Math.round(r.width), height: Math.round(r.height) });
    };
    update();
    const ro = new ResizeObserver(update);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  // Native non-passive wheel listener with cursor-anchored zoom
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return undefined;
    const onWheel = (e) => {
      if (!e.deltaY || !Number.isFinite(e.deltaY)) return;
      e.preventDefault();
      const rect = canvas.getBoundingClientRect();
      const mx = e.clientX - rect.left;
      const my = e.clientY - rect.top;
      const factor = e.deltaY < 0 ? 1.16 : 0.86;
      const { width, height } = sizeRef.current;
      setView((prev) => {
        const nextZoom = Math.max(0.25, Math.min(24, prev.zoom * factor));
        const ratio = nextZoom / prev.zoom;
        const ox = mx - width * 0.5;
        const oy = my - height * 0.5;
        return {
          zoom: nextZoom,
          panX: ox - (ox - prev.panX) * ratio,
          panY: oy - (oy - prev.panY) * ratio,
        };
      });
    };
    canvas.addEventListener('wheel', onWheel, { passive: false });
    return () => canvas.removeEventListener('wheel', onWheel);
  }, []);

  const transform = useMemo(() => {
    const [minX, minY, maxX, maxY] = data?.bounds || [0, 0, 100, 100];
    const spanX = Math.max(maxX - minX, 1e-6);
    const spanY = Math.max(maxY - minY, 1e-6);
    const pad = 28;
    const baseScale = Math.min((size.width - pad * 2) / spanX, (size.height - pad * 2) / spanY);
    const scale = Math.max(baseScale * view.zoom, 1e-6);
    const cx = (minX + maxX) * 0.5;
    const cy = (minY + maxY) * 0.5;
    return {
      scale,
      toScreen: (x, y) => [
        size.width * 0.5 + view.panX + (x - cx) * scale,
        size.height * 0.5 + view.panY - (y - cy) * scale,
      ],
      toWorld: (sx, sy) => [
        cx + (sx - size.width * 0.5 - view.panX) / scale,
        cy - (sy - size.height * 0.5 - view.panY) / scale,
      ],
    };
  }, [data, size, view]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || !data) return;
    const dpr = Math.min(window.devicePixelRatio || 2, 2.5);
    canvas.width = Math.round(size.width * dpr);
    canvas.height = Math.round(size.height * dpr);
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    ctx.save();
    ctx.scale(dpr, dpr);
    ctx.fillStyle = blueprintDark ? '#0b1422' : '#fcfcfd';
    ctx.fillRect(0, 0, size.width, size.height);

    // Subtle drafting grid
    ctx.strokeStyle = blueprintDark ? 'rgba(148, 197, 255, 0.055)' : 'rgba(15, 23, 42, 0.045)';
    ctx.lineWidth = 1;
    const gridPx = 28;
    ctx.beginPath();
    for (let x = gridPx; x < size.width; x += gridPx) {
      ctx.moveTo(x, 0);
      ctx.lineTo(x, size.height);
    }
    for (let y = gridPx; y < size.height; y += gridPx) {
      ctx.moveTo(0, y);
      ctx.lineTo(size.width, y);
    }
    ctx.stroke();

    const layers = data.layers || [];
    const resolveLayerStroke = (lidx) => {
      const layer = layers[lidx];
      const name = String(layer?.name || '').toUpperCase();
      if (name.includes('AXIS') || name.includes('CENTER')) {
        return { color: blueprintDark ? '#f87171' : '#dc2626', dash: [8, 3, 2, 3], width: 0.78 };
      }
      if (name.includes('HATCH') || name.includes('SECTION')) {
        return { color: blueprintDark ? 'rgba(148, 197, 255, 0.45)' : 'rgba(51, 65, 85, 0.38)', dash: [], width: 0.65 };
      }
      if (name.includes('DIM') || name.includes('TOL')) {
        return { color: blueprintDark ? '#60a5fa' : '#3b5984', dash: [], width: 0.65 };
      }
      if (name.includes('TEXT') || name.includes('NOTE')) {
        return { color: blueprintDark ? '#e2e8f0' : '#0f172a', dash: [], width: 0.85 };
      }
      if (name.includes('FRAME') || name.includes('TITLE')) {
        return { color: blueprintDark ? 'rgba(226, 232, 240, 0.65)' : 'rgba(15, 23, 42, 0.72)', dash: [], width: 0.9 };
      }
      return {
        color: blueprintDark ? '#f8fafc' : '#0f172a',
        dash: [],
        width: name.includes('CONTOUR') ? 1.35 : 0.95,
      };
    };

    const { toScreen, scale } = transform;

    // 1. Hatches (drawn first underneath contours & dimensions)
    for (const h of data.hatches || []) {
      if (hiddenLayers.has(h.layer) || !h.paths?.length) continue;
      const st = resolveLayerStroke(h.layer);
      let sxMin = Infinity, syMin = Infinity, sxMax = -Infinity, syMax = -Infinity;
      ctx.save();
      ctx.beginPath();
      for (const loop of h.paths) {
        if (!loop?.length) continue;
        loop.forEach(([px, py], i) => {
          const [sx, sy] = toScreen(px, py);
          if (sx < sxMin) sxMin = sx;
          if (sy < syMin) syMin = sy;
          if (sx > sxMax) sxMax = sx;
          if (sy > syMax) syMax = sy;
          if (i === 0) ctx.moveTo(sx, sy);
          else ctx.lineTo(sx, sy);
        });
        ctx.closePath();
      }
      if (h.solid) {
        ctx.globalAlpha = 0.22;
        ctx.fillStyle = st.color;
        ctx.fill('evenodd');
      } else if (Number.isFinite(sxMin) && sxMax > sxMin && syMax > syMin) {
        ctx.clip('evenodd');
        ctx.fillStyle = blueprintDark ? 'rgba(148, 197, 255, 0.06)' : 'rgba(37, 82, 144, 0.045)';
        ctx.fillRect(sxMin, syMin, sxMax - sxMin, syMax - syMin);
        const cxS = (sxMin + sxMax) * 0.5;
        const cyS = (syMin + syMax) * 0.5;
        const diag = Math.hypot(sxMax - sxMin, syMax - syMin);
        const stepPx = Math.max(4.5, Math.min(14, (h.scale || 1) * 6.5));
        ctx.translate(cxS, cyS);
        ctx.rotate((-(h.angle ?? 45) * Math.PI) / 180);
        ctx.strokeStyle = st.color;
        ctx.lineWidth = 0.7;
        ctx.beginPath();
        for (let off = -diag; off <= diag; off += stepPx) {
          ctx.moveTo(-diag, off);
          ctx.lineTo(diag, off);
        }
        ctx.stroke();
      }
      ctx.restore();
    }

    // 2. Filled DXF SOLID / TRACE markers (dimension arrowheads)
    for (const sol of data.solids || []) {
      if (hiddenLayers.has(sol.layer) || !sol.pts?.length) continue;
      const st = resolveLayerStroke(sol.layer);
      ctx.save();
      ctx.beginPath();
      sol.pts.forEach(([px, py], i) => {
        const [sx, sy] = toScreen(px, py);
        if (i === 0) ctx.moveTo(sx, sy);
        else ctx.lineTo(sx, sy);
      });
      ctx.closePath();
      ctx.fillStyle = st.color;
      ctx.fill();
      ctx.restore();
    }

    // 3. Lines
    for (const [x1, y1, x2, y2, lidx] of data.lines || []) {
      if (hiddenLayers.has(lidx)) continue;
      const st = resolveLayerStroke(lidx);
      const [sx1, sy1] = toScreen(x1, y1);
      const [sx2, sy2] = toScreen(x2, y2);
      ctx.save();
      ctx.setLineDash(st.dash);
      ctx.strokeStyle = st.color;
      ctx.lineWidth = st.width;
      ctx.beginPath();
      ctx.moveTo(sx1, sy1);
      ctx.lineTo(sx2, sy2);
      ctx.stroke();
      ctx.restore();
    }

    // 4. Polylines
    for (const pl of data.polylines || []) {
      if (hiddenLayers.has(pl.layer) || !pl.pts?.length) continue;
      const st = resolveLayerStroke(pl.layer);
      ctx.save();
      ctx.setLineDash(st.dash);
      ctx.strokeStyle = st.color;
      ctx.lineWidth = st.width;
      ctx.beginPath();
      pl.pts.forEach(([px, py], i) => {
        const [sx, sy] = toScreen(px, py);
        if (i === 0) ctx.moveTo(sx, sy);
        else ctx.lineTo(sx, sy);
      });
      if (pl.closed) ctx.closePath();
      ctx.stroke();
      ctx.restore();
    }

    // 5. Circles
    for (const [cx, cy, r, lidx] of data.circles || []) {
      if (hiddenLayers.has(lidx)) continue;
      const st = resolveLayerStroke(lidx);
      const [sx, sy] = toScreen(cx, cy);
      ctx.save();
      ctx.setLineDash(st.dash);
      ctx.strokeStyle = st.color;
      ctx.lineWidth = st.width;
      ctx.beginPath();
      ctx.arc(sx, sy, Math.max(0.5, r * scale), 0, Math.PI * 2);
      ctx.stroke();
      ctx.restore();
    }

    // 6. Arcs (DXF angles are CCW in Y-up -> flip sign for Y-down canvas)
    for (const [cx, cy, r, sa, ea, lidx] of data.arcs || []) {
      if (hiddenLayers.has(lidx)) continue;
      const st = resolveLayerStroke(lidx);
      const [sx, sy] = toScreen(cx, cy);
      ctx.save();
      ctx.setLineDash(st.dash);
      ctx.strokeStyle = st.color;
      ctx.lineWidth = st.width;
      ctx.beginPath();
      ctx.arc(sx, sy, Math.max(0.5, r * scale), (-sa * Math.PI) / 180, (-ea * Math.PI) / 180, true);
      ctx.stroke();
      ctx.restore();
    }

    // 7. Aligned Text & Multi-line MTEXT annotations (cull tiny illegible zoomed-out labels, honor Aligned/Fit width)
    for (const tx of data.texts || []) {
      if (hiddenLayers.has(tx.layer)) continue;
      const st = resolveLayerStroke(tx.layer);
      const [sx, sy] = toScreen(tx.x, tx.y);
      const rawPxHeight = (tx.height || 2.8) * scale;
      if (!Number.isFinite(rawPxHeight) || rawPxHeight < 2.2) continue;
      const pxHeight = Math.min(120, Math.max(2.2, rawPxHeight));
      const wf = Number.isFinite(tx.width_factor) ? tx.width_factor : 1.0;
      const align = tx.halign || 'left';
      const baseline = tx.valign || 'alphabetic';
      const lines = String(tx.text || '').split('\n');
      const lineStep = pxHeight * 1.24;

      ctx.save();
      ctx.translate(sx, sy);
      if (tx.rotation) ctx.rotate((-tx.rotation * Math.PI) / 180);
      ctx.fillStyle = st.color;
      ctx.font = `500 ${pxHeight.toFixed(1)}px "Segoe UI", "Microsoft YaHei UI", sans-serif`;
      ctx.textAlign = align;
      ctx.textBaseline = baseline;

      let scaleX = wf;
      let scaleY = 1.0;
      if (tx.fit_width > 0 && lines.length === 1) {
        const measured = ctx.measureText(lines[0]).width;
        const targetPx = tx.fit_width * scale;
        if (measured > 1e-3 && targetPx > 1) {
          const fitRatio = targetPx / measured;
          if (tx.fit_mode === 'aligned') {
            const uniform = Math.max(0.25, Math.min(2.5, fitRatio));
            scaleX = uniform;
            scaleY = uniform;
          } else {
            scaleX = Math.max(0.25, Math.min(2.5, fitRatio));
          }
        }
      }
      if (scaleX !== 1.0 || scaleY !== 1.0) ctx.scale(scaleX, scaleY);

      if (lines.length === 1) {
        ctx.fillText(lines[0], 0, 0);
      } else {
        const yOffset = baseline === 'middle'
          ? -((lines.length - 1) * lineStep) * 0.5
          : baseline === 'bottom' || baseline === 'alphabetic'
            ? -((lines.length - 1) * lineStep)
            : 0;
        lines.forEach((ln, idx) => {
          ctx.fillText(ln, 0, yOffset + idx * lineStep);
        });
      }
      ctx.restore();
    }

    ctx.restore();
  }, [data, size, transform, blueprintDark, hiddenLayers]);

  // Lightweight dedicated overlay canvas for 2-point distance measurement so pointer movement
  // NEVER triggers a full redraw of the heavy vector DXF geometry canvas (and ignores pointer
  // moves completely unless actively rubber-banding between Point 1 and Point 2).
  const liveMeasureCursor = measurePts.length === 1 ? cursorCoord : null;
  useEffect(() => {
    const overlay = overlayRef.current;
    if (!overlay) return;
    const dpr = Math.min(window.devicePixelRatio || 2, 2.5);
    const targetW = Math.round(size.width * dpr);
    const targetH = Math.round(size.height * dpr);
    if (overlay.width !== targetW || overlay.height !== targetH) {
      overlay.width = targetW;
      overlay.height = targetH;
    }
    const ctx = overlay.getContext('2d');
    if (!ctx) return;
    ctx.save();
    ctx.scale(dpr, dpr);
    ctx.clearRect(0, 0, size.width, size.height);

    if (measurePts.length > 0) {
      const { toScreen } = transform;
      const p0 = toScreen(measurePts[0][0], measurePts[0][1]);
      const p1World = measurePts.length >= 2 ? measurePts[1] : (liveMeasureCursor ? [liveMeasureCursor.x, liveMeasureCursor.y] : null);
      ctx.fillStyle = '#f59e0b';
      ctx.strokeStyle = '#f59e0b';
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.arc(p0[0], p0[1], 3.5, 0, Math.PI * 2);
      ctx.fill();
      if (p1World) {
        const p1 = toScreen(p1World[0], p1World[1]);
        ctx.setLineDash([5, 3]);
        ctx.beginPath();
        ctx.moveTo(p0[0], p0[1]);
        ctx.lineTo(p1[0], p1[1]);
        ctx.stroke();
        ctx.setLineDash([]);
        ctx.beginPath();
        ctx.arc(p1[0], p1[1], 3.5, 0, Math.PI * 2);
        ctx.fill();

        const dx = p1World[0] - measurePts[0][0];
        const dy = p1World[1] - measurePts[0][1];
        const dist = Math.hypot(dx, dy);
        const mx = (p0[0] + p1[0]) * 0.5;
        const my = (p0[1] + p1[1]) * 0.5 - 12;
        const label = `${dist.toFixed(2)} mm (ΔX ${dx.toFixed(2)}, ΔY ${dy.toFixed(2)})`;
        ctx.font = '600 11px "JetBrains Mono", Consolas, monospace';
        const tw = ctx.measureText(label).width + 12;
        ctx.fillStyle = blueprintDark ? 'rgba(15, 23, 42, 0.92)' : 'rgba(255, 255, 255, 0.94)';
        ctx.strokeStyle = 'rgba(245, 158, 11, 0.65)';
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.roundRect(mx - tw * 0.5, my - 10, tw, 20, 6);
        ctx.fill();
        ctx.stroke();
        ctx.fillStyle = blueprintDark ? '#fde68a' : '#92400e';
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';
        ctx.fillText(label, mx, my);
      }
    }

    ctx.restore();
  }, [size, transform, blueprintDark, measurePts, liveMeasureCursor]);

  const toggleLayer = (idx) => {
    setHiddenLayers((prev) => {
      const next = new Set(prev);
      if (next.has(idx)) next.delete(idx);
      else next.add(idx);
      return next;
    });
  };

  const allLayers = data.layers || [];
  const visibleLayerChips = layersExpanded ? allLayers : allLayers.slice(0, MAX_COLLAPSED_LAYERS);
  const hiddenChipCount = Math.max(0, allLayers.length - MAX_COLLAPSED_LAYERS);

  return (
    <div className="space-y-2.5" data-testid="dxf-blueprint-viewer">
      <div className="flex items-start justify-between flex-wrap gap-2">
        <div className="flex items-center gap-1.5 flex-wrap flex-1 min-w-0">
          <span className="inline-flex items-center gap-1 text-[11px] font-mono-tech text-[var(--st-muted)]">
            <Layers size={12} /> {t('deliverables.layers')} ({allLayers.length})
          </span>
          {allLayers.length > 2 && (
            <>
              <button
                type="button"
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => setHiddenLayers(new Set())}
                className="chip-btn !h-6 !px-1.5 text-[10px] font-mono-tech"
              >
                {t('deliverables.show_all_layers')}
              </button>
              <button
                type="button"
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => setHiddenLayers(new Set(allLayers.map((_, i) => i)))}
                className="chip-btn !h-6 !px-1.5 text-[10px] font-mono-tech"
              >
                {t('deliverables.hide_all_layers')}
              </button>
            </>
          )}
          {visibleLayerChips.map((layer, idx) => {
            const visible = !hiddenLayers.has(idx);
            const rawColor = String(layer.color || '#64748b').toLowerCase();
            const dotColor = (rawColor === '#ffffff' || rawColor === '#fff')
              ? (resolvedTheme === 'dark' ? '#e2e8f0' : '#334155')
              : layer.color;
            return (
              <button
                key={`${layer.name}-${idx}`}
                type="button"
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => toggleLayer(idx)}
                className={`chip-btn !h-6 !px-2 text-[10.5px] font-mono-tech ${visible ? 'is-subtle-active' : 'opacity-45'}`}
              >
                <span className="w-2 h-2 rounded-full" style={{ background: dotColor || '#64748b' }} />
                <span>{layer.name}</span>
                <span className="opacity-60">{layer.count}</span>
              </button>
            );
          })}
          {hiddenChipCount > 0 && (
            <button
              type="button"
              data-testid="dxf-toggle-more-layers"
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => setLayersExpanded((v) => !v)}
              className="chip-btn is-subtle-active !h-6 !px-2 text-[10.5px] font-mono-tech"
            >
              {layersExpanded ? t('deliverables.less_layers') : t('deliverables.more_layers', { count: hiddenChipCount })}
            </button>
          )}
        </div>
        <div className="flex items-center gap-1 flex-shrink-0">
          <button
            type="button"
            data-action="dxf-measure"
            aria-pressed={measureMode}
            onMouseDown={(e) => e.preventDefault()}
            className={`chip-btn !h-6 !px-2 text-[11px] ${measureMode ? 'is-active' : 'is-subtle-active'}`}
            onClick={() => {
              setMeasureMode((v) => !v);
              setMeasurePts([]);
            }}
            title={t('deliverables.measure_hint')}
          >
            <Ruler size={12} />
            <span>{t('deliverables.measure')}</span>
          </button>
          <button
            type="button"
            onMouseDown={(e) => e.preventDefault()}
            className="chip-btn is-subtle-active !h-6 !px-2 text-[11px]"
            onClick={() => setBlueprintDark((v) => !v)}
          >
            {blueprintDark ? <Sun size={12} /> : <Moon size={12} />}
            <span>{blueprintDark ? t('deliverables.blueprint_light') : t('deliverables.blueprint_dark')}</span>
          </button>
          <button type="button" onMouseDown={(e) => e.preventDefault()} className="icon-btn !w-6 !h-6" onClick={() => setView((v) => ({ ...v, zoom: Math.max(0.25, v.zoom * 0.8) }))}><ZoomOut size={13} /></button>
          <button type="button" onMouseDown={(e) => e.preventDefault()} className="chip-btn !h-6 !px-2 text-[10.5px] font-mono-tech" onClick={() => setView({ zoom: 1, panX: 0, panY: 0 })}>
            <Focus size={11} /> {Math.round(view.zoom * 100)}%
          </button>
          <button type="button" onMouseDown={(e) => e.preventDefault()} className="icon-btn !w-6 !h-6" onClick={() => setView((v) => ({ ...v, zoom: Math.min(24, v.zoom * 1.25) }))}><ZoomIn size={13} /></button>
        </div>
      </div>

      <div
        ref={hostRef}
        className="relative h-[500px] w-full rounded-xl border border-[var(--st-line)] overflow-hidden select-none"
        onContextMenu={(e) => e.preventDefault()}
      >
        <canvas
          ref={canvasRef}
          className={`h-full w-full block ${measureMode ? 'cursor-crosshair' : 'cursor-grab active:cursor-grabbing'}`}
          onPointerDown={(e) => {
            if (measureMode && e.button === 0) {
              const rect = e.currentTarget.getBoundingClientRect();
              const pt = transform.toWorld(e.clientX - rect.left, e.clientY - rect.top);
              setMeasurePts((prev) => (prev.length >= 2 ? [pt] : [...prev, pt]));
              return;
            }
            if (e.button !== 0 && e.button !== 2 && e.button !== 1) return;
            dragRef.current = { id: e.pointerId, x: e.clientX, y: e.clientY };
            e.currentTarget.setPointerCapture(e.pointerId);
          }}
          onPointerMove={(e) => {
            const rect = e.currentTarget.getBoundingClientRect();
            const [wx, wy] = transform.toWorld(e.clientX - rect.left, e.clientY - rect.top);
            setCursorCoord({ x: wx, y: wy });
            if (dragRef.current?.id === e.pointerId) {
              const dx = e.clientX - dragRef.current.x;
              const dy = e.clientY - dragRef.current.y;
              dragRef.current.x = e.clientX;
              dragRef.current.y = e.clientY;
              setView((v) => ({ ...v, panX: v.panX + dx, panY: v.panY + dy }));
            }
          }}
          onPointerUp={(e) => {
            if (dragRef.current?.id === e.pointerId) {
              dragRef.current = null;
              if (e.currentTarget.hasPointerCapture(e.pointerId)) e.currentTarget.releasePointerCapture(e.pointerId);
            }
          }}
          onPointerCancel={(e) => {
            if (dragRef.current?.id === e.pointerId) {
              dragRef.current = null;
              if (e.currentTarget.hasPointerCapture(e.pointerId)) e.currentTarget.releasePointerCapture(e.pointerId);
            }
          }}
          onPointerLeave={() => setCursorCoord(null)}
          onDoubleClick={() => {
            if (!measureMode) setView({ zoom: 1, panX: 0, panY: 0 });
          }}
        />
        <canvas
          ref={overlayRef}
          data-testid="dxf-measure-overlay"
          className="pointer-events-none absolute inset-0 h-full w-full block"
        />
        <div className="pointer-events-none absolute bottom-2.5 left-3 right-3 flex items-center justify-between text-[10.5px] font-mono-tech gap-2 flex-wrap">
          <span className={`px-2 py-0.5 rounded-md ${blueprintDark ? 'bg-black/45 text-slate-300' : 'bg-white/85 text-slate-600 border border-slate-200'}`}>
            {data.dxf_version} · {t('deliverables.dxf_entities', { count: data.entity_count })}
            {data.hatches?.length ? ` · ${t('deliverables.dxf_hatches', { count: data.hatches.length })}` : ''}
            {data.truncated ? t('deliverables.dxf_capped') : ''}
          </span>
          <div className="flex items-center gap-1.5 ml-auto">
            {measureMode && (
              <span
                data-testid="dxf-measure-readout"
                className={`px-2 py-0.5 rounded-md tabular-nums border ${
                  blueprintDark
                    ? 'bg-amber-950/80 text-amber-200 border-amber-500/40'
                    : 'bg-amber-50/95 text-amber-900 border-amber-400/60'
                }`}
              >
                {measurePts.length >= 2 || (measurePts.length === 1 && cursorCoord)
                  ? (() => {
                    const p1 = measurePts.length >= 2 ? measurePts[1] : [cursorCoord.x, cursorCoord.y];
                    const dx = p1[0] - measurePts[0][0];
                    const dy = p1[1] - measurePts[0][1];
                    return `D ${Math.hypot(dx, dy).toFixed(2)} mm (ΔX ${dx.toFixed(2)}, ΔY ${dy.toFixed(2)})`;
                  })()
                  : t('deliverables.measure_hint')}
              </span>
            )}
            {cursorCoord && (
              <span className={`px-2 py-0.5 rounded-md tabular-nums ${blueprintDark ? 'bg-black/45 text-slate-300' : 'bg-white/85 text-slate-600 border border-slate-200'}`}>
                X {cursorCoord.x.toFixed(2)} · Y {cursorCoord.y.toFixed(2)} mm
              </span>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

/** Parse `#rrggbb` hex string into `[r, g, b]` tuple, defaulting cleanly. */
function hexToRgbTuple(hex, fallback = [56, 66, 81]) {
  if (typeof hex !== 'string') return fallback;
  const m = hex.trim().match(/^#?([0-9a-f]{6})$/i);
  if (!m) return fallback;
  const v = parseInt(m[1], 16);
  return [(v >> 16) & 255, (v >> 8) & 255, v & 255];
}

/**
 * Software Z-Buffer Shaded B-Rep Solid Model Renderer (Shaded-With-Edges + Cutaway).
 * Shared by Interactive 3D CAD Deliverables Viewer for deterministic cross-GPU rendering.
 */
export function renderSolidStepScene(ctx, {
  data,
  width,
  height,
  project,
  camera,
  isDark = false,
  mode = 'cutaway',
  hiddenSolids = new Set(),
  cutawaySpan = [-0.46, 1.66],
}) {
  const sm = data?.solid_mesh;
  if (!sm || !sm.triangle_count || !Array.isArray(sm.verts) || !Array.isArray(sm.tris)) return false;

  const rw = Math.max(1, Math.round(width));
  const rh = Math.max(1, Math.round(height));
  const verts = sm.verts;
  const norms = sm.norms || [];
  const tris = sm.tris;
  const triSolids = sm.tri_solids || [];
  const nVerts = Math.floor(verts.length / 3);
  const nTris = triSolids.length;

  const solidMeta = Array.isArray(data?.solid_colors) ? data.solid_colors : [];
  const solidRgb = {};
  const isBarrel = new Set();
  const isLens = new Set();
  const isBrass = new Set();
  for (const sc of solidMeta) {
    const up = String(sc?.name || '').toUpperCase();
    const barrel = up.includes('BARREL') || up.includes('HOUSING') || up.includes('SHELL');
    const lens = /^L\d+/i.test(sc?.name || '') || up.includes('LENS') || up.includes('FK') || up.includes('ZF') || up.includes('LAK');
    const brass = up.includes('RR') || up.includes('BRASS') || up.includes('RING');
    if (barrel) isBarrel.add(sc.index);
    else if (lens) isLens.add(sc.index);
    else if (brass) isBrass.add(sc.index);
    solidRgb[sc.index] = hexToRgbTuple(sc?.color, [120, 140, 165]);
  }

  const vx = new Float32Array(nVerts);
  const vy = new Float32Array(nVerts);
  const vz = new Float32Array(nVerts);
  const nx = new Float32Array(nVerts);
  const ny = new Float32Array(nVerts);
  const nz = new Float32Array(nVerts);

  for (let i = 0; i < nVerts; i += 1) {
    const k3 = i * 3;
    const q = project([verts[k3], verts[k3 + 1], verts[k3 + 2]]);
    vx[i] = q.x;
    vy[i] = q.y;
    vz[i] = q.depth;
    const rn = rotateNormal3D([norms[k3] || 0, norms[k3 + 1] || 0, norms[k3 + 2] || 1], camera);
    nx[i] = rn[0];
    ny[i] = rn[1];
    nz[i] = rn[2];
  }

  const offCanvas = document.createElement('canvas');
  offCanvas.width = rw;
  offCanvas.height = rh;
  const octx = offCanvas.getContext('2d');
  if (!octx) return false;
  const imgData = octx.createImageData(rw, rh);
  const pix = imgData.data;
  const zBuf = new Float32Array(rw * rh);
  zBuf.fill(-1e9);

  // Studio 3-point CAD light vectors in camera view space
  const l1 = [0.44, 0.68, 0.58];
  const l2 = [-0.62, 0.30, 0.72];
  const h1m = Math.hypot(l1[0], l1[1], l1[2] + 1.0) || 1;
  const h1 = [l1[0] / h1m, l1[1] / h1m, (l1[2] + 1.0) / h1m];

  const [cutLo, cutHi] = cutawaySpan;
  const inCutWedge = (y, z) => {
    const a = Math.atan2(y, z);
    return a >= cutLo && a <= cutHi;
  };

  const rasterPass = (passLensOnly) => {
    for (let t = 0; t < nTris; t += 1) {
      const sIdx = triSolids[t];
      if (hiddenSolids.has(sIdx)) continue;
      const lens = isLens.has(sIdx);
      if (passLensOnly !== lens) continue;

      const t3 = t * 3;
      const i0 = tris[t3], i1 = tris[t3 + 1], i2 = tris[t3 + 2];
      const barrel = isBarrel.has(sIdx);
      let checkPixelCut = false;
      if (barrel && mode === 'cutaway') {
        const y0w = verts[i0 * 3 + 1], z0w = verts[i0 * 3 + 2];
        const y1w = verts[i1 * 3 + 1], z1w = verts[i1 * 3 + 2];
        const y2w = verts[i2 * 3 + 1], z2w = verts[i2 * 3 + 2];
        const c0 = inCutWedge(y0w, z0w);
        const c1 = inCutWedge(y1w, z1w);
        const c2 = inCutWedge(y2w, z2w);
        if (c0 && c1 && c2) continue;
        if (c0 || c1 || c2) checkPixelCut = true;
      }

      const x0 = vx[i0], y0 = vy[i0], z0 = vz[i0];
      const x1 = vx[i1], y1 = vy[i1], z1 = vz[i1];
      const x2 = vx[i2], y2 = vy[i2], z2 = vz[i2];
      const area = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0);
      if (Math.abs(area) < 0.05) continue;

      const minX = Math.max(0, Math.floor(Math.min(x0, x1, x2)));
      const maxX = Math.min(rw - 1, Math.ceil(Math.max(x0, x1, x2)));
      const minY = Math.max(0, Math.floor(Math.min(y0, y1, y2)));
      const maxY = Math.min(rh - 1, Math.ceil(Math.max(y0, y1, y2)));
      if (minX > maxX || minY > maxY) continue;

      const invA = 1.0 / area;
      const baseC = solidRgb[sIdx] || [120, 140, 165];
      // Machined dark anodized look for barrel so colored internal optics & brass ring pop
      const br = barrel ? 68 : (isBrass.has(sIdx) ? 224 : baseC[0]);
      const bg = barrel ? 78 : (isBrass.has(sIdx) ? 168 : baseC[1]);
      const bb = barrel ? 92 : (isBrass.has(sIdx) ? 46 : baseC[2]);
      const specWeight = isBrass.has(sIdx) ? 115 : (lens ? 135 : 58);
      const specPow = lens ? 42 : (isBrass.has(sIdx) ? 28 : 18);

      for (let py = minY; py <= maxY; py += 1) {
        const cyP = py + 0.5;
        for (let px = minX; px <= maxX; px += 1) {
          const cxP = px + 0.5;
          const w0 = ((x1 - cxP) * (y2 - cyP) - (x2 - cxP) * (y1 - cyP)) * invA;
          const w1 = ((x2 - cxP) * (y0 - cyP) - (x0 - cxP) * (y2 - cyP)) * invA;
          const w2 = 1.0 - w0 - w1;
          if (w0 < -0.002 || w1 < -0.002 || w2 < -0.002) continue;

          if (checkPixelCut) {
            const wy = w0 * verts[i0 * 3 + 1] + w1 * verts[i1 * 3 + 1] + w2 * verts[i2 * 3 + 1];
            const wz = w0 * verts[i0 * 3 + 2] + w1 * verts[i1 * 3 + 2] + w2 * verts[i2 * 3 + 2];
            if (inCutWedge(wy, wz)) continue;
          }

          const z = w0 * z0 + w1 * z1 + w2 * z2;
          const pIdx = py * rw + px;
          if (z <= zBuf[pIdx]) continue;

          let inx = w0 * nx[i0] + w1 * nx[i1] + w2 * nx[i2];
          let iny = w0 * ny[i0] + w1 * ny[i1] + w2 * ny[i2];
          let inz = w0 * nz[i0] + w1 * nz[i1] + w2 * nz[i2];
          const nm = Math.hypot(inx, iny, inz) || 1;
          inx /= nm; iny /= nm; inz /= nm;
          if (inz < 0) {
            inx = -inx; iny = -iny; inz = -inz;
          }

          const diff1 = Math.max(0, inx * l1[0] + iny * l1[1] + inz * l1[2]);
          const diff2 = Math.max(0, inx * l2[0] + iny * l2[1] + inz * l2[2]);
          const ndh = Math.max(0, inx * h1[0] + iny * h1[1] + inz * h1[2]);
          const spec = Math.pow(ndh, specPow) * specWeight;
          const fresnel = lens ? Math.pow(1.0 - Math.min(1, Math.abs(inz)), 2.2) * 58 : 0;
          const shade = 0.36 + 0.58 * diff1 + 0.20 * diff2;

          let cr = Math.min(255, Math.round(br * shade + spec + fresnel));
          let cg = Math.min(255, Math.round(bg * shade + spec + fresnel));
          let cb = Math.min(255, Math.round(bb * shade + spec + fresnel));

          const off4 = pIdx * 4;
          if (lens && pix[off4 + 3] > 200) {
            // Subtle optical glass transmission tint over already shaded interior wall behind lens
            const a = 0.88;
            cr = Math.round(cr * a + pix[off4] * (1 - a));
            cg = Math.round(cg * a + pix[off4 + 1] * (1 - a));
            cb = Math.round(cb * a + pix[off4 + 2] * (1 - a));
          }
          zBuf[pIdx] = z;
          pix[off4] = cr;
          pix[off4 + 1] = cg;
          pix[off4 + 2] = cb;
          pix[off4 + 3] = 255;
        }
      }
    }
  };

  // Pass 1: Opaque metal barrel / brass retaining ring / stepped spacers
  rasterPass(false);
  // Pass 2: Optical glass elements L1..L5 with glossy Fresnel highlight
  rasterPass(true);

  // Pass 3: Depth-tested crisp CAD B-Rep boundary edges ("Shaded With Edges")
  const wfs = Array.isArray(data?.wireframe_polylines) ? data.wireframe_polylines : [];
  const edgeCol = isDark ? [226, 232, 240] : [20, 28, 38];
  const zBias = 0.85;
  for (const pl of wfs) {
    if (!Array.isArray(pl?.pts) || pl.pts.length < 2) continue;
    if (pl.solid != null && hiddenSolids.has(pl.solid)) continue;
    const barrel = pl.solid != null && isBarrel.has(pl.solid);
    const nPts = pl.pts.length;
    const lim = pl.closed ? nPts : nPts - 1;
    for (let s = 0; s < lim; s += 1) {
      const a3 = pl.pts[s];
      const b3 = pl.pts[(s + 1) % nPts];
      const qa = project(a3);
      const qb = project(b3);
      const steps = Math.max(1, Math.ceil(Math.hypot(qb.x - qa.x, qb.y - qa.y)));
      for (let k = 0; k <= steps; k += 1) {
        const f = k / steps;
        if (barrel && mode === 'cutaway') {
          const wy = a3[1] + (b3[1] - a3[1]) * f;
          const wz = a3[2] + (b3[2] - a3[2]) * f;
          if (inCutWedge(wy, wz)) continue;
        }
        const px = Math.round(qa.x + (qb.x - qa.x) * f);
        const py = Math.round(qa.y + (qb.y - qa.y) * f);
        if (px < 0 || px >= rw || py < 0 || py >= rh) continue;
        const pz = qa.depth + (qb.depth - qa.depth) * f;
        const pIdx = py * rw + px;
        if (pz + zBias >= zBuf[pIdx]) {
          const off4 = pIdx * 4;
          const ea = barrel ? 0.52 : 0.64;
          if (pix[off4 + 3] > 0) {
            pix[off4] = Math.round(edgeCol[0] * ea + pix[off4] * (1 - ea));
            pix[off4 + 1] = Math.round(edgeCol[1] * ea + pix[off4 + 1] * (1 - ea));
            pix[off4 + 2] = Math.round(edgeCol[2] * ea + pix[off4 + 2] * (1 - ea));
          } else {
            pix[off4] = edgeCol[0];
            pix[off4 + 1] = edgeCol[1];
            pix[off4 + 2] = edgeCol[2];
            pix[off4 + 3] = 175;
          }
        }
      }
    }
  }

  octx.putImageData(imgData, 0, 0);
  ctx.drawImage(offCanvas, 0, 0, rw, rh);
  return true;
}

/** Interactive 3D CAD Mesh & Solid B-Rep Viewer for STL triangles & STEP models. */
export function Mesh3DViewer({ data, resolvedTheme = 'light' }) {
  const { t } = useLocale();
  const isDark = resolvedTheme === 'dark';
  const hostRef = useRef(null);
  const canvasRef = useRef(null);
  const dragRef = useRef(null);

  const hasStepSolidMesh = Boolean(
    data?.kind === 'step_info' && data?.solid_mesh?.triangle_count > 0 && Array.isArray(data?.solid_mesh?.tris),
  );
  const hasStepWireframe = data?.kind === 'step_info' && Array.isArray(data?.wireframe_polylines) && data.wireframe_polylines.length > 0;
  const hasBarrelInSolid = useMemo(() => (
    Array.isArray(data?.solid_colors)
      && data.solid_colors.some((sc) => /BARREL|HOUSING|SHELL/i.test(String(sc?.name || '')))
      && data.solid_colors.length > 1
  ), [data]);

  const defaultCameraForKind = (isStepGeom) => (
    isStepGeom
      ? { ...DEFAULT_3D_CAMERA, yaw: 0.68, pitch: 0.34, zoom: 1.32 }
      : { ...DEFAULT_3D_CAMERA, yaw: -0.65, pitch: 0.4 }
  );

  const [size, setSize] = useState({ width: 720, height: 420 });
  const [camera, setCamera] = useState(() => defaultCameraForKind(hasStepSolidMesh || hasStepWireframe));
  const [wireframe, setWireframe] = useState(false);
  const [stepMode, setStepMode] = useState(() => (hasBarrelInSolid ? 'cutaway' : 'solid')); // 'cutaway' | 'solid' | 'wireframe'
  const [colorLines, setColorLines] = useState(true);
  const [hiddenSolids, setHiddenSolids] = useState(() => new Set());

  useEffect(() => {
    setCamera(defaultCameraForKind(hasStepSolidMesh || hasStepWireframe));
    setHiddenSolids(new Set());
    if (hasStepSolidMesh) {
      setStepMode(hasBarrelInSolid ? 'cutaway' : 'solid');
    } else if (hasStepWireframe) {
      setStepMode('wireframe');
    }
  }, [data, hasStepSolidMesh, hasStepWireframe, hasBarrelInSolid]);

  // Native non-passive wheel zoom listener
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return undefined;
    const onWheel = (e) => {
      if (!e.deltaY || !Number.isFinite(e.deltaY)) return;
      e.preventDefault();
      setCamera((c) => zoomCamera3D(c, e.deltaY < 0 ? 1.12 : 0.89));
    };
    canvas.addEventListener('wheel', onWheel, { passive: false });
    return () => canvas.removeEventListener('wheel', onWheel);
  }, []);

  useEffect(() => {
    const el = hostRef.current;
    if (!el) return undefined;
    const update = () => {
      const r = el.getBoundingClientRect();
      if (r.width > 20 && r.height > 20) setSize({ width: Math.round(r.width), height: Math.round(r.height) });
    };
    update();
    const ro = new ResizeObserver(update);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const boundsMeta = useMemo(() => {
    const min = data?.bounds?.min || [0, 0, 0];
    const max = data?.bounds?.max || [1, 1, 1];
    const center = [(min[0] + max[0]) * 0.5, (min[1] + max[1]) * 0.5, (min[2] + max[2]) * 0.5];
    const radius = Math.max(Math.hypot(max[0] - min[0], max[1] - min[1], max[2] - min[2]) * 0.55, 1e-3);
    return { min, max, center, radius };
  }, [data]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || !data) return;
    const dpr = Math.min(window.devicePixelRatio || 2, 2.5);
    canvas.width = Math.round(size.width * dpr);
    canvas.height = Math.round(size.height * dpr);
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    ctx.save();
    ctx.scale(dpr, dpr);
    ctx.clearRect(0, 0, size.width, size.height);

    const project = createProjector3D({
      center: boundsMeta.center,
      radius: boundsMeta.radius,
      width: size.width,
      height: size.height,
      camera,
    });

    // Wireframe bounding box
    const [x0, y0, z0] = boundsMeta.min;
    const [x1, y1, z1] = boundsMeta.max;
    const boxCorners = [
      [x0, y0, z0], [x1, y0, z0], [x1, y1, z0], [x0, y1, z0],
      [x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1],
    ].map(project);
    const boxEdges = [
      [0, 1], [1, 2], [2, 3], [3, 0],
      [4, 5], [5, 6], [6, 7], [7, 4],
      [0, 4], [1, 5], [2, 6], [3, 7],
    ];
    ctx.save();
    ctx.setLineDash([3, 4]);
    ctx.strokeStyle = isDark ? 'rgba(241, 244, 248, 0.14)' : 'rgba(15, 23, 42, 0.14)';
    ctx.lineWidth = 1;
    ctx.beginPath();
    for (const [a, b] of boxEdges) {
      ctx.moveTo(boxCorners[a].x, boxCorners[a].y);
      ctx.lineTo(boxCorners[b].x, boxCorners[b].y);
    }
    ctx.stroke();
    ctx.restore();

    if (data.kind === 'stl_mesh' && Array.isArray(data.triangles)) {
      const tris = data.triangles;
      const norms = data.normals || [];
      const items = [];
      for (let i = 0; i < tris.length; i++) {
        const tr = tris[i];
        const p0 = project([tr[0], tr[1], tr[2]]);
        const p1 = project([tr[3], tr[4], tr[5]]);
        const p2 = project([tr[6], tr[7], tr[8]]);
        const depth = (p0.depth + p1.depth + p2.depth) / 3;
        items.push({ p0, p1, p2, depth, n: norms[i] || [0, 0, 1] });
      }
      items.sort((a, b) => a.depth - b.depth);

      const baseRgb = isDark ? [112, 166, 230] : [96, 140, 188];
      for (const it of items) {
        const rn = rotateNormal3D(it.n, camera);
        const diff = Math.max(0.18, Math.abs(rn[0] * 0.42 + rn[1] * 0.65 + rn[2] * 0.63));
        ctx.beginPath();
        ctx.moveTo(it.p0.x, it.p0.y);
        ctx.lineTo(it.p1.x, it.p1.y);
        ctx.lineTo(it.p2.x, it.p2.y);
        ctx.closePath();
        if (!wireframe) {
          const r = Math.min(255, Math.round(baseRgb[0] * (0.52 + 0.52 * diff)));
          const g = Math.min(255, Math.round(baseRgb[1] * (0.52 + 0.52 * diff)));
          const b = Math.min(255, Math.round(baseRgb[2] * (0.52 + 0.52 * diff)));
          ctx.fillStyle = `rgba(${r}, ${g}, ${b}, 0.88)`;
          ctx.fill();
          ctx.strokeStyle = isDark ? 'rgba(203, 213, 225, 0.14)' : 'rgba(15, 23, 42, 0.12)';
          ctx.lineWidth = 0.5;
          ctx.stroke();
        } else {
          ctx.strokeStyle = isDark ? 'rgba(125, 182, 245, 0.55)' : 'rgba(37, 82, 144, 0.55)';
          ctx.lineWidth = 0.75;
          ctx.stroke();
        }
      }
    } else if (data.kind === 'step_info' && hasStepSolidMesh && stepMode !== 'wireframe') {
      renderSolidStepScene(ctx, {
        data,
        width: size.width,
        height: size.height,
        project,
        camera,
        isDark,
        mode: stepMode,
        hiddenSolids,
      });
    } else if (data.kind === 'step_info' && Array.isArray(data.wireframe_polylines) && data.wireframe_polylines.length > 0) {
      const solidMeta = Array.isArray(data.solid_colors) ? data.solid_colors : [];
      const isBarrelSolid = new Set();
      let hasNonBarrelVisible = false;
      for (const sc of solidMeta) {
        const up = String(sc?.name || '').toUpperCase();
        const barrel = up.includes('BARREL') || up.includes('HOUSING') || up.includes('SHELL');
        if (barrel) isBarrelSolid.add(sc.index);
        else if (!hiddenSolids.has(sc.index)) hasNonBarrelVisible = true;
      }

      const items = [];
      let minD = Infinity;
      let maxD = -Infinity;
      for (const pl of data.wireframe_polylines) {
        if (!Array.isArray(pl?.pts) || pl.pts.length < 2) continue;
        if (pl.solid != null && hiddenSolids.has(pl.solid)) continue;
        const projPts = pl.pts.map((pt) => project(pt));
        let dSum = 0;
        for (const q of projPts) dSum += q.depth;
        const depth = dSum / projPts.length;
        if (depth < minD) minD = depth;
        if (depth > maxD) maxD = depth;
        items.push({ projPts, depth, pl });
      }
      const spanD = Math.max(maxD - minD, 1e-6);
      items.sort((a, b) => a.depth - b.depth);

      for (const { projPts, depth, pl } of items) {
        const t = (depth - minD) / spanD;
        const barrel = pl.solid != null && isBarrelSolid.has(pl.solid);
        const softenBarrel = barrel && hasNonBarrelVisible;
        const alpha = softenBarrel ? 0.24 + 0.34 * t : 0.46 + 0.50 * t;

        if (colorLines) {
          let [r, g, b] = hexToRgbTuple(pl.color, [56, 66, 81]);
          if (isDark && r + g + b < 240) {
            r = Math.min(255, r + 95);
            g = Math.min(255, g + 100);
            b = Math.min(255, b + 110);
          }
          ctx.strokeStyle = `rgba(${r}, ${g}, ${b}, ${alpha.toFixed(2)})`;
        } else {
          ctx.strokeStyle = isDark
            ? `rgba(226, 232, 240, ${alpha.toFixed(2)})`
            : `rgba(15, 23, 42, ${alpha.toFixed(2)})`;
        }
        ctx.lineWidth = softenBarrel ? 0.95 : (pl.kind === 'circle' ? 1.45 : 1.3);
        ctx.beginPath();
        ctx.moveTo(projPts[0].x, projPts[0].y);
        for (let k = 1; k < projPts.length; k += 1) {
          ctx.lineTo(projPts[k].x, projPts[k].y);
        }
        if (pl.closed) ctx.closePath();
        ctx.stroke();
      }
    } else if (data.kind === 'step_info' && Array.isArray(data.points)) {
      const projPts = data.points.map((pt) => project(pt));
      let minD = Infinity, maxD = -Infinity;
      for (const q of projPts) {
        if (q.depth < minD) minD = q.depth;
        if (q.depth > maxD) maxD = q.depth;
      }
      const spanD = Math.max(maxD - minD, 1e-6);
      for (const q of projPts) {
        const norm = (q.depth - minD) / spanD;
        const alpha = (0.34 + 0.58 * norm).toFixed(2);
        const sz = 1.9 + norm * 1.1;
        ctx.fillStyle = isDark ? `rgba(109, 161, 245, ${alpha})` : `rgba(37, 82, 144, ${alpha})`;
        ctx.fillRect(q.x - sz * 0.5, q.y - sz * 0.5, sz, sz);
      }
    }

    ctx.restore();
  }, [data, size, camera, boundsMeta, isDark, wireframe, stepMode, colorLines, hiddenSolids, hasStepSolidMesh]);

  const dims = data?.bounds?.size || [0, 0, 0];
  const unitLabel = data?.unit_hint || 'mm';
  const solidColors = Array.isArray(data?.solid_colors) ? data.solid_colors : [];
  const barrelIndices = useMemo(() => (
    solidColors
      .filter((sc) => {
        const up = String(sc?.name || '').toUpperCase();
        return up.includes('BARREL') || up.includes('HOUSING') || up.includes('SHELL');
      })
      .map((sc) => sc.index)
  ), [solidColors]);
  const allBarrelsHidden = barrelIndices.length > 0 && barrelIndices.every((idx) => hiddenSolids.has(idx));

  return (
    <div className="space-y-2.5" data-testid="mesh-3d-viewer">
      <div className="flex items-center justify-between flex-wrap gap-2">
        <span className="text-[11px] font-mono-tech text-[var(--st-muted)]">
          ΔX {dims[0]} × ΔY {dims[1]} × ΔZ {dims[2]} {unitLabel}
          {data.kind === 'stl_mesh'
            ? ` · ${t('deliverables.stl_tris', { count: data.triangle_count })} · ~${data.volume_estimate} mm³`
            : hasStepSolidMesh
              ? ` · ${t('deliverables.step_faces', { count: data.solid_mesh.triangle_count })} · ${t('deliverables.step_edges', { count: data.edge_count ?? (data.wireframe_polylines?.length || 0) })}`
              : hasStepWireframe
                ? ` · ${t('deliverables.step_edges', { count: data.edge_count ?? data.wireframe_polylines.length })}`
                : ` · ${t('deliverables.step_pts', { count: data.point_count })}`}
        </span>
        <div className="flex items-center gap-1 flex-wrap">
          {[
            ['iso', t('layout.preset_iso')],
            ['side_yz', 'YZ'],
            ['top_xz', 'XZ'],
            ['front_z', 'XY'],
          ].map(([pid, lbl]) => (
            <button
              key={pid}
              type="button"
              onMouseDown={(e) => e.preventDefault()}
              className="chip-btn is-subtle-active !h-6 !px-2 text-[10.5px] font-mono-tech"
              onClick={() => setCamera({ ...(CAMERA_PRESETS_3D[pid] || DEFAULT_3D_CAMERA) })}
            >
              {lbl}
            </button>
          ))}
          {data.kind === 'stl_mesh' && (
            <button
              type="button"
              onMouseDown={(e) => e.preventDefault()}
              className="chip-btn is-subtle-active !h-6 !px-2 text-[11px]"
              onClick={() => setWireframe((v) => !v)}
            >
              {wireframe ? t('deliverables.shaded') : t('deliverables.wireframe')}
            </button>
          )}
          {hasStepSolidMesh && (
            <div className="inline-flex items-center rounded-lg border border-[var(--st-line)] bg-[var(--st-soft)] p-0.5 gap-0.5" role="group">
              {[
                ...(hasBarrelInSolid ? [['cutaway', t('deliverables.mode_cutaway')]] : []),
                ['solid', t('deliverables.mode_solid')],
                ['wireframe', t('deliverables.mode_wireframe')],
              ].map(([mk, mlbl]) => (
                <button
                  key={mk}
                  type="button"
                  data-step-mode={mk}
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => setStepMode(mk)}
                  className={`h-5 px-2 rounded-md text-[10.5px] font-medium transition ${
                    stepMode === mk
                      ? 'bg-[var(--st-ink)] text-[var(--st-bg)] shadow-xs'
                      : 'text-[var(--st-muted)] hover:text-[var(--st-ink)]'
                  }`}
                >
                  {mlbl}
                </button>
              ))}
            </div>
          )}
          {(hasStepSolidMesh || hasStepWireframe) && (
            <>
              {stepMode === 'wireframe' && (
                <button
                  type="button"
                  onMouseDown={(e) => e.preventDefault()}
                  className="chip-btn is-subtle-active !h-6 !px-2 text-[11px]"
                  onClick={() => setColorLines((v) => !v)}
                >
                  {colorLines ? t('deliverables.cad_mono') : t('deliverables.cad_colored')}
                </button>
              )}
              {barrelIndices.length > 0 && (
                <button
                  type="button"
                  data-testid="toggle-barrel-btn"
                  onMouseDown={(e) => e.preventDefault()}
                  className={`chip-btn !h-6 !px-2 text-[11px] ${allBarrelsHidden ? 'opacity-65' : 'is-subtle-active'}`}
                  onClick={() => setHiddenSolids((prev) => {
                    const next = new Set(prev);
                    if (allBarrelsHidden) {
                      for (const idx of barrelIndices) next.delete(idx);
                    } else {
                      for (const idx of barrelIndices) next.add(idx);
                    }
                    return next;
                  })}
                >
                  {t('deliverables.toggle_barrel')}
                </button>
              )}
            </>
          )}
          <button
            type="button"
            onMouseDown={(e) => e.preventDefault()}
            className="chip-btn is-subtle-active !h-6 !px-2 text-[11px]"
            onClick={() => setCamera(defaultCameraForKind(hasStepSolidMesh || hasStepWireframe))}
          >
            <RotateCcw size={11} /> {t('deliverables.fit_view')}
          </button>
        </div>
      </div>

      {(hasStepSolidMesh || hasStepWireframe) && solidColors.length > 1 && (
        <div className="flex items-center gap-1 flex-wrap text-[10px]">
          <span className="text-[var(--st-muted)] mr-1">{t('deliverables.solids')}:</span>
          {solidColors.map((sc) => {
            const hidden = hiddenSolids.has(sc.index);
            return (
              <button
                key={sc.index}
                type="button"
                data-solid-index={sc.index}
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => setHiddenSolids((prev) => {
                  const next = new Set(prev);
                  if (next.has(sc.index)) next.delete(sc.index);
                  else next.add(sc.index);
                  return next;
                })}
                className={`inline-flex items-center gap-1 px-1.5 py-0.5 rounded border font-mono-tech transition ${
                  hidden
                    ? 'border-dashed border-[var(--st-line)] opacity-45 line-through text-[var(--st-muted)]'
                    : 'border-[var(--st-line)] bg-[var(--st-surface)] text-[var(--st-ink)]'
                }`}
              >
                <span className="w-2 h-2 rounded-full inline-block" style={{ background: sc.color || '#384251' }} />
                {sc.name}
              </button>
            );
          })}
        </div>
      )}

      <div
        ref={hostRef}
        className="relative h-[400px] w-full rounded-xl border border-[var(--st-line)] canvas-dot-grid overflow-hidden select-none"
        onContextMenu={(e) => e.preventDefault()}
      >
        <canvas
          ref={canvasRef}
          className="h-full w-full block cursor-grab active:cursor-grabbing"
          onPointerDown={(e) => {
            dragRef.current = { id: e.pointerId, x: e.clientX, y: e.clientY, pan: e.button === 2 || e.shiftKey };
            e.currentTarget.setPointerCapture(e.pointerId);
          }}
          onPointerMove={(e) => {
            const d = dragRef.current;
            if (!d || d.id !== e.pointerId) return;
            const dx = e.clientX - d.x;
            const dy = e.clientY - d.y;
            d.x = e.clientX;
            d.y = e.clientY;
            setCamera((c) => (d.pan ? panCamera3D(c, dx, dy) : orbitCamera3D(c, dx, dy)));
          }}
          onPointerUp={(e) => {
            if (dragRef.current?.id === e.pointerId) {
              dragRef.current = null;
              if (e.currentTarget.hasPointerCapture(e.pointerId)) e.currentTarget.releasePointerCapture(e.pointerId);
            }
          }}
          onPointerCancel={(e) => {
            if (dragRef.current?.id === e.pointerId) {
              dragRef.current = null;
              if (e.currentTarget.hasPointerCapture(e.pointerId)) e.currentTarget.releasePointerCapture(e.pointerId);
            }
          }}
          onDoubleClick={() => setCamera(defaultCameraForKind(hasStepWireframe))}
        />
      </div>
    </div>
  );
}
