/**
 * Pure 3D Optical Geometry, Camera Math & Projection Engine (Zero External Dependencies).
 * Reconstructs exact revolved 3D lens solids, mirror substrates, 3/4 cutaways, depth-sorted
 * stop diaphragms, image planes, mechanical barrel clearance envelopes, and real 3D ray bundles.
 */

export const CAMERA_PRESETS_3D = {
  iso: { yaw: -0.58, pitch: 0.34, zoom: 1.0, panX: 0, panY: 0 },
  side_yz: { yaw: 0.0, pitch: 0.0, zoom: 1.0, panX: 0, panY: 0 },
  top_xz: { yaw: 0.0, pitch: 1.52, zoom: 1.0, panX: 0, panY: 0 },
  front_z: { yaw: -1.52, pitch: 0.08, zoom: 1.0, panX: 0, panY: 0 },
};

export const DEFAULT_3D_CAMERA = { ...CAMERA_PRESETS_3D.iso };

export const MIN_3D_ZOOM = 0.35;
export const MAX_3D_ZOOM = 6.0;

export function clamp(v, lo, hi) {
  return Math.max(lo, Math.min(hi, v));
}

export function orbitCamera3D(cam, dx, dy) {
  return {
    ...cam,
    yaw: cam.yaw + dx * 0.0085,
    pitch: clamp(cam.pitch + dy * 0.0085, -1.53, 1.53),
  };
}

export function panCamera3D(cam, dx, dy) {
  return {
    ...cam,
    panX: cam.panX + dx,
    panY: cam.panY + dy,
  };
}

export function zoomCamera3D(cam, factor) {
  return {
    ...cam,
    zoom: clamp(cam.zoom * factor, MIN_3D_ZOOM, MAX_3D_ZOOM),
  };
}

/**
 * Optical axes convention:
 *   Optical axis = +Z (left -> right in standard YZ side view)
 *   Vertical     = +Y (up)
 *   Depth        = +X (toward viewer in YZ view)
 * Returns screen projection { x, y, depth, scale } in canvas pixels.
 */
export function createProjector3D({ center, radius, width, height, camera, fov = 2.9 }) {
  const cy = Math.cos(camera.yaw);
  const sy = Math.sin(camera.yaw);
  const cp = Math.cos(camera.pitch);
  const sp = Math.sin(camera.pitch);
  const span = Math.max(radius, 1e-6);
  const baseScale = (Math.min(width, height) * 0.42 * camera.zoom) / span;
  const dist = span * fov;

  return function project(pt) {
    const lz = pt[2] - center[2];
    const ly = pt[1] - center[1];
    const lx = pt[0] - center[0];

    const rx = lz * cy - lx * sy;
    const rz0 = lz * sy + lx * cy;

    const ry = ly * cp - rz0 * sp;
    const rz = ly * sp + rz0 * cp;

    const persp = dist / Math.max(dist - rz * 0.55, span * 0.35);
    const sx = width * 0.5 + camera.panX + rx * baseScale * persp;
    const syScreen = height * 0.5 + camera.panY - ry * baseScale * persp;
    return { x: sx, y: syScreen, depth: rz, scale: baseScale * persp };
  };
}

export function rotateNormal3D(normal, camera) {
  const cy = Math.cos(camera.yaw);
  const sy = Math.sin(camera.yaw);
  const cp = Math.cos(camera.pitch);
  const sp = Math.sin(camera.pitch);
  const [nx, ny, nz] = normal;
  const rx = nz * cy - nx * sy;
  const rz0 = nz * sy + nx * cy;
  const ry = ny * cp - rz0 * sp;
  const rz = ny * sp + rz0 * cp;
  const mag = Math.hypot(rx, ry, rz) || 1;
  return [rx / mag, ry / mag, rz / mag];
}

function extractUpperHalfProfile(points, targetSteps = 10) {
  if (!Array.isArray(points) || points.length < 2) return [];
  const upper = points
    .filter((p) => Array.isArray(p) && p.length >= 2 && Number.isFinite(p[0]) && Number.isFinite(p[1]) && p[1] >= -1e-6)
    .map(([z, y]) => [z, Math.max(0, y)])
    .sort((a, b) => a[1] - b[1]);
  if (upper.length < 2) return [];
  if (upper.length <= targetSteps + 1) return upper;
  const sampled = [];
  for (let i = 0; i <= targetSteps; i++) {
    const idx = Math.round((i / targetSteps) * (upper.length - 1));
    sampled.push(upper[idx]);
  }
  return sampled;
}

function quadNormal(a, b, c) {
  const ux = b[0] - a[0], uy = b[1] - a[1], uz = b[2] - a[2];
  const vx = c[0] - a[0], vy = c[1] - a[1], vz = c[2] - a[2];
  const nx = uy * vz - uz * vy;
  const ny = uz * vx - ux * vz;
  const nz = ux * vy - uy * vx;
  const mag = Math.hypot(nx, ny, nz) || 1;
  return [nx / mag, ny / mag, nz / mag];
}

function revolvePoint(z, r, theta) {
  return [r * Math.sin(theta), r * Math.cos(theta), z];
}

function classifyGlassTone(material) {
  const m = String(material || '').toUpperCase();
  if (m === 'MIRROR') return 'mirror';
  if (/SF|ZF|F2|F4|F5|F6|TIH|FD|LAF|ZLAF/.test(m)) return 'flint';
  if (/FK|PK|CAF2|FPL|FCD/.test(m)) return 'ed';
  return 'crown';
}

function isMirrorSurface(layoutSurf, modelSurf) {
  if (layoutSurf?.is_mirror) return true;
  const mat = String(modelSurf?.material || layoutSurf?.material || '').trim().toUpperCase();
  if (mat === 'MIRROR') return true;
  const kind = String(layoutSurf?.kind || '').toLowerCase();
  return kind === 'mirror';
}

/**
 * Build 3D revolved faces, cutaway caps, wireframe rings, mirror substrates,
 * depth-sorted stop ring quads, image plane, and bounding sphere from a Workbench 2D axial `layout`.
 */
export function buildOptical3DGeometry(layout, { mode = 'cutaway', segments = 28, radialSteps = 8, model = null } = {}) {
  if (!layout || layout.status !== 'ready' || !Array.isArray(layout.surfaces) || !layout.surfaces.length) {
    return null;
  }

  const surfaceByIndex = new Map(layout.surfaces.map((s) => [s.index, s]));
  const modelSurfByIndex = new Map((model?.surfaces || []).map((s) => [s.index, s]));
  const cutaway = mode === 'cutaway';
  // Cutaway leaves a 90° open wedge facing the front-upper-right (+X, +Y) camera quadrant
  const thetaStart = cutaway ? Math.PI * 0.5 : 0;
  const thetaSweep = cutaway ? Math.PI * 1.5 : Math.PI * 2;
  const segCount = Math.max(8, cutaway ? Math.round(segments * 0.75) : segments);

  const faces = [];
  const wireRings = [];
  const wireMeridians = [];
  const barrelRings = [];
  const coveredSurfaces = new Set();

  let minX = Infinity, maxX = -Infinity;
  let minY = Infinity, maxY = -Infinity;
  let minZ = Infinity, maxZ = -Infinity;

  const expandPt = (p) => {
    if (!Number.isFinite(p[0]) || !Number.isFinite(p[1]) || !Number.isFinite(p[2])) return;
    if (p[0] < minX) minX = p[0];
    if (p[0] > maxX) maxX = p[0];
    if (p[1] < minY) minY = p[1];
    if (p[1] > maxY) maxY = p[1];
    if (p[2] < minZ) minZ = p[2];
    if (p[2] > maxZ) maxZ = p[2];
  };

  const addRevolvedSolid = ({ frontProf, backProf, frontIndex, backIndex, material, tone, elementLabel, includeBarrel = true }) => {
    const frontRim = frontProf.at(-1);
    const backRim = backProf.at(-1);
    const maxR = Math.max(frontRim[1], backRim[1]);

    const addDome = (prof, surfaceIndex, flipNormal) => {
      for (let j = 0; j < segCount; j++) {
        const t0 = thetaStart + (thetaSweep * j) / segCount;
        const t1 = thetaStart + (thetaSweep * (j + 1)) / segCount;
        for (let i = 0; i < prof.length - 1; i++) {
          const [z0, r0] = prof[i];
          const [z1, r1] = prof[i + 1];
          const p00 = revolvePoint(z0, r0, t0);
          const p10 = revolvePoint(z1, r1, t0);
          const p11 = revolvePoint(z1, r1, t1);
          const p01 = revolvePoint(z0, r0, t1);
          expandPt(p00);
          expandPt(p10);
          expandPt(p11);
          expandPt(p01);
          const verts = flipNormal ? [p00, p01, p11, p10] : [p00, p10, p11, p01];
          const norm = quadNormal(verts[0], verts[1], verts[2]);
          faces.push({
            kind: 'dome',
            tone,
            material,
            elementLabel,
            surfaceIndex,
            frontIndex,
            backIndex,
            verts,
            normal: norm,
          });
        }
      }
      const rimZ = prof.at(-1)[0];
      const rimR = prof.at(-1)[1];
      const ringPts = [];
      for (let j = 0; j <= segCount; j++) {
        const th = thetaStart + (thetaSweep * j) / segCount;
        ringPts.push(revolvePoint(rimZ, rimR, th));
      }
      wireRings.push({ kind: 'rim', surfaceIndex, frontIndex, backIndex, pts: ringPts });
    };

    addDome(frontProf, frontIndex, false);
    addDome(backProf, backIndex, true);

    // Cylindrical outer rim connecting front rim -> back rim
    for (let j = 0; j < segCount; j++) {
      const t0 = thetaStart + (thetaSweep * j) / segCount;
      const t1 = thetaStart + (thetaSweep * (j + 1)) / segCount;
      const p00 = revolvePoint(frontRim[0], frontRim[1], t0);
      const p10 = revolvePoint(backRim[0], backRim[1], t0);
      const p11 = revolvePoint(backRim[0], backRim[1], t1);
      const p01 = revolvePoint(frontRim[0], frontRim[1], t1);
      const verts = [p00, p01, p11, p10];
      faces.push({
        kind: 'rim',
        tone,
        material,
        elementLabel,
        surfaceIndex: frontIndex,
        frontIndex,
        backIndex,
        verts,
        normal: quadNormal(verts[0], verts[1], verts[2]),
      });
    }

    // Meridional cutaway section caps with exact opposite outward normals & consistent winding
    if (cutaway) {
      const capSpecs = [
        { ang: thetaStart, sign: -1 },
        { ang: thetaStart + thetaSweep, sign: 1 },
      ];
      for (const { ang, sign } of capSpecs) {
        const forward = [
          ...frontProf.map(([z, r]) => revolvePoint(z, r, ang)),
          ...[...backProf].reverse().map(([z, r]) => revolvePoint(z, r, ang)),
        ];
        // At thetaStart outward normal is -e_theta = (-cos, +sin, 0) -> reversed winding;
        // at thetaEnd outward normal is +e_theta = (+cos, -sin, 0) -> forward winding.
        const capVerts = sign < 0 ? [...forward].reverse() : forward;
        const norm = [sign * Math.cos(ang), -sign * Math.sin(ang), 0];
        faces.push({
          kind: 'cutaway_cap',
          tone,
          material,
          elementLabel,
          surfaceIndex: frontIndex,
          frontIndex,
          backIndex,
          verts: capVerts,
          normal: norm,
        });
      }
    }

    // Meridians for wireframe mode
    const merAngles = cutaway
      ? [thetaStart, thetaStart + thetaSweep * 0.33, thetaStart + thetaSweep * 0.66, thetaStart + thetaSweep]
      : [0, Math.PI * 0.25, Math.PI * 0.5, Math.PI * 0.75, Math.PI, Math.PI * 1.25, Math.PI * 1.5, Math.PI * 1.75];
    for (const ang of merAngles) {
      wireMeridians.push({
        surfaceIndex: frontIndex,
        frontIndex,
        backIndex,
        pts: frontProf.map(([z, r]) => revolvePoint(z, r, ang)),
      });
      wireMeridians.push({
        surfaceIndex: backIndex,
        frontIndex,
        backIndex,
        pts: backProf.map(([z, r]) => revolvePoint(z, r, ang)),
      });
    }

    if (includeBarrel && maxR > 0) {
      const barrelR = maxR + 1.5;
      const midZ = (frontRim[0] + backRim[0]) * 0.5;
      const bPts = [];
      for (let j = 0; j <= 36; j++) {
        const th = (Math.PI * 2 * j) / 36;
        bPts.push(revolvePoint(midZ, barrelR, th));
      }
      barrelRings.push({ z: midZ, radius: barrelR, frontIndex, pts: bPts });
    }
  };

  let elemIdx = 0;
  for (const elem of layout.elements || []) {
    const frontSurf = surfaceByIndex.get(elem.front);
    const backSurf = surfaceByIndex.get(elem.back);
    if (!frontSurf || !backSurf) continue;

    const frontProf = extractUpperHalfProfile(frontSurf.points, radialSteps);
    const backProf = extractUpperHalfProfile(backSurf.points, radialSteps);
    if (frontProf.length < 2 || backProf.length < 2) continue;

    elemIdx += 1;
    coveredSurfaces.add(elem.front);
    coveredSurfaces.add(elem.back);
    addRevolvedSolid({
      frontProf,
      backProf,
      frontIndex: elem.front,
      backIndex: elem.back,
      material: elem.material,
      tone: classifyGlassTone(elem.material),
      elementLabel: `L${elemIdx}`,
      includeBarrel: true,
    });
  }

  // Standalone reflective mirrors & non-element physical optics (supports mirror-only / catadioptric systems)
  let mirrorIdx = 0;
  for (const s of layout.surfaces) {
    if (coveredSurfaces.has(s.index) || s.is_image || s.index === 0) continue;
    const modelSurf = modelSurfByIndex.get(s.index);
    const isMirror = isMirrorSurface(s, modelSurf);
    const hasStandaloneOptic = isMirror || (!s.is_stop && !(layout.elements || []).length);
    if (!hasStandaloneOptic) continue;

    const prof = extractUpperHalfProfile(s.points, radialSteps);
    if (prof.length < 2) continue;
    const maxR = prof.at(-1)[1];
    if (maxR <= 1e-4) continue;

    mirrorIdx += 1;
    const thickness = clamp(maxR * 0.14, 0.8, 3.0);
    // Offset substrate slightly behind mirror face along optical Z
    const backProf = prof.map(([z, r]) => [z + thickness, r]);
    coveredSurfaces.add(s.index);
    addRevolvedSolid({
      frontProf: prof,
      backProf,
      frontIndex: s.index,
      backIndex: s.index,
      material: isMirror ? 'MIRROR' : (modelSurf?.material || 'OPTIC'),
      tone: isMirror ? 'mirror' : 'crown',
      elementLabel: isMirror ? `M${mirrorIdx}` : `S${s.index}`,
      includeBarrel: true,
    });
  }

  // Stop aperture diaphragm (segmented 3D quads in depth-sorted faces + inner wire ring) & Image plane
  let stopRing = null;
  let imagePlane = null;
  for (const s of layout.surfaces) {
    const prof = extractUpperHalfProfile(s.points, 4);
    const maxR = prof.length ? Math.max(prof.at(-1)[1], 0.5) : 5;
    const z = Number.isFinite(s.vertex_z) ? s.vertex_z : (prof[0]?.[0] ?? 0);
    expandPt([-maxR, -maxR, z]);
    expandPt([maxR, maxR, z]);

    if (s.is_stop && !s.is_image) {
      const outerR = maxR * 1.3;
      const stopSegs = 36;
      const innerPts = [];
      const outerPts = [];
      for (let j = 0; j <= stopSegs; j++) {
        const th = (Math.PI * 2 * j) / stopSegs;
        innerPts.push(revolvePoint(z, maxR, th));
        outerPts.push(revolvePoint(z, outerR, th));
      }
      for (let j = 0; j < stopSegs; j++) {
        const verts = [innerPts[j], outerPts[j], outerPts[j + 1], innerPts[j + 1]];
        faces.push({
          kind: 'stop',
          tone: 'stop',
          material: 'STOP',
          elementLabel: 'STOP',
          surfaceIndex: s.index,
          frontIndex: s.index,
          backIndex: s.index,
          verts,
          normal: [0, 0, 1],
        });
      }
      expandPt([-outerR, -outerR, z]);
      expandPt([outerR, outerR, z]);
      stopRing = { index: s.index, z, innerR: maxR, outerR, innerPts, outerPts };
    }
    if (s.is_image) {
      const half = Math.max(maxR, 4);
      const corners = [
        [-half, -half, z],
        [half, -half, z],
        [half, half, z],
        [-half, half, z],
      ];
      expandPt([-half, -half, z]);
      expandPt([half, half, z]);
      imagePlane = { index: s.index, z, half, corners };
    }
  }

  if (!Number.isFinite(minZ)) {
    return null;
  }

  const center = [(minX + maxX) * 0.5, (minY + maxY) * 0.5, (minZ + maxZ) * 0.5];
  const radius = Math.max(
    Math.hypot(maxX - minX, maxY - minY, maxZ - minZ) * 0.52,
    1.0,
  );

  return {
    mode,
    units: layout.units || 'mm',
    bounds: { min: [minX, minY, minZ], max: [maxX, maxY, maxZ] },
    center,
    radius,
    axis: [
      [0, 0, minZ - radius * 0.14],
      [0, 0, maxZ + radius * 0.14],
    ],
    faces,
    wireRings,
    wireMeridians,
    barrelRings,
    stopRing,
    imagePlane,
  };
}

/**
 * Compute per-surface maximum beam envelope rings from visible 3D rays,
 * excluding any fields currently hidden via F1..Fn visibility toggles.
 */
export function compute3DEnvelopeRings(rays, hiddenFields = null) {
  if (!Array.isArray(rays) || !rays.length) return [];
  const hiddenSet = hiddenFields instanceof Set
    ? hiddenFields
    : Array.isArray(hiddenFields)
      ? new Set(hiddenFields)
      : null;

  const surfaceMax = new Map();
  for (const ray of rays) {
    if (hiddenSet && hiddenSet.has(ray.fieldIndex)) continue;
    const samples = Array.isArray(ray.surfaceSamples) ? ray.surfaceSamples : null;
    if (samples) {
      for (const s of samples) {
        const prev = surfaceMax.get(s.surface);
        if (!prev || s.radius > prev.radius) {
          surfaceMax.set(s.surface, { surface: s.surface, z: s.z, radius: s.radius });
        }
      }
    } else if (Array.isArray(ray.pts)) {
      ray.pts.forEach(([x, y, z], idx) => {
        const r = Math.hypot(x, y);
        const prev = surfaceMax.get(idx);
        if (!prev || r > prev.radius) {
          surfaceMax.set(idx, { surface: idx, z, radius: r });
        }
      });
    }
  }

  return [...surfaceMax.values()]
    .filter((entry) => entry.radius > 1e-4)
    .sort((a, b) => a.z - b.z)
    .map((entry) => {
      const ring = [];
      for (let j = 0; j <= 32; j++) {
        const th = (Math.PI * 2 * j) / 32;
        ring.push(revolvePoint(entry.z, entry.radius, th));
      }
      return { ...entry, pts: ring };
    });
}

/**
 * Extract 3D ray paths directly from trace.rays (preserving full [x, y, z] coordinates)
 * and compute per-surface maximum beam envelope radii (optionally excluding `hiddenFields`).
 */
export function build3DRayBundles(trace, hiddenFields = null) {
  if (!trace || !Array.isArray(trace.rays) || !trace.rays.length) {
    return { rays: [], envelopeRings: [] };
  }
  const rays = [];

  for (const ray of trace.rays) {
    if (!Array.isArray(ray.points) || ray.points.length < 2) continue;
    const pts = [];
    const surfaceSamples = [];
    for (const p of ray.points) {
      const [x, y, z] = p.xyz;
      if (!Number.isFinite(x) || !Number.isFinite(y) || !Number.isFinite(z)) continue;
      pts.push([x, y, z]);
      surfaceSamples.push({ surface: p.surface, z, radius: Math.hypot(x, y) });
    }
    if (pts.length >= 2) {
      rays.push({
        id: ray.id,
        fieldIndex: ray.field?.index ?? 1,
        waveIndex: ray.wave_index ?? 1,
        wavelengthUm: ray.wavelength_um,
        isChief: ray.px === 0 && ray.py === 0,
        complete: ray.termination?.kind === 'complete',
        pts,
        surfaceSamples,
      });
    }
  }

  return { rays, envelopeRings: compute3DEnvelopeRings(rays, hiddenFields) };
}
