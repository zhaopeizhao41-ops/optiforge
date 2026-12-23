import test from 'node:test';
import assert from 'node:assert/strict';
import {
  CAMERA_PRESETS_3D,
  DEFAULT_3D_CAMERA,
  MAX_3D_ZOOM,
  MIN_3D_ZOOM,
  build3DRayBundles,
  buildOptical3DGeometry,
  compute3DEnvelopeRings,
  createProjector3D,
  orbitCamera3D,
  panCamera3D,
  zoomCamera3D,
} from '../src/studio/optical-3d-math.js';
import {
  buildGlassMapOption,
  computeOpticalTelemetry,
  isCoaxialRefractiveSurfaceType,
  isSimulatedEngine,
  lookupOpticalGlass,
  parseSurfaceFromScope,
  powerScaleToInverseMeters,
} from '../src/studio/optical-metrics.js';
import {
  computeAnalysisComparison,
  formatComparisonAgentPrompt,
  localizeComparisonReason,
  localizeCoverageWarning,
  localizeHistoryError,
  localizeVerdictCriteria,
} from '../src/studio/analysis-comparison.js';
import { createWorkbenchApi } from '../src/workbench-api.js';
import {
  DEFAULT_AGENT_WIDTH,
  MAX_AGENT_WIDTH,
  MIN_AGENT_WIDTH,
  clampAgentWidth,
  filterSlashCommands,
  formatConversationMarkdown,
  formatOpticalSummaryMarkdown,
  loadAgentDrawerWidth,
  loadViewportMode,
  saveAgentDrawerWidth,
  saveViewportMode,
} from '../src/studio/studio-state.js';
import {
  extractMeritTrajectory,
  formatMeritDelta,
  summarizeStageStatusLocalized,
} from '../src/studio/workflow-format.js';
import { TRANSLATIONS } from '../src/studio/i18n.js';

function makeSampleLayout() {
  const mkPts = (z0, r, sd) => {
    const pts = [];
    for (let i = -8; i <= 8; i++) {
      const y = (sd * i) / 8;
      const s = Number.isFinite(r) ? (y * y) / (r * (1 + Math.sqrt(Math.max(0, 1 - (y / r) ** 2)))) : 0;
      pts.push([z0 + s, y]);
    }
    return pts;
  };
  return {
    status: 'ready',
    units: 'mm',
    surfaces: [
      { index: 1, vertex_z: 0, is_stop: false, is_image: false, points: mkPts(0, 25, 9) },
      { index: 2, vertex_z: 3.5, is_stop: true, is_image: false, points: mkPts(3.5, -40, 9) },
      { index: 3, vertex_z: 45, is_stop: false, is_image: true, points: mkPts(45, Infinity, 6) },
    ],
    elements: [
      { front: 1, back: 2, material: 'N-SK16', points: [] },
    ],
  };
}

test('3D optical lathe builds cutaway caps, domes, rims, stop ring, image plane, and handles invalid inputs', () => {
  assert.equal(buildOptical3DGeometry(null), null);
  assert.equal(buildOptical3DGeometry({ status: 'unsupported', surfaces: [] }), null);

  const layout = makeSampleLayout();
  const cut = buildOptical3DGeometry(layout, { mode: 'cutaway', segments: 16, radialSteps: 5 });
  assert.ok(cut);
  assert.ok(cut.faces.some((f) => f.kind === 'cutaway_cap'));
  assert.ok(cut.faces.some((f) => f.kind === 'dome'));
  assert.ok(cut.faces.some((f) => f.kind === 'rim'));
  assert.ok(cut.stopRing);
  assert.equal(cut.stopRing.index, 2);
  assert.ok(cut.imagePlane);
  assert.equal(cut.imagePlane.index, 3);
  assert.equal(cut.barrelRings.length, 1);

  const solid = buildOptical3DGeometry(layout, { mode: 'solid', segments: 16, radialSteps: 5 });
  assert.ok(solid);
  assert.equal(solid.faces.some((f) => f.kind === 'cutaway_cap'), false);

  // Camera math & clamping
  const orb = orbitCamera3D(DEFAULT_3D_CAMERA, 100, 10000);
  assert.ok(orb.pitch <= 1.53 && orb.pitch >= -1.53);
  assert.equal(zoomCamera3D(DEFAULT_3D_CAMERA, 100).zoom, MAX_3D_ZOOM);
  assert.equal(zoomCamera3D(DEFAULT_3D_CAMERA, 0.001).zoom, MIN_3D_ZOOM);
  const panned = panCamera3D(DEFAULT_3D_CAMERA, 12, -8);
  assert.equal(panned.panX, 12);
  assert.equal(panned.panY, -8);

  const proj = createProjector3D({
    center: cut.center,
    radius: cut.radius,
    width: 800,
    height: 600,
    camera: CAMERA_PRESETS_3D.side_yz,
  });
  const pFront = proj([0, 0, 0]);
  const pBack = proj([0, 0, 45]);
  assert.ok(Number.isFinite(pFront.x) && Number.isFinite(pBack.x));
  assert.ok(pBack.x > pFront.x, 'In YZ side view, +Z must project left-to-right');
});

test('3D ray bundle extractor computes exact ray paths and radial envelope rings', () => {
  assert.deepEqual(build3DRayBundles(null), { rays: [], envelopeRings: [] });
  const bundles = build3DRayBundles({
    rays: [
      {
        id: 'r1',
        field: { index: 1 },
        wave_index: 1,
        wavelength_um: 0.5876,
        px: 0,
        py: 0,
        termination: { kind: 'complete' },
        points: [
          { surface: 1, xyz: [0, 0, 0] },
          { surface: 2, xyz: [0, 0, 5] },
        ],
      },
      {
        id: 'r2',
        field: { index: 2 },
        wave_index: 1,
        wavelength_um: 0.5876,
        px: 0,
        py: 1,
        termination: { kind: 'complete' },
        points: [
          { surface: 1, xyz: [3, 4, 0] },
          { surface: 2, xyz: [0, 6, 5] },
        ],
      },
    ],
  });
  assert.equal(bundles.rays.length, 2);
  assert.equal(bundles.rays[0].isChief, true);
  assert.equal(bundles.rays[1].isChief, false);
  assert.equal(bundles.envelopeRings.length, 2);
  assert.equal(bundles.envelopeRings[0].radius, 5);
  assert.equal(bundles.envelopeRings[1].radius, 6);
});

test('optical glass lookup, paraxial telemetry, and Abbe glass map option work accurately', () => {
  assert.equal(lookupOpticalGlass('AIR'), null);
  assert.equal(lookupOpticalGlass('MIRROR'), null);
  assert.equal(lookupOpticalGlass('UNKNOWN_XYZ'), null);
  assert.equal(lookupOpticalGlass('SCHOTT:N-BK7')?.nd, 1.5168);
  assert.equal(lookupOpticalGlass('H-K9L')?.catalog, 'CDGM');
  assert.equal(lookupOpticalGlass('F2')?.name, 'N-F2');

  const cooke = {
    units: 'mm',
    settings: { aperture_type: 'EPD', aperture_value: 11.1 },
    surfaces: [
      { index: 0, radius: 'Infinity', thickness: 'Infinity', material: '', semi_diameter: 0 },
      { index: 1, radius: 22.0, thickness: 3.2, material: 'N-SK16', semi_diameter: 9.5 },
      { index: 2, radius: -435.0, thickness: 5.5, material: '', semi_diameter: 9.2 },
      { index: 3, radius: -22.2, thickness: 1.1, material: 'N-F2', semi_diameter: 6.0 },
      { index: 4, radius: 20.3, thickness: 4.7, material: '', semi_diameter: 5.8 },
      { index: 5, radius: 79.7, thickness: 2.8, material: 'N-SK16', semi_diameter: 8.5 },
      { index: 6, radius: -18.4, thickness: 42.0, material: '', semi_diameter: 8.8 },
      { index: 7, radius: 'Infinity', thickness: 0, material: '', semi_diameter: 18.0 },
    ],
  };
  const tel = computeOpticalTelemetry(cooke);
  assert.ok(tel);
  assert.equal(tel.elementCount, 3);
  assert.ok(Math.abs(tel.totalTrack - 59.3) < 1e-6);
  assert.ok(Math.abs(tel.bfl - 42.0) < 1e-6);
  assert.ok(Math.abs(tel.barrelLength - 17.3) < 1e-6);
  assert.equal(tel.maxAirGap, 5.5);
  assert.ok(tel.paraxialEfl > 40 && tel.paraxialEfl < 65, `Expected ~50mm Cooke EFL, got ${tel.paraxialEfl}`);
  assert.ok(tel.workingFNumber > 3.5 && tel.workingFNumber < 6.0);

  // Unknown custom glass must not fabricate a paraxial EFL
  const unknownModel = structuredClone(cooke);
  unknownModel.surfaces[1].material = 'CUSTOM_UNLISTED_99';
  const telUnknown = computeOpticalTelemetry(unknownModel);
  assert.equal(telUnknown.paraxialEfl, null);
  assert.equal(telUnknown.glassesUsed[0].known, false);

  const mapOpt = buildGlassMapOption(tel.glassesUsed, { isDark: true, locale: 'en' });
  assert.equal(mapOpt.xAxis.inverse, true);
  assert.equal(mapOpt.series.length, 2);
  // L1 & L3 share N-SK16 so they group cleanly into one non-overlapping point
  assert.equal(mapOpt.series[1].data.length, 2);
  assert.equal(mapOpt.series[1].data[0].labelText, 'L1, L3 · N-SK16');
  assert.equal(mapOpt.series[1].data[1].labelText, 'L2 · N-F2');
});

test('resizable drawer width, viewport mode, slash commands, merit trajectory & i18n parity', () => {
  const store = new Map();
  const storage = { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, v) };

  assert.equal(loadAgentDrawerWidth(storage), DEFAULT_AGENT_WIDTH);
  saveAgentDrawerWidth(9999, storage);
  assert.equal(loadAgentDrawerWidth(storage), MAX_AGENT_WIDTH);
  saveAgentDrawerWidth(120, storage);
  assert.equal(loadAgentDrawerWidth(storage), MIN_AGENT_WIDTH);

  assert.equal(loadViewportMode(storage), '2d');
  saveViewportMode('3d', storage);
  assert.equal(loadViewportMode(storage), '3d');

  assert.equal(filterSlashCommands('hello').length, 0);
  assert.ok(filterSlashCommands('/').length >= 5);
  assert.deepEqual(filterSlashCommands('/df').map((x) => x.cmd), ['/dfm']);
  assert.equal(filterSlashCommands('/dfm already expanded').length, 0);

  const traj = extractMeritTrajectory([
    { id: 'stage_1', label: 'Stage 1', attempts: [{ note: '评价函数 0.27037 → 0.02337' }] },
    { id: 'stage_2', label: 'Stage 2', attempts: [{ note: 'MF 0.02337 -> 0.01506' }] },
  ]);
  assert.ok(traj);
  assert.equal(traj.points.length, 2);
  assert.ok(traj.totalReductionPct > 94);
  assert.equal(extractMeritTrajectory([{ id: 's1', attempts: [{ note: 'no numbers' }] }]), null);

  assert.equal(summarizeStageStatusLocalized({ status: 'not_started', attempts: [] }, 'en').label, 'Pending');
  assert.equal(summarizeStageStatusLocalized({ status: 'not_started', attempts: [] }, 'zh').label, '未开始');

  // Strict EN/ZH i18n key parity check
  const zhKeys = Object.keys(TRANSLATIONS.zh).sort();
  const enKeys = Object.keys(TRANSLATIONS.en).sort();
  assert.deepEqual(enKeys, zhKeys, 'TRANSLATIONS.en and TRANSLATIONS.zh must have exact key parity');
});

test('3D cutaway caps have opposite outward normals, stop is depth-sorted, and mirror/stop-only systems render', () => {
  const layout = makeSampleLayout();
  const cut = buildOptical3DGeometry(layout, { mode: 'cutaway', segments: 16, radialSteps: 5 });
  const caps = cut.faces.filter((f) => f.kind === 'cutaway_cap');
  assert.equal(caps.length, 2);
  // At thetaStart=pi/2: outward normal is -e_theta = (0, +1, 0); at thetaEnd=2*pi: outward normal is +e_theta = (+1, 0, 0)
  assert.ok(Math.abs(caps[0].normal[0]) < 1e-6 && caps[0].normal[1] > 0.99, `Cap 0 normal expected (0,+1,0), got ${caps[0].normal}`);
  assert.ok(caps[1].normal[0] > 0.99 && Math.abs(caps[1].normal[1]) < 1e-6, `Cap 1 normal expected (+1,0,0), got ${caps[1].normal}`);

  // Stop diaphragm must emit depth-sorted face quads so adjacent lenses never occlude it improperly
  const stopFaces = cut.faces.filter((f) => f.kind === 'stop');
  assert.ok(stopFaces.length >= 16);

  // Mirror-only system (no glass elements) must render reflective substrate solid
  const mirrorOnly = {
    status: 'ready',
    units: 'mm',
    surfaces: [
      { index: 1, vertex_z: 0, is_stop: true, is_image: false, is_mirror: true, points: [[0, -10], [0.5, 0], [0, 10]] },
      { index: 2, vertex_z: -50, is_stop: false, is_image: true, points: [[-50, -3], [-50, 0], [-50, 3]] },
    ],
    elements: [],
  };
  const mGeo = buildOptical3DGeometry(mirrorOnly, { mode: 'cutaway' });
  assert.ok(mGeo);
  assert.ok(mGeo.faces.some((f) => f.tone === 'mirror'));
  assert.ok(mGeo.stopRing);
  assert.ok(mGeo.imagePlane);

  // Non-refractive stop-only system (pinhole camera) must still build valid bounds & stop geometry
  const stopOnly = {
    status: 'ready',
    units: 'mm',
    surfaces: [
      { index: 1, vertex_z: 0, is_stop: true, is_image: false, points: [[0, -2], [0, 0], [0, 2]] },
      { index: 2, vertex_z: 25, is_stop: false, is_image: true, points: [[25, -8], [25, 0], [25, 8]] },
    ],
    elements: [],
  };
  const sGeo = buildOptical3DGeometry(stopOnly, { mode: 'solid' });
  assert.ok(sGeo);
  assert.ok(sGeo.faces.some((f) => f.kind === 'stop'));
  assert.equal(sGeo.stopRing.index, 1);
  assert.equal(sGeo.imagePlane.index, 2);
});

test('paraxial telemetry validates surface types, sums split air gaps, handles immersion & normalized aperture types', () => {
  // Non-standard surface types (CoordinateBreak / Paraxial / DiffractionGrating) must bail out of paraxial EFL
  assert.equal(isCoaxialRefractiveSurfaceType('Standard'), true);
  assert.equal(isCoaxialRefractiveSurfaceType('SurfaceType.EvenAsphere'), true);
  assert.equal(isCoaxialRefractiveSurfaceType('CoordinateBreak'), false);
  assert.equal(isCoaxialRefractiveSurfaceType('Paraxial'), false);
  assert.equal(isCoaxialRefractiveSurfaceType('DiffractionGrating'), false);

  const cbModel = {
    units: 'mm',
    settings: { aperture_type: 'ImageSpaceFNum', aperture_value: 2.8 },
    surfaces: [
      { index: 0, type: 'Standard', radius: 'Infinity', thickness: 'Infinity', material: '', semi_diameter: 0 },
      { index: 1, type: 'Standard', radius: 30, thickness: 4, material: 'N-BK7', semi_diameter: 8 },
      { index: 2, type: 'CoordinateBreak', radius: 'Infinity', thickness: 10, material: '', semi_diameter: 8 },
      { index: 3, type: 'Standard', radius: 'Infinity', thickness: 0, material: '', semi_diameter: 8 },
    ],
  };
  const cbTel = computeOpticalTelemetry(cbModel);
  assert.equal(cbTel.paraxialEfl, null);
  assert.equal(cbTel.paraxialSkipReason, 'non_standard_surface');

  // Contiguous air gap split across an intervening Stop surface must sum cleanly (2.0 + 3.5 = 5.5 mm)
  const splitAirModel = {
    units: 'mm',
    settings: { aperture_type: 'Image Space F/#', aperture_value: 4.0 },
    surfaces: [
      { index: 0, type: 'Standard', radius: 'Infinity', thickness: 'Infinity', material: '', semi_diameter: 0 },
      { index: 1, type: 'Standard', radius: 25, thickness: 3.0, material: 'N-SK16', semi_diameter: 9 },
      { index: 2, type: 'Standard', radius: -100, thickness: 2.0, material: '', semi_diameter: 9 },
      { index: 3, type: 'Standard', radius: 'Infinity', thickness: 3.5, material: '', is_stop: true, semi_diameter: 5 },
      { index: 4, type: 'Standard', radius: -20, thickness: 1.5, material: 'N-F2', semi_diameter: 6 },
      { index: 5, type: 'Standard', radius: 40, thickness: 35.0, material: '', semi_diameter: 6 },
      { index: 6, type: 'Standard', radius: 'Infinity', thickness: 0, material: '', semi_diameter: 10 },
    ],
  };
  const splitTel = computeOpticalTelemetry(splitAirModel);
  assert.ok(Math.abs(splitTel.maxAirGap - 5.5) < 1e-6, `Expected combined air gap 5.5, got ${splitTel.maxAirGap}`);
  assert.equal(splitTel.workingFNumber, 4.0);
  assert.equal(splitTel.glassesUsed.length, 2);
  assert.ok(Number.isFinite(splitTel.glassesUsed[0].power));
  assert.ok(Number.isFinite(splitTel.petzvalSum));

  // Case-insensitive ImageSpaceFNum variant
  const fnumModel = structuredClone(splitAirModel);
  fnumModel.settings = { aperture_type: 'ImageSpaceFNum', aperture_value: 2.8 };
  assert.equal(computeOpticalTelemetry(fnumModel).workingFNumber, 2.8);

  // Water immersion image space: WATER after last lens must NOT be counted as a solid lens element,
  // and EFFL = -1 / (n_image * u_image)
  const immersionModel = {
    units: 'mm',
    settings: { aperture_type: 'ImageSpaceNA', aperture_value: 0.5 },
    surfaces: [
      { index: 0, type: 'Standard', radius: 'Infinity', thickness: 'Infinity', material: '', semi_diameter: 0 },
      { index: 1, type: 'Standard', radius: 20.0, thickness: 4.0, material: 'N-BK7', semi_diameter: 8 },
      { index: 2, type: 'Standard', radius: -20.0, thickness: 18.0, material: 'WATER', semi_diameter: 8 },
      { index: 3, type: 'Standard', radius: 'Infinity', thickness: 0, material: '', semi_diameter: 5 },
    ],
  };
  const immTel = computeOpticalTelemetry(immersionModel);
  assert.equal(immTel.elementCount, 1);
  assert.equal(immTel.imageImmersion, true);
  assert.ok(Math.abs(immTel.bfl - 18.0) < 1e-6);
  assert.equal(immTel.workingFNumber, 1.0);
  assert.ok(immTel.paraxialEfl > 20 && immTel.paraxialEfl < 40, `Unexpected immersion EFL: ${immTel.paraxialEfl}`);
});

test('simulated engine provenance, DFM scope surface parser, merit rise badge, and viewport-clamped drawer width', () => {
  // Simulated engine strings including Chinese demo banner
  assert.equal(isSimulatedEngine('SIMULATED Python 实光线追迹（演示，非 Zemax）'), true);
  assert.equal(isSimulatedEngine('simulated'), true);
  assert.equal(isSimulatedEngine('Zemax OpticStudio Native', true), true);
  assert.equal(isSimulatedEngine('Zemax OpticStudio Native', false), false);
  assert.equal(isSimulatedEngine('zos-api', false), false);

  // DFM scope surface extraction
  assert.equal(parseSurfaceFromScope('L1 (S1-S2)'), 1);
  assert.equal(parseSurfaceFromScope('Air S4-S5'), 4);
  assert.equal(parseSurfaceFromScope('L2', [{ label: 'L2', front_surface: 3 }]), 3);
  assert.equal(parseSurfaceFromScope('System'), null);

  // Merit delta must use Rise +X% and badge-fail when merit worsens (never double minus or green pass)
  const drop = formatMeritDelta(94.4, 'en');
  assert.equal(drop.badgeClass, 'badge-pass');
  assert.equal(drop.text, 'Drop −94.4%');
  const riseEn = formatMeritDelta(-18.5, 'en');
  assert.equal(riseEn.badgeClass, 'badge-fail');
  assert.equal(riseEn.text, 'Rise +18.5%');
  const riseZh = formatMeritDelta(-18.5, 'zh');
  assert.equal(riseZh.badgeClass, 'badge-fail');
  assert.equal(riseZh.text, '累计上升 +18.5%');
  const flat = formatMeritDelta(0, 'en');
  assert.equal(flat.badgeClass, 'badge-info');

  // Viewport clamping on narrow window keeps main stage >= 420px
  assert.equal(clampAgentWidth(700, 900), 480);
  assert.equal(clampAgentWidth(700, 1440), 700);
  assert.equal(clampAgentWidth(900, 1440), 720);
  assert.equal(clampAgentWidth(700, 600), MIN_AGENT_WIDTH);
});

test('cemented doublet exact ABCD group power, immersion boundaries, ambient indices & per-surface paraxial RAID breakdown', () => {
  // Classic Fraunhofer achromatic cemented doublet: L1 (N-BK7) cemented to L2 (N-F2) at S2
  const doublet = {
    units: 'mm',
    settings: { aperture_type: 'EPD', aperture_value: 20.0 },
    surfaces: [
      { index: 0, type: 'Standard', radius: 'Infinity', thickness: 'Infinity', material: '', semi_diameter: 0 },
      { index: 1, type: 'Standard', radius: 61.5, thickness: 4.5, material: 'N-BK7', semi_diameter: 12.0, is_stop: true },
      { index: 2, type: 'Standard', radius: -43.5, thickness: 2.0, material: 'N-F2', semi_diameter: 12.0 },
      { index: 3, type: 'Standard', radius: -128.0, thickness: 90.0, material: '', semi_diameter: 12.0 },
      { index: 4, type: 'Standard', radius: 'Infinity', thickness: 0, material: '', semi_diameter: 5.0 },
    ],
  };
  const tel = computeOpticalTelemetry(doublet);
  assert.ok(tel);
  assert.equal(tel.elementCount, 2);
  assert.equal(tel.cementedGroups.length, 1);
  assert.equal(tel.cementedGroups[0].label, 'G1');
  assert.deepEqual(tel.cementedGroups[0].surfaceRange, [1, 3]);
  assert.equal(tel.glassesUsed[0].isCemented, true);
  assert.equal(tel.glassesUsed[0].cementedBack, true);
  assert.equal(tel.glassesUsed[1].cementedFront, true);

  // Exact ABCD cemented group EFL must match system paraxial EFL to machine precision
  assert.ok(Math.abs(tel.cementedGroups[0].efl - tel.paraxialEfl) < 1e-6,
    `Expected cemented group EFL ${tel.cementedGroups[0].efl} to match system EFL ${tel.paraxialEfl}`);

  // Internal cemented boundary S2 must have true glass-glass power (n_F2 - n_BK7) / R2
  const s2Row = tel.paraxialSurfaces.find((r) => r.index === 2);
  assert.ok(s2Row);
  assert.equal(s2Row.isCemented, true);
  const expectedS2Phi = (1.62004 - 1.51680) / (-43.5);
  assert.ok(Math.abs(s2Row.surfacePower - expectedS2Phi) < 1e-9);
  assert.ok(Math.abs(tel.glassesUsed[0].backSurfacePower - expectedS2Phi) < 1e-9);

  // Element Petzval sum must equal exact surface Petzval sum with ZERO double counting
  const elemPetzval = tel.glassesUsed.reduce((acc, g) => acc + g.petzval, 0);
  const surfPetzval = tel.paraxialSurfaces.reduce((acc, r) => acc + r.petzval, 0);
  assert.ok(Math.abs(elemPetzval - surfPetzval) < 1e-10);
  assert.ok(Math.abs(tel.petzvalSum - surfPetzval) < 1e-10);

  // Marginal ray height y1 scaled to EPD/2 = 10.0 mm; incidence angle i1 = y1 / R1 rad
  const s1Row = tel.paraxialSurfaces.find((r) => r.index === 1);
  assert.equal(tel.paraxialRayScaled, true);
  assert.ok(Math.abs(s1Row.y - 10.0) < 1e-9);
  assert.ok(Math.abs(s1Row.incidenceRad - (10.0 / 61.5)) < 1e-9);
  assert.equal(s1Row.raidRisk, 'ok');

  // Water-immersion cemented doublet with a trailing dummy surface inside WATER must NOT count water as an element
  const immDoublet = {
    units: 'mm',
    settings: { aperture_type: 'EPD', aperture_value: 16.0 },
    surfaces: [
      { index: 0, type: 'Standard', radius: 'Infinity', thickness: 'Infinity', material: 'WATER', semi_diameter: 0 },
      { index: 1, type: 'Standard', radius: 22.0, thickness: 4.0, material: 'N-LAK9', semi_diameter: 9.0 },
      { index: 2, type: 'Standard', radius: -18.0, thickness: 2.0, material: 'N-SF11', semi_diameter: 9.0 },
      { index: 3, type: 'Standard', radius: -40.0, thickness: 5.0, material: 'WATER', semi_diameter: 9.0 },
      { index: 4, type: 'Standard', radius: 'Infinity', thickness: 12.0, material: 'WATER', semi_diameter: 7.0 },
      { index: 5, type: 'Standard', radius: 'Infinity', thickness: 0, material: '', semi_diameter: 5.0 },
    ],
  };
  const immTel = computeOpticalTelemetry(immDoublet);
  assert.equal(immTel.objectImmersion, true);
  assert.equal(immTel.imageImmersion, true);
  assert.equal(immTel.elementCount, 2);
  assert.equal(immTel.cementedGroups[0].nIn, 1.333);
  assert.equal(immTel.cementedGroups[0].nOut, 1.333);
  assert.ok(Math.abs(immTel.cementedGroups[0].efl - immTel.paraxialEfl) < 1e-6);

  // Steep surface incidence angle risk detection (RAID >= 45 deg -> 'high')
  const steepLens = {
    units: 'mm',
    settings: { aperture_type: 'EPD', aperture_value: 20.0 },
    surfaces: [
      { index: 0, type: 'Standard', radius: 'Infinity', thickness: 'Infinity', material: '', semi_diameter: 0 },
      { index: 1, type: 'Standard', radius: 11.0, thickness: 5.0, material: 'N-BK7', semi_diameter: 10.5 },
      { index: 2, type: 'Standard', radius: -11.0, thickness: 10.0, material: '', semi_diameter: 10.5 },
      { index: 3, type: 'Standard', radius: 'Infinity', thickness: 0, material: '', semi_diameter: 5.0 },
    ],
  };
  const steepTel = computeOpticalTelemetry(steepLens);
  assert.equal(steepTel.paraxialSurfaces[0].raidRisk, 'high');
  assert.ok(steepTel.maxIncidenceDeg > 45.0);
});

test('3D front/back dome surface separation and dynamic field-filtered beam envelope rings', () => {
  const layout = makeSampleLayout();
  const geo = buildOptical3DGeometry(layout, { mode: 'cutaway', segments: 12, radialSteps: 4 });
  const frontDomes = geo.faces.filter((f) => f.kind === 'dome' && f.surfaceIndex === 1);
  const backDomes = geo.faces.filter((f) => f.kind === 'dome' && f.surfaceIndex === 2);
  assert.ok(frontDomes.length > 0 && backDomes.length > 0, 'Front and back domes must carry distinct surfaceIndex values');
  assert.ok(backDomes.every((f) => f.frontIndex === 1 && f.backIndex === 2 && f.surfaceIndex === 2));

  const bundles = build3DRayBundles({
    rays: [
      {
        id: 'f1',
        field: { index: 1 },
        wave_index: 1,
        wavelength_um: 0.5876,
        px: 0,
        py: 1,
        termination: { kind: 'complete' },
        points: [
          { surface: 1, xyz: [0, 2, 0] },
          { surface: 2, xyz: [0, 1.5, 5] },
        ],
      },
      {
        id: 'f2',
        field: { index: 2 },
        wave_index: 1,
        wavelength_um: 0.5876,
        px: 0,
        py: 1,
        termination: { kind: 'complete' },
        points: [
          { surface: 1, xyz: [0, 8, 0] },
          { surface: 2, xyz: [0, 9, 5] },
        ],
      },
    ],
  });
  assert.equal(bundles.envelopeRings[0].radius, 8);
  const onlyF1 = compute3DEnvelopeRings(bundles.rays, new Set([2]));
  assert.equal(onlyF1.length, 2);
  assert.equal(onlyF1[0].radius, 2);
  assert.equal(onlyF1[1].radius, 1.5);
  assert.deepEqual(compute3DEnvelopeRings(bundles.rays, new Set([1, 2])), []);
});

test('quantitative A/B analysis comparison, localization, slash commands, markdown export, and deliverable AbortSignal', async () => {
  const makeAnalysisRes = (rev, rms1, rms2, mtf1, mtf2, dist) => ({
    result_id: `res-${rev}`,
    engine: 'SIMULATED',
    overall: rms2 <= 0.0714 ? 'PASS' : 'WARN',
    source: { model_revision: rev, configuration: 1 },
    settings: { fields: [1, 2], analyses: ['mtf', 'wavefront', 'spot', 'field_curvature'], mtf_min_at_30lp_mm: 0.3 },
    items: {
      wavefront: {
        status: 'success',
        fields: [
          { field_index: 1, grid: { rms_waves: rms1, strehl_estimate: Math.exp(-Math.pow(2 * Math.PI * rms1, 2)) } },
          { field_index: 2, grid: { rms_waves: rms2, strehl_estimate: Math.exp(-Math.pow(2 * Math.PI * rms2, 2)) } },
        ],
      },
      mtf: {
        status: 'success',
        curves: [
          { field_index: 1, x: [0, 30, 60], y: [1.0, mtf1, 0.2] },
          { field_index: 2, x: [0, 30, 60], y: [1.0, mtf2, 0.15] },
        ],
      },
      spot: {
        status: 'success',
        fields: [
          { field_index: 1, rms_radius_um: 4.0 },
          { field_index: 2, rms_radius_um: 8.5 },
        ],
      },
    },
    verdicts: [
      { analysis: 'mtf', verdict: 'PASS', evidence: { minimum: Math.min(mtf1, mtf2), threshold: 0.3 } },
      { analysis: 'wavefront', verdict: 'PASS', evidence: { rms_waves: Math.max(rms1, rms2), strehl_estimate: Math.exp(-Math.pow(2 * Math.PI * Math.max(rms1, rms2), 2)) } },
      { analysis: 'field_curvature', verdict: 'INFO', evidence: { maximum: dist } },
    ],
  });

  const resA = makeAnalysisRes(2, 0.08, 0.12, 0.45, 0.32, 2.4);
  const resB = makeAnalysisRes(4, 0.04, 0.06, 0.62, 0.54, 1.5);
  const comp = computeAnalysisComparison(resA, resB);
  assert.ok(comp);
  assert.equal(comp.summary.wavefrontRms.direction, 'improved');
  assert.ok(Math.abs(comp.summary.wavefrontRms.delta - (-0.06)) < 1e-9);
  assert.equal(comp.summary.strehl.direction, 'improved');
  assert.equal(comp.summary.mtf30.direction, 'improved');
  assert.equal(comp.summary.maxDistortion.direction, 'improved');
  assert.equal(comp.fields.length, 2);
  assert.equal(comp.fields[1].mtf30.direction, 'improved');

  assert.equal(computeAnalysisComparison(resB, resA).summary.mtf30.direction, 'regressed');
  assert.equal(localizeComparisonReason('分析引擎不同或未知', 'en'), 'Analysis engine differs or is unknown.');
  assert.match(formatComparisonAgentPrompt(resA, resB, comp, 'en'), /r2 to r4/);
  assert.match(formatComparisonAgentPrompt(resA, resB, comp, 'zh'), /r2 到 r4/);

  // New slash commands & markdown export helpers
  assert.deepEqual(filterSlashCommands('/comp').map((x) => x.cmd), ['/compare']);
  assert.deepEqual(filterSlashCommands('/par').map((x) => x.cmd), ['/paraxial']);
  const chatMd = formatConversationMarkdown(
    [{ role: 'user', content: 'Check DFM' }, { role: 'assistant', content: 'All clear.', tool_calls: [{ title: 'zemax_dfm', status: 'completed' }] }],
    { agentName: 'Codex', modelName: 'gpt-5', projectName: 'demo', locale: 'en' },
  );
  assert.match(chatMd, /OptiForge Agent Session/);
  assert.match(chatMd, /zemax_dfm/);

  const summaryMd = formatOpticalSummaryMarkdown({
    model: { name: 'Cooke', units: 'mm', surfaces: [{ index: 0 }, { index: 1 }, { index: 2 }] },
    telemetry: { elementCount: 1, paraxialEfl: 50, workingFNumber: 4.5, totalTrack: 55, bfl: 42, barrelAspectRatio: 0.9, petzvalSum: 0.01, maxIncidenceDeg: 18, glassesUsed: [], cementedGroups: [] },
    dfm: { status: 'success', summary: { pass: 5, warn: 1, critical: 0 } },
    projectName: 'demo',
    revision: 3,
    locale: 'en',
  });
  assert.match(summaryMd, /Cooke \(r3\)/);
  assert.match(summaryMd, /5 PASS · 1 WARN · 0 CRITICAL/);

  // Real AbortSignal propagation through workbench-api deliverable helpers
  const seenSignals = [];
  const api = createWorkbenchApi(async (path, options) => {
    seenSignals.push([path, options.signal]);
    if (options.signal?.aborted) {
      const err = new Error('Aborted');
      err.name = 'AbortError';
      throw err;
    }
    return {
      ok: true,
      status: 200,
      headers: { get: () => 'text/plain' },
      json: async () => ({ protocol_version: 2, files: [], projects: [], preview: {} }),
      text: async () => 'hello',
    };
  });
  const ac1 = new AbortController();
  await api.listDeliverables('p1', ac1.signal);
  await api.listDeliverableProjects(ac1.signal);
  await api.previewDeliverable('a.dxf', 'p1', ac1.signal);
  await api.readDeliverableContent('a.md', 'p1', ac1.signal);
  assert.equal(seenSignals.length, 4);
  assert.ok(seenSignals.every(([, sig]) => sig === ac1.signal));

  const ac2 = new AbortController();
  ac2.abort();
  await assert.rejects(
    () => api.readDeliverableContent('a.png', 'p1', ac2.signal),
    (err) => err?.name === 'AbortError',
  );

  // Verdict criteria & coverage warning EN/ZH localization (zero CJK leakage in EN, SIM vs NATIVE distinction)
  assert.equal(
    localizeVerdictCriteria({ analysis: 'field_curvature', criteria: '|畸变| %；原生 +Y 视场扫描' }, true, true),
    '|Distortion| %; simulated +Y field scan',
  );
  assert.equal(
    localizeVerdictCriteria({ analysis: 'field_curvature', criteria: '|畸变| %；原生 +Y 视场扫描' }, true, false),
    '|Distortion| %; native +Y field scan',
  );
  assert.equal(
    localizeVerdictCriteria({ analysis: 'field_curvature', criteria: '|畸变| %；原生 +Y 视场扫描' }, false, true),
    '|畸变| %；模拟 +Y 视场扫描',
  );
  assert.ok(!/[\u4e00-\u9fff]/.test(localizeVerdictCriteria({ analysis: 'mtf', criteria: '30 lp/mm 切向/弧矢' }, true, false)));
  assert.ok(!/[\u4e00-\u9fff]/.test(localizeVerdictCriteria({ analysis: 'wavefront', criteria: 'RMS ≤ 1/14 λ' }, true, false)));
  // Optiland English criteria localize cleanly into Chinese in ZH mode
  const zhWf = localizeVerdictCriteria({ analysis: 'wavefront', criteria: 'RMS <= 1/14 waves and Marechal Strehl >= 0.8' }, false, false);
  const zhSpot = localizeVerdictCriteria({ analysis: 'spot', criteria: 'Diagnostic spot vs Airy reference (not an acceptance gate)' }, false, false);
  const zhMtf = localizeVerdictCriteria({ analysis: 'mtf', criteria: '30 lp/mm T/S' }, false, false);
  assert.ok(/[\u4e00-\u9fff]/.test(zhWf) && !/Marechal/i.test(zhWf));
  assert.ok(/[\u4e00-\u9fff]/.test(zhSpot) && !/Diagnostic/i.test(zhSpot));
  assert.ok(/[\u4e00-\u9fff]/.test(zhMtf));
  assert.ok(!/[\u4e00-\u9fff]/.test(localizeCoverageWarning('仅覆盖所选视场', true)));
});

test('regression guards: isSimulatedEngine object defense, powerScaleToInverseMeters, history error localization & AbortError during JSON decode', async () => {
  // Defensive handling if a full analysis result object is passed to isSimulatedEngine
  assert.equal(isSimulatedEngine({ engine: 'SIMULATED Python 实光线追迹（演示，非 Zemax）' }), true);
  assert.equal(isSimulatedEngine({ engine: 'Zemax OpticStudio Native' }, false), false);
  assert.equal(isSimulatedEngine({ engine: 'Zemax OpticStudio Native' }, true), true);

  // Model length unit conversion to diopters (m^-1)
  assert.equal(powerScaleToInverseMeters('mm'), 1000);
  assert.equal(powerScaleToInverseMeters('cm'), 100);
  assert.equal(powerScaleToInverseMeters('m'), 1);
  assert.ok(Math.abs(powerScaleToInverseMeters('in') - (1000 / 25.4)) < 1e-9);

  // History controller error localization in EN must strip CJK
  assert.ok(!/[\u4e00-\u9fff]/.test(localizeHistoryError('记录已淘汰或不可用，请刷新分析历史', 'en')));
  assert.ok(!/[\u4e00-\u9fff]/.test(localizeHistoryError('无法读取分析记录', 'en')));
  assert.equal(localizeHistoryError('无法读取分析记录', 'zh'), '无法读取分析记录');

  // AbortError raised mid-response.json() must NOT be swallowed as a generic parse Error
  const ac = new AbortController();
  const api = createWorkbenchApi(async (_path, options) => ({
    ok: true,
    status: 200,
    headers: { get: () => 'application/json' },
    json: async () => {
      ac.abort();
      const err = new Error('Body aborted');
      err.name = 'AbortError';
      throw err;
    },
  }));
  await assert.rejects(
    () => api.listDeliverables('p1', ac.signal),
    (err) => err?.name === 'AbortError',
  );
});
