import React, { useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Eye, Layers, RotateCcw } from 'lucide-react';
import {
  CAMERA_PRESETS_3D,
  DEFAULT_3D_CAMERA,
  build3DRayBundles,
  buildOptical3DGeometry,
  compute3DEnvelopeRings,
  createProjector3D,
  orbitCamera3D,
  panCamera3D,
  rotateNormal3D,
  zoomCamera3D,
} from './optical-3d-math.js';
import { fieldColor } from './echarts-options.js';
import { lookupOpticalGlass } from './optical-metrics.js';
import { useLocale } from './i18n.js';

const GLASS_PALETTE = {
  light: {
    crown: { base: [120, 162, 206], cap: [148, 186, 224], edge: 'rgba(37, 82, 144, 0.56)' },
    flint: { base: [198, 154, 110], cap: [216, 176, 134], edge: 'rgba(148, 86, 36, 0.56)' },
    ed: { base: [92, 174, 158], cap: [124, 198, 184], edge: 'rgba(22, 114, 98, 0.56)' },
    mirror: { base: [164, 178, 196], cap: [196, 210, 226], edge: 'rgba(51, 65, 85, 0.78)' },
    stop: { base: [196, 128, 36], cap: [214, 146, 52], edge: 'rgba(180, 83, 9, 0.85)' },
  },
  dark: {
    crown: { base: [94, 152, 224], cap: [118, 174, 240], edge: 'rgba(138, 188, 252, 0.58)' },
    flint: { base: [212, 154, 96], cap: [232, 178, 124], edge: 'rgba(240, 186, 128, 0.58)' },
    ed: { base: [78, 192, 170], cap: [108, 214, 194], edge: 'rgba(116, 226, 206, 0.58)' },
    mirror: { base: [176, 196, 218], cap: [204, 220, 236], edge: 'rgba(226, 232, 240, 0.78)' },
    stop: { base: [245, 168, 42], cap: [251, 191, 36], edge: 'rgba(251, 191, 36, 0.86)' },
  },
};

function pointInPolygon(px, py, pts) {
  let inside = false;
  for (let i = 0, j = pts.length - 1; i < pts.length; j = i++) {
    const xi = pts[i].x, yi = pts[i].y;
    const xj = pts[j].x, yj = pts[j].y;
    const intersect = ((yi > py) !== (yj > py)) && (px < ((xj - xi) * (py - yi)) / ((yj - yi) || 1e-9) + xi);
    if (intersect) inside = !inside;
  }
  return inside;
}

const fmtShort = (val) => {
  if (val === 'Infinity') return '∞';
  if (val === '-Infinity') return '−∞';
  const n = Number(val);
  if (!Number.isFinite(n)) return '—';
  return n.toFixed(2);
};

export default function OpticalScene3D({
  layout,
  model = null,
  trace,
  showRays = true,
  selected,
  onSelect,
  resolvedTheme = 'light',
  rightInset = 0,
  presetRequest = null,
  controlsContainer = null,
}) {
  const { t } = useLocale();
  const isDark = resolvedTheme === 'dark';
  const hostRef = useRef(null);
  const canvasRef = useRef(null);
  const hitPolysRef = useRef([]);

  const [size, setSize] = useState({ width: 800, height: 520 });
  const [renderMode, setRenderMode] = useState('cutaway'); // 'cutaway' | 'solid' | 'wireframe'
  const [showBarrel, setShowBarrel] = useState(false);
  const [showEnvelope, setShowEnvelope] = useState(true);
  const [hiddenFields, setHiddenFields] = useState(() => new Set());
  const [camera, setCamera] = useState(() => ({ ...DEFAULT_3D_CAMERA }));
  const [preset, setPreset] = useState('iso');
  const [hovered, setHovered] = useState(null);
  const dragRef = useRef(null);

  const geo = useMemo(
    () => buildOptical3DGeometry(layout, { mode: renderMode === 'wireframe' ? 'solid' : renderMode, model }),
    [layout, renderMode, model],
  );
  const rayBundles = useMemo(() => build3DRayBundles(showRays ? trace : null), [trace, showRays]);
  const activeEnvelopeRings = useMemo(
    () => compute3DEnvelopeRings(rayBundles.rays, hiddenFields),
    [rayBundles.rays, hiddenFields],
  );
  const traceFields = useMemo(
    () => [...new Set(rayBundles.rays.map((r) => r.fieldIndex))].sort((a, b) => a - b),
    [rayBundles.rays],
  );

  useEffect(() => {
    setHiddenFields(new Set());
  }, [trace?.result_id]);

  useEffect(() => {
    if (presetRequest?.preset && CAMERA_PRESETS_3D[presetRequest.preset]) {
      setPreset(presetRequest.preset);
      setCamera({ ...CAMERA_PRESETS_3D[presetRequest.preset] });
    }
  }, [presetRequest]);

  // Native non-passive wheel zoom listener to avoid passive event console warnings
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return undefined;
    const onWheel = (e) => {
      if (!e.deltaY || !Number.isFinite(e.deltaY)) return;
      e.preventDefault();
      const factor = e.deltaY < 0 ? 1.12 : 0.89;
      setCamera((c) => zoomCamera3D(c, factor));
    };
    canvas.addEventListener('wheel', onWheel, { passive: false });
    return () => canvas.removeEventListener('wheel', onWheel);
  }, []);

  useEffect(() => {
    const el = hostRef.current;
    if (!el) return undefined;
    const update = () => {
      const rect = el.getBoundingClientRect();
      if (rect.width > 20 && rect.height > 20) {
        setSize({ width: Math.round(rect.width), height: Math.round(rect.height) });
      }
    };
    update();
    const ro = new ResizeObserver(update);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const surfaceLookup = useMemo(() => {
    const map = new Map();
    for (const s of model?.surfaces || []) map.set(s.index, s);
    return map;
  }, [model]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || !geo) return;
    const dpr = Math.min(window.devicePixelRatio || 2, 2.5);
    const { width, height } = size;
    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(height * dpr);
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    ctx.save();
    ctx.scale(dpr, dpr);
    ctx.clearRect(0, 0, width, height);

    const effectiveWidth = Math.max(240, width - rightInset);
    const projectBase = createProjector3D({
      center: geo.center,
      radius: geo.radius,
      width: effectiveWidth,
      height,
      camera,
    });
    const project = (pt) => projectBase(pt);

    const palette = isDark ? GLASS_PALETTE.dark : GLASS_PALETTE.light;
    const lightDir = [0.42, 0.68, 0.60];
    const lMag = Math.hypot(...lightDir);
    const lx = lightDir[0] / lMag, ly = lightDir[1] / lMag, lz = lightDir[2] / lMag;

    // 1. Optical Z axis
    const ax0 = project(geo.axis[0]);
    const ax1 = project(geo.axis[1]);
    ctx.save();
    ctx.beginPath();
    ctx.setLineDash([4, 6]);
    ctx.strokeStyle = isDark ? 'rgba(241, 244, 248, 0.24)' : 'rgba(15, 23, 42, 0.22)';
    ctx.lineWidth = 1;
    ctx.moveTo(ax0.x, ax0.y);
    ctx.lineTo(ax1.x, ax1.y);
    ctx.stroke();
    ctx.restore();

    // 2. Optional mechanical barrel clearance rings (CA + 1.5 mm)
    if (showBarrel && geo.barrelRings.length) {
      ctx.save();
      ctx.setLineDash([3, 4]);
      ctx.strokeStyle = isDark ? 'rgba(148, 163, 184, 0.34)' : 'rgba(71, 85, 105, 0.34)';
      ctx.lineWidth = 1.1;
      for (const ring of geo.barrelRings) {
        ctx.beginPath();
        ring.pts.forEach((p, i) => {
          const q = project(p);
          if (i === 0) ctx.moveTo(q.x, q.y);
          else ctx.lineTo(q.x, q.y);
        });
        ctx.stroke();
      }
      ctx.restore();
    }

    // 3. Optional 3D ray beam envelope rings (computed strictly from currently visible fields)
    if (showRays && showEnvelope && activeEnvelopeRings.length >= 2) {
      ctx.save();
      ctx.strokeStyle = isDark ? 'rgba(109, 161, 245, 0.28)' : 'rgba(37, 82, 144, 0.22)';
      ctx.lineWidth = 1;
      for (const ring of activeEnvelopeRings) {
        ctx.beginPath();
        ring.pts.forEach((p, i) => {
          const q = project(p);
          if (i === 0) ctx.moveTo(q.x, q.y);
          else ctx.lineTo(q.x, q.y);
        });
        ctx.stroke();
      }
      ctx.restore();
    }

    // 4. Depth-sorted draw list (Image plane + Lens/Mirror solids + Stop diaphragm quads)
    const hitList = [];
    const drawItems = [];

    if (geo.imagePlane) {
      const cs = geo.imagePlane.corners.map(project);
      let dSum = 0;
      for (const p of cs) dSum += p.depth;
      drawItems.push({
        kind: 'image_plane',
        projVerts: cs,
        depth: dSum / cs.length,
        surfaceIndex: geo.imagePlane.index,
        frontIndex: geo.imagePlane.index,
        backIndex: geo.imagePlane.index,
        elementLabel: 'IMA',
        material: 'IMAGE',
      });
    }

    for (const face of geo.faces) {
      const projVerts = face.verts.map(project);
      let depthSum = 0;
      for (const p of projVerts) depthSum += p.depth;
      drawItems.push({
        kind: 'face',
        face,
        projVerts,
        depth: depthSum / projVerts.length,
        surfaceIndex: face.surfaceIndex ?? face.frontIndex,
        frontIndex: face.frontIndex,
        backIndex: face.backIndex,
        elementLabel: face.elementLabel,
        material: face.material,
      });
    }
    drawItems.sort((a, b) => a.depth - b.depth);

    const hoveredIdx = hovered?.surfaceIndex ?? null;

    for (const item of drawItems) {
      // Populate hitList for ALL modes (including wireframe) so picking works everywhere.
      // For rim & cutaway_cap faces spanning front->back, record front/back projected anchors so
      // clicking near the rear half of a cutaway cap or biconcave lens rim picks backIndex accurately.
      let frontAnchor = null;
      let backAnchor = null;
      if (item.kind === 'face' && item.frontIndex !== item.backIndex && (item.face.kind === 'rim' || item.face.kind === 'cutaway_cap')) {
        const pv = item.projVerts;
        if (item.face.kind === 'rim' && pv.length === 4) {
          // Rim quad vertices: [front0, front1, back1, back0]
          frontAnchor = { x: (pv[0].x + pv[1].x) * 0.5, y: (pv[0].y + pv[1].y) * 0.5 };
          backAnchor = { x: (pv[2].x + pv[3].x) * 0.5, y: (pv[2].y + pv[3].y) * 0.5 };
        } else if (item.face.kind === 'cutaway_cap' && pv.length >= 4) {
          const half = Math.floor(pv.length / 2);
          let fx = 0, fy = 0, bx = 0, by = 0;
          // At sign<0 cap vertices are reversed (back first, front second); match by 3D Z via face.verts
          const v3 = item.face.verts;
          let zFirst = 0, zSecond = 0;
          for (let k = 0; k < half; k++) { zFirst += v3[k][2]; fx += pv[k].x; fy += pv[k].y; }
          for (let k = half; k < pv.length; k++) { zSecond += v3[k][2]; bx += pv[k].x; by += pv[k].y; }
          const n1 = Math.max(1, half), n2 = Math.max(1, pv.length - half);
          const c1 = { x: fx / n1, y: fy / n1 };
          const c2 = { x: bx / n2, y: by / n2 };
          if (zFirst / n1 <= zSecond / n2) {
            frontAnchor = c1;
            backAnchor = c2;
          } else {
            frontAnchor = c2;
            backAnchor = c1;
          }
        }
      }
      hitList.push({
        kind: item.kind === 'face' ? item.face.kind : item.kind,
        surfaceIndex: item.surfaceIndex,
        frontIndex: item.frontIndex,
        backIndex: item.backIndex,
        frontAnchor,
        backAnchor,
        elementLabel: item.elementLabel,
        material: item.material,
        pts: item.projVerts,
        depth: item.depth,
      });

      if (item.kind === 'image_plane') {
        const isSel = selected === geo.imagePlane.index;
        const isHov = hoveredIdx === geo.imagePlane.index;
        ctx.save();
        ctx.beginPath();
        item.projVerts.forEach((p, i) => (i === 0 ? ctx.moveTo(p.x, p.y) : ctx.lineTo(p.x, p.y)));
        ctx.closePath();
        ctx.fillStyle = isDark ? 'rgba(241, 244, 248, 0.05)' : 'rgba(15, 23, 42, 0.045)';
        ctx.fill();
        ctx.strokeStyle = (isSel || isHov)
          ? (isDark ? '#f3f5f8' : '#111317')
          : (isDark ? 'rgba(241, 244, 248, 0.32)' : 'rgba(15, 23, 42, 0.28)');
        ctx.lineWidth = isSel ? 1.85 : isHov ? 1.45 : 1.1;
        ctx.stroke();
        const midTop = project([0, geo.imagePlane.half, geo.imagePlane.z]);
        const midBot = project([0, -geo.imagePlane.half, geo.imagePlane.z]);
        const midL = project([-geo.imagePlane.half, 0, geo.imagePlane.z]);
        const midR = project([geo.imagePlane.half, 0, geo.imagePlane.z]);
        ctx.strokeStyle = isDark ? 'rgba(241, 244, 248, 0.14)' : 'rgba(15, 23, 42, 0.12)';
        ctx.lineWidth = 0.8;
        ctx.beginPath();
        ctx.moveTo(midTop.x, midTop.y);
        ctx.lineTo(midBot.x, midBot.y);
        ctx.moveTo(midL.x, midL.y);
        ctx.lineTo(midR.x, midR.y);
        ctx.stroke();
        ctx.restore();
        continue;
      }

      const { face, projVerts } = item;
      const exactSel = selected === item.surfaceIndex;
      const elemSel = !exactSel && (selected === face.frontIndex || selected === face.backIndex);
      const isSel = exactSel || elemSel;
      const exactHov = hoveredIdx != null && hoveredIdx === item.surfaceIndex;
      const elemHov = !exactHov && hoveredIdx != null && (hoveredIdx === face.frontIndex || hoveredIdx === face.backIndex);
      const isHov = exactHov || elemHov;

      if (face.kind === 'stop') {
        ctx.save();
        ctx.beginPath();
        projVerts.forEach((p, i) => (i === 0 ? ctx.moveTo(p.x, p.y) : ctx.lineTo(p.x, p.y)));
        ctx.closePath();
        const alpha = isSel ? 0.52 : isHov ? 0.44 : (isDark ? 0.34 : 0.28);
        ctx.fillStyle = isDark ? `rgba(245, 158, 11, ${alpha})` : `rgba(180, 83, 9, ${alpha})`;
        ctx.fill();
        ctx.restore();
        continue;
      }

      if (renderMode === 'wireframe') continue;

      const style = palette[face.tone] || palette.crown;
      const rn = rotateNormal3D(face.normal, camera);
      const ndotl = Math.abs(rn[0] * lx + rn[1] * ly + rn[2] * lz);
      const fresnel = Math.pow(1 - Math.abs(rn[2]), 1.6);

      const rgb = face.kind === 'cutaway_cap' ? style.cap : style.base;
      const shade = 0.66 + 0.34 * ndotl + (face.kind === 'dome' ? fresnel * 0.24 : 0);
      const r = Math.min(255, Math.round(rgb[0] * shade));
      const g = Math.min(255, Math.round(rgb[1] * shade));
      const b = Math.min(255, Math.round(rgb[2] * shade));

      let alpha = face.tone === 'mirror'
        ? (face.kind === 'cutaway_cap' ? 0.72 : 0.58)
        : face.kind === 'cutaway_cap'
          ? (isDark ? 0.52 : 0.44)
          : face.kind === 'rim'
            ? (isDark ? 0.36 : 0.30)
            : (isDark ? 0.22 + fresnel * 0.28 : 0.18 + fresnel * 0.24);
      if (exactSel) alpha = Math.min(0.82, alpha + 0.20);
      else if (elemSel) alpha = Math.min(0.72, alpha + 0.09);
      else if (exactHov) alpha = Math.min(0.76, alpha + 0.14);
      else if (elemHov) alpha = Math.min(0.68, alpha + 0.06);

      ctx.beginPath();
      projVerts.forEach((p, i) => (i === 0 ? ctx.moveTo(p.x, p.y) : ctx.lineTo(p.x, p.y)));
      ctx.closePath();
      ctx.fillStyle = `rgba(${r}, ${g}, ${b}, ${alpha.toFixed(3)})`;
      ctx.fill();

      if (face.kind === 'cutaway_cap') {
        ctx.strokeStyle = (isSel || isHov) ? (isDark ? '#f8fafc' : '#0f172a') : style.edge;
        ctx.lineWidth = isSel ? 1.85 : isHov ? 1.45 : 1.15;
        ctx.stroke();
      }
    }

    // 5. Crisp stop aperture inner-bore highlight
    if (geo.stopRing) {
      const inner = geo.stopRing.innerPts.map(project);
      const isSel = selected === geo.stopRing.index;
      ctx.save();
      ctx.strokeStyle = isSel
        ? (isDark ? '#fde68a' : '#92400e')
        : (isDark ? 'rgba(251, 191, 36, 0.85)' : 'rgba(180, 83, 9, 0.82)');
      ctx.lineWidth = isSel ? 2.2 : 1.35;
      ctx.beginPath();
      inner.forEach((p, i) => (i === 0 ? ctx.moveTo(p.x, p.y) : ctx.lineTo(p.x, p.y)));
      ctx.stroke();
      ctx.restore();
    }

    // 6. Crisp rim & wireframe outlines (distinguishes exact selected/hovered front vs back surface)
    ctx.save();
    for (const ring of geo.wireRings) {
      const exactSel = selected === ring.surfaceIndex;
      const elemSel = !exactSel && (selected === ring.frontIndex || selected === ring.backIndex);
      const exactHov = hoveredIdx != null && hoveredIdx === ring.surfaceIndex;
      const elemHov = !exactHov && hoveredIdx != null && (hoveredIdx === ring.frontIndex || hoveredIdx === ring.backIndex);
      ctx.beginPath();
      ring.pts.forEach((p, i) => {
        const q = project(p);
        if (i === 0) ctx.moveTo(q.x, q.y);
        else ctx.lineTo(q.x, q.y);
      });
      ctx.strokeStyle = exactSel
        ? (isDark ? '#f8fafc' : '#111317')
        : exactHov
          ? (isDark ? 'rgba(248, 250, 252, 0.88)' : 'rgba(17, 19, 23, 0.84)')
          : elemSel || elemHov
            ? (isDark ? 'rgba(203, 213, 225, 0.62)' : 'rgba(51, 65, 85, 0.56)')
            : renderMode === 'wireframe'
              ? (isDark ? 'rgba(138, 188, 252, 0.74)' : 'rgba(37, 82, 144, 0.70)')
              : (isDark ? 'rgba(203, 213, 225, 0.36)' : 'rgba(51, 65, 85, 0.34)');
      ctx.lineWidth = exactSel ? 2.15 : exactHov ? 1.65 : (elemSel || elemHov) ? 1.25 : renderMode === 'wireframe' ? 1.25 : 0.9;
      ctx.stroke();
    }
    if (renderMode === 'wireframe') {
      for (const mer of geo.wireMeridians) {
        const exactSel = selected === mer.surfaceIndex;
        const elemSel = !exactSel && (selected === mer.frontIndex || selected === mer.backIndex);
        const exactHov = hoveredIdx != null && hoveredIdx === mer.surfaceIndex;
        const elemHov = !exactHov && hoveredIdx != null && (hoveredIdx === mer.frontIndex || hoveredIdx === mer.backIndex);
        ctx.beginPath();
        mer.pts.forEach((p, i) => {
          const q = project(p);
          if (i === 0) ctx.moveTo(q.x, q.y);
          else ctx.lineTo(q.x, q.y);
        });
        ctx.strokeStyle = exactSel
          ? (isDark ? '#f8fafc' : '#111317')
          : exactHov
            ? (isDark ? 'rgba(248, 250, 252, 0.88)' : 'rgba(17, 19, 23, 0.84)')
            : (elemSel || elemHov)
              ? (isDark ? 'rgba(203, 213, 225, 0.54)' : 'rgba(51, 65, 85, 0.50)')
              : (isDark ? 'rgba(148, 163, 184, 0.38)' : 'rgba(71, 85, 105, 0.36)');
        ctx.lineWidth = exactSel ? 1.65 : exactHov ? 1.35 : (elemSel || elemHov) ? 1.05 : 0.9;
        ctx.stroke();
      }
    }
    ctx.restore();

    // 7. Real 3D Ray Bundles (honors global showRays AND per-field visibility)
    if (showRays && rayBundles.rays.length) {
      ctx.save();
      ctx.lineCap = 'round';
      ctx.lineJoin = 'round';
      for (const ray of rayBundles.rays) {
        if (hiddenFields.has(ray.fieldIndex)) continue;
        const col = fieldColor(ray.fieldIndex, isDark);
        ctx.beginPath();
        ray.pts.forEach((p, i) => {
          const q = project(p);
          if (i === 0) ctx.moveTo(q.x, q.y);
          else ctx.lineTo(q.x, q.y);
        });
        ctx.strokeStyle = col;
        ctx.globalAlpha = ray.isChief ? 0.96 : 0.68;
        ctx.lineWidth = ray.isChief ? 1.85 : 1.1;
        ctx.stroke();
      }
      ctx.restore();
    }

    // 8. Unobstructed Orientation Triad Gizmo (bottom-left corner)
    const gx = 36;
    const gy = height - 36;
    const gLen = 22;
    const axes = [
      { vec: [1, 0, 0], label: 'X', color: isDark ? '#fb7185' : '#c93b47' },
      { vec: [0, 1, 0], label: 'Y', color: isDark ? '#34d399' : '#118a62' },
      { vec: [0, 0, 1], label: 'Z', color: isDark ? '#6da1f5' : '#255290' },
    ];
    ctx.save();
    ctx.font = '600 10px "JetBrains Mono", Consolas, monospace';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    for (const ax of axes) {
      const d = rotateNormal3D(ax.vec, camera);
      const ex = gx + d[0] * gLen;
      const ey = gy - d[1] * gLen;
      ctx.beginPath();
      ctx.strokeStyle = ax.color;
      ctx.lineWidth = 1.6;
      ctx.moveTo(gx, gy);
      ctx.lineTo(ex, ey);
      ctx.stroke();
      ctx.fillStyle = ax.color;
      ctx.fillText(ax.label, gx + d[0] * (gLen + 9), gy - d[1] * (gLen + 9));
    }
    ctx.restore();

    hitPolysRef.current = hitList;
    ctx.restore();
  }, [geo, rayBundles, activeEnvelopeRings, showRays, hiddenFields, size, camera, selected, hovered, isDark, renderMode, showBarrel, showEnvelope, rightInset]);

  const applyPreset = (id) => {
    setPreset(id);
    setCamera({ ...(CAMERA_PRESETS_3D[id] || DEFAULT_3D_CAMERA) });
  };

  const toggleField = (fIdx) => {
    setHiddenFields((prev) => {
      const next = new Set(prev);
      if (next.has(fIdx)) next.delete(fIdx);
      else next.add(fIdx);
      return next;
    });
  };

  const pickHit = (px, py) => {
    const hits = hitPolysRef.current;
    for (let i = hits.length - 1; i >= 0; i--) {
      const h = hits[i];
      if (pointInPolygon(px, py, h.pts)) {
        if (h.frontAnchor && h.backAnchor && h.frontIndex !== h.backIndex) {
          const dFront = Math.hypot(px - h.frontAnchor.x, py - h.frontAnchor.y);
          const dBack = Math.hypot(px - h.backAnchor.x, py - h.backAnchor.y);
          return { ...h, surfaceIndex: dBack < dFront ? h.backIndex : h.frontIndex };
        }
        return h;
      }
    }
    return null;
  };

  const hoveredReadout = useMemo(() => {
    if (!hovered) return null;
    const s = surfaceLookup.get(hovered.surfaceIndex);
    const frontSurf = surfaceLookup.get(hovered.frontIndex);
    const surfMatRaw = String(s?.material || '').trim();
    const isSurfAir = !surfMatRaw || surfMatRaw.toUpperCase() === 'AIR';
    const elemMat = String(frontSurf?.material || hovered.material || '').trim();
    const isBackSurf = hovered.frontIndex !== hovered.backIndex && hovered.surfaceIndex === hovered.backIndex;
    const glass = lookupOpticalGlass(!isSurfAir ? surfMatRaw : elemMat);
    const range = hovered.frontIndex !== hovered.backIndex
      ? `S${hovered.surfaceIndex} (S${hovered.frontIndex}–S${hovered.backIndex})`
      : `S${hovered.surfaceIndex}`;
    const matLabel = isBackSurf
      ? (isSurfAir ? `${elemMat || 'GLASS'} → AIR` : `${elemMat} | ${surfMatRaw}`)
      : (surfMatRaw || elemMat || 'AIR');
    return {
      title: `${hovered.elementLabel ? `${hovered.elementLabel} · ` : ''}${range}`,
      material: matLabel,
      glassNote: glass ? `nd ${glass.nd.toFixed(3)} / Vd ${glass.vd.toFixed(1)}` : null,
      detail: s ? `R ${fmtShort(s.radius)} · T ${fmtShort(s.thickness)} · SD ${fmtShort(s.semi_diameter)}` : null,
    };
  }, [hovered, surfaceLookup]);

  return (
    <div
      ref={hostRef}
      data-testid="optical-scene-3d"
      className="relative h-full w-full select-none overflow-hidden"
      onContextMenu={(e) => e.preventDefault()}
    >
      <canvas
        ref={canvasRef}
        className={`h-full w-full block ${hovered ? 'cursor-pointer' : 'cursor-grab'} active:cursor-grabbing`}
        onPointerDown={(e) => {
          if (e.button !== 0 && e.button !== 2) return;
          dragRef.current = {
            pointerId: e.pointerId,
            startX: e.clientX,
            startY: e.clientY,
            lastX: e.clientX,
            lastY: e.clientY,
            moved: false,
            panning: e.button === 2 || e.shiftKey,
          };
          e.currentTarget.setPointerCapture(e.pointerId);
        }}
        onPointerMove={(e) => {
          const d = dragRef.current;
          if (d && d.pointerId === e.pointerId) {
            const dx = e.clientX - d.lastX;
            const dy = e.clientY - d.lastY;
            if (Math.hypot(e.clientX - d.startX, e.clientY - d.startY) > 4) d.moved = true;
            d.lastX = e.clientX;
            d.lastY = e.clientY;
            setPreset('');
            setCamera((c) => (d.panning ? panCamera3D(c, dx, dy) : orbitCamera3D(c, dx, dy)));
            return;
          }
          const rect = e.currentTarget.getBoundingClientRect();
          const hit = pickHit(e.clientX - rect.left, e.clientY - rect.top);
          setHovered((prev) => {
            if (!hit && !prev) return prev;
            if (hit && prev && hit.surfaceIndex === prev.surfaceIndex && hit.frontIndex === prev.frontIndex) return prev;
            return hit
              ? {
                surfaceIndex: hit.surfaceIndex,
                frontIndex: hit.frontIndex,
                backIndex: hit.backIndex,
                elementLabel: hit.elementLabel,
                material: hit.material,
              }
              : null;
          });
        }}
        onPointerLeave={() => setHovered(null)}
        onPointerUp={(e) => {
          const d = dragRef.current;
          if (!d || d.pointerId !== e.pointerId) return;
          dragRef.current = null;
          if (e.currentTarget.hasPointerCapture(e.pointerId)) {
            e.currentTarget.releasePointerCapture(e.pointerId);
          }
          if (!d.moved && onSelect) {
            const rect = e.currentTarget.getBoundingClientRect();
            const hit = pickHit(e.clientX - rect.left, e.clientY - rect.top);
            if (hit) onSelect(hit.surfaceIndex);
          }
        }}
        onPointerCancel={(e) => {
          if (dragRef.current?.pointerId === e.pointerId) {
            dragRef.current = null;
            if (e.currentTarget.hasPointerCapture(e.pointerId)) {
              e.currentTarget.releasePointerCapture(e.pointerId);
            }
          }
        }}
        onDoubleClick={() => applyPreset('iso')}
      />

      {/* Compact 3D Controls Bar (portaled into LayoutStage top-left flex stack to guarantee zero overlap) */}
      {(() => {
        const bar = (
          <div
            className={controlsContainer
              ? 'flex flex-wrap items-center gap-1.5 pointer-events-auto'
              : 'absolute top-[52px] left-4 z-20 flex flex-wrap items-center gap-1.5'}
            style={controlsContainer ? undefined : { maxWidth: rightInset > 0 ? `calc(100% - ${rightInset + 32}px)` : 'calc(100% - 32px)' }}
            data-testid="scene-3d-controls"
          >
            <div className="glass-surface rounded-xl p-1 flex items-center gap-0.5">
              {[
                ['cutaway', t('layout.mode_cutaway')],
                ['solid', t('layout.mode_solid')],
                ['wireframe', t('layout.mode_wireframe')],
              ].map(([id, lbl]) => (
                <button
                  key={id}
                  type="button"
                  data-3d-mode={id}
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => setRenderMode(id)}
                  className={`chip-btn !h-6 !px-2 text-[11px] ${renderMode === id ? 'is-active' : ''}`}
                >
                  {lbl}
                </button>
              ))}
            </div>

            <div className="glass-surface rounded-xl p-1 flex items-center gap-0.5">
              {[
                ['iso', t('layout.preset_iso')],
                ['side_yz', t('layout.preset_yz')],
                ['top_xz', t('layout.preset_xz')],
                ['front_z', t('layout.preset_front')],
              ].map(([id, lbl]) => (
                <button
                  key={id}
                  type="button"
                  data-3d-preset={id}
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => applyPreset(id)}
                  className={`chip-btn !h-6 !px-2 text-[11px] font-mono-tech ${preset === id ? 'is-subtle-active' : ''}`}
                >
                  {lbl}
                </button>
              ))}
              <button
                type="button"
                className="icon-btn !w-6 !h-6"
                title={t('layout.zoom_reset')}
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => applyPreset('iso')}
              >
                <RotateCcw size={12} />
              </button>
            </div>

            <div className="glass-surface rounded-xl p-1 flex items-center gap-0.5">
              <button
                type="button"
                aria-pressed={showBarrel}
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => setShowBarrel((v) => !v)}
                className={`chip-btn !h-6 !px-2 text-[11px] ${showBarrel ? 'is-subtle-active' : ''}`}
              >
                <Layers size={11} /> {t('layout.barrel_envelope')}
              </button>
              {showRays && rayBundles.envelopeRings.length >= 2 && (
                <button
                  type="button"
                  aria-pressed={showEnvelope}
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => setShowEnvelope((v) => !v)}
                  className={`chip-btn !h-6 !px-2 text-[11px] ${showEnvelope ? 'is-subtle-active' : ''}`}
                >
                  <Eye size={11} /> {t('layout.ray_envelope')}
                </button>
              )}
            </div>

            {showRays && traceFields.length > 0 && (
              <div className="glass-surface rounded-xl p-1 flex items-center gap-0.5" data-testid="scene-3d-field-toggles">
                {traceFields.map((fIdx) => {
                  const active = !hiddenFields.has(fIdx);
                  return (
                    <button
                      key={fIdx}
                      type="button"
                      aria-pressed={active}
                      onMouseDown={(e) => e.preventDefault()}
                      onClick={() => toggleField(fIdx)}
                      className={`chip-btn !h-6 !px-2 text-[10.5px] font-mono-tech ${active ? 'is-subtle-active' : 'opacity-45'}`}
                    >
                      <span className="w-2 h-2 rounded-full" style={{ background: fieldColor(fIdx, isDark) }} />
                      <span>F{fIdx}</span>
                    </button>
                  );
                })}
              </div>
            )}
          </div>
        );
        return controlsContainer ? createPortal(bar, controlsContainer) : bar;
      })()}

      {/* Rich Hover Optical Inspection Readout Pill */}
      {hoveredReadout && (
        <div
          data-testid="scene-3d-hover-readout"
          className="pointer-events-none absolute bottom-16 left-16 z-20 glass-surface rounded-xl px-3 py-1.5 text-[11px] font-mono-tech flex items-center gap-2.5"
        >
          <span className="font-semibold text-[var(--st-text)]">{hoveredReadout.title}</span>
          <span className="badge-status badge-info !py-0 !text-[10px]">{hoveredReadout.material}</span>
          {hoveredReadout.glassNote && <span className="text-[var(--st-muted)]">{hoveredReadout.glassNote}</span>}
          {hoveredReadout.detail && <span className="text-[var(--st-muted)] hidden sm:inline">{hoveredReadout.detail}</span>}
        </div>
      )}
    </div>
  );
}
