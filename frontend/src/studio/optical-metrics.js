/**
 * First-order paraxial optical telemetry, standard Schott/CDGM glass catalog lookup,
 * per-element power/Petzval/chromatic breakdown, engine provenance helper,
 * and Abbe Glass Map (nd vs Vd) ECharts builder.
 */

export const OPTICAL_GLASS_CATALOG = [
  // Schott Preferred & Classic
  { name: 'N-FK51A', nd: 1.48656, vd: 84.47, family: 'ed', catalog: 'SCHOTT', aliases: ['FK51A', 'FPL51'] },
  { name: 'N-PK52A', nd: 1.49700, vd: 81.61, family: 'ed', catalog: 'SCHOTT', aliases: ['PK52A', 'S-FPL51', 'H-FK61'] },
  { name: 'CAF2', nd: 1.43387, vd: 95.23, family: 'ed', catalog: 'CRYSTAL', aliases: ['FLUORITE', 'CA-F2'] },
  { name: 'SILICA', nd: 1.45846, vd: 67.82, family: 'crown', catalog: 'MISC', aliases: ['F_SILICA', 'FUSEDSILICA', 'JGS1', 'JGS2', 'QUARTZ', 'FS'] },
  { name: 'N-BK7', nd: 1.51680, vd: 64.17, family: 'crown', catalog: 'SCHOTT', aliases: ['BK7', 'H-K9L', 'K9', 'S-BSL7'] },
  { name: 'N-K5', nd: 1.52249, vd: 59.48, family: 'crown', catalog: 'SCHOTT', aliases: ['K5'] },
  { name: 'N-BAK4', nd: 1.56883, vd: 55.98, family: 'crown', catalog: 'SCHOTT', aliases: ['BAK4', 'H-BAK7'] },
  { name: 'N-SK16', nd: 1.62041, vd: 60.32, family: 'crown', catalog: 'SCHOTT', aliases: ['SK16', 'H-ZK9B', 'S-BSM16'] },
  { name: 'N-SK2', nd: 1.60738, vd: 56.65, family: 'crown', catalog: 'SCHOTT', aliases: ['SK2'] },
  { name: 'N-LAK9', nd: 1.69100, vd: 54.71, family: 'lacrown', catalog: 'SCHOTT', aliases: ['LAK9', 'H-LAK53A', 'H-LAK2A'] },
  { name: 'N-LAK22', nd: 1.65100, vd: 55.89, family: 'lacrown', catalog: 'SCHOTT', aliases: ['LAK22', 'H-LAK52'] },
  { name: 'N-LAK33A', nd: 1.75393, vd: 52.27, family: 'lacrown', catalog: 'SCHOTT', aliases: ['LAK33', 'H-ZLAF68N'] },
  { name: 'N-LAF2', nd: 1.74400, vd: 44.85, family: 'laflint', catalog: 'SCHOTT', aliases: ['LAF2', 'H-LAF2'] },
  { name: 'N-LAF21', nd: 1.78800, vd: 47.49, family: 'laflint', catalog: 'SCHOTT', aliases: ['LAF21', 'H-ZLAF50D', 'H-ZLAF50E'] },
  { name: 'N-LASF9', nd: 1.85025, vd: 32.17, family: 'laflint', catalog: 'SCHOTT', aliases: ['LASF9', 'H-ZLAF75A'] },
  { name: 'N-LASF44', nd: 1.80420, vd: 46.50, family: 'laflint', catalog: 'SCHOTT', aliases: ['LASF44', 'H-ZLAF55A'] },
  { name: 'N-F2', nd: 1.62004, vd: 36.37, family: 'flint', catalog: 'SCHOTT', aliases: ['F2', 'H-F4', 'S-TIM2'] },
  { name: 'N-SF2', nd: 1.64769, vd: 33.82, family: 'flint', catalog: 'SCHOTT', aliases: ['SF2', 'H-ZF2'] },
  { name: 'N-SF5', nd: 1.67270, vd: 32.25, family: 'flint', catalog: 'SCHOTT', aliases: ['SF5', 'H-ZF3'] },
  { name: 'N-SF6', nd: 1.80518, vd: 25.36, family: 'flint', catalog: 'SCHOTT', aliases: ['SF6', 'H-ZF52', 'H-ZF52A', 'S-TIH6'] },
  { name: 'N-SF11', nd: 1.78472, vd: 25.68, family: 'flint', catalog: 'SCHOTT', aliases: ['SF11', 'H-ZF4A', 'H-ZF13', 'S-TIH11'] },
  { name: 'N-SF66', nd: 1.92286, vd: 20.88, family: 'flint', catalog: 'SCHOTT', aliases: ['SF66', 'H-ZF88'] },
  // CDGM Direct Entries (distinct exact values when named directly)
  { name: 'H-K9L', nd: 1.51680, vd: 64.20, family: 'crown', catalog: 'CDGM', aliases: [] },
  { name: 'H-FK61', nd: 1.49700, vd: 81.61, family: 'ed', catalog: 'CDGM', aliases: [] },
  { name: 'H-LAK53A', nd: 1.72916, vd: 54.67, family: 'lacrown', catalog: 'CDGM', aliases: ['H-LAK53'] },
  { name: 'H-ZLAF50D', nd: 1.80400, vd: 46.58, family: 'laflint', catalog: 'CDGM', aliases: ['H-ZLAF50E'] },
  { name: 'H-ZF4A', nd: 1.72825, vd: 28.32, family: 'flint', catalog: 'CDGM', aliases: ['H-ZF4'] },
  { name: 'H-ZF52A', nd: 1.84666, vd: 23.78, family: 'flint', catalog: 'CDGM', aliases: ['H-ZF52'] },
  { name: 'H-ZF88', nd: 1.95250, vd: 20.36, family: 'flint', catalog: 'CDGM', aliases: [] },
  // Common Immersion Media (kept off glass chart scatter via isImmersion: true)
  { name: 'WATER', nd: 1.33300, vd: 55.79, family: 'ed', catalog: 'IMMERSION', isImmersion: true, aliases: ['H2O', 'SEAWATER', 'WATER_D'] },
  { name: 'IMMERSION_OIL', nd: 1.51500, vd: 43.00, family: 'crown', catalog: 'IMMERSION', isImmersion: true, aliases: ['OIL', 'CARGILLE', 'IMMOIL'] },
];

const GLASS_INDEX = new Map();
// Pass 1: Register all canonical catalog entries first so direct CDGM/Schott names win over aliases
for (const entry of OPTICAL_GLASS_CATALOG) {
  const key = entry.name.toUpperCase();
  if (!GLASS_INDEX.has(key)) GLASS_INDEX.set(key, entry);
}
// Pass 2: Register fallback aliases only when not already claimed by a canonical entry
for (const entry of OPTICAL_GLASS_CATALOG) {
  for (const alias of entry.aliases || []) {
    const aKey = alias.toUpperCase();
    if (!GLASS_INDEX.has(aKey)) GLASS_INDEX.set(aKey, entry);
  }
}

export function lookupOpticalGlass(materialName) {
  const raw = String(materialName || '').trim().toUpperCase();
  if (!raw || raw === 'AIR' || raw === 'MIRROR') return null;
  const cleaned = raw.includes(':') ? raw.split(':').at(-1).trim() : raw;
  return GLASS_INDEX.get(cleaned) || GLASS_INDEX.get(cleaned.replace(/\s+/g, '')) || null;
}

/**
 * Determine whether an analysis result or engine string originates from a simulated engine vs native Zemax.
 */
export function isSimulatedEngine(engine, demoMode = false) {
  if (demoMode === true) return true;
  const candidate = (engine && typeof engine === 'object') ? engine.engine : engine;
  const raw = String(candidate || '').trim();
  if (!raw) return false;
  return /simulat|演示|非\s*zemax|^sim\b|\(sim\)/i.test(raw);
}

/**
 * Resolve explicit engine badge metadata ('OPTILAND' | 'ZEMAX' | 'WORKFLOW' | 'SIM').
 */
export function resolveEngineBadge(engine, engineBackend = null, demoMode = false) {
  if (isSimulatedEngine(engine, demoMode)) {
    return { id: 'demo', label: 'SIM', longLabel: 'SIMULATED', tone: 'warn' };
  }
  const raw = (engine && typeof engine === 'object') ? engine.engine : engine;
  const norm = String(raw || engineBackend || '').trim().toLowerCase();
  if (!norm || norm.includes('optiland')) {
    return { id: 'optiland', label: 'OPTILAND', longLabel: 'OPTILAND', tone: 'pass' };
  }
  if (norm === 'workflow_only') {
    return { id: 'workflow_only', label: 'WORKFLOW', longLabel: 'WORKFLOW ONLY', tone: 'info' };
  }
  return { id: 'zemax', label: 'ZEMAX', longLabel: 'ZEMAX ZOS-API', tone: 'blue' };
}

/**
 * Conversion factor from inverse model length units (1 / units) to inverse meters (m^-1 / diopters).
 */
export function powerScaleToInverseMeters(units = 'mm') {
  const norm = String(units || 'mm').trim().toLowerCase();
  if (norm === 'm' || norm === 'meter' || norm === 'meters' || norm === 'metre' || norm === 'metres') return 1.0;
  if (norm === 'cm' || norm === 'centimeter' || norm === 'centimeters') return 100.0;
  if (norm === 'in' || norm === 'inch' || norm === 'inches') return 1000.0 / 25.4;
  return 1000.0;
}

/**
 * Extract the first surface index referenced in a DFM finding scope (e.g. "L1 (S1-S2)", "S4", "Air S2-S3").
 */
export function parseSurfaceFromScope(scope, dfmElements = []) {
  const raw = String(scope || '').trim();
  if (!raw) return null;
  const surfMatch = raw.match(/\bS(\d+)\b/i);
  if (surfMatch) return Number(surfMatch[1]);
  const elemMatch = raw.match(/\b(L\d+)\b/i);
  if (elemMatch && Array.isArray(dfmElements)) {
    const found = dfmElements.find((el) => String(el.label || '').toUpperCase() === elemMatch[1].toUpperCase());
    if (found && Number.isInteger(found.front_surface)) return found.front_surface;
  }
  return null;
}

const COAXIAL_REFRACTIVE_TYPES = new Set([
  '',
  'standard',
  'evenasphere',
  'oddasphere',
  'extendedasphere',
  'qtypeasphere',
  'asphere',
  'conic',
]);

export function isCoaxialRefractiveSurfaceType(surfaceType) {
  const raw = String(surfaceType ?? '').trim();
  const tail = raw.includes('.') ? raw.split('.').at(-1) : raw;
  const norm = tail.toLowerCase().replace(/[^a-z0-9]/g, '');
  return COAXIAL_REFRACTIVE_TYPES.has(norm);
}

function toFinite(value) {
  if (value === null || value === undefined || value === '') return null;
  if (typeof value === 'string') {
    const low = value.trim().toLowerCase();
    if (low === 'infinity' || low === '+infinity' || low === 'inf') return Infinity;
    if (low === '-infinity' || low === '-inf') return -Infinity;
  }
  const n = Number(value);
  return Number.isNaN(n) ? null : n;
}

function resolveMedium(mat) {
  const raw = String(mat || '').trim();
  const up = raw.toUpperCase();
  if (!up || up === 'AIR') {
    return { raw: 'AIR', nd: 1.0, vd: null, known: true, isAir: true, isMirror: false, isImmersion: false, glass: null };
  }
  if (up === 'MIRROR') {
    return { raw: 'MIRROR', nd: null, vd: null, known: false, isAir: false, isMirror: true, isImmersion: false, glass: null };
  }
  const g = lookupOpticalGlass(raw);
  if (g) {
    return {
      raw,
      nd: g.nd,
      vd: g.vd,
      known: true,
      isAir: false,
      isMirror: false,
      isImmersion: Boolean(g.isImmersion),
      glass: g,
    };
  }
  return { raw, nd: null, vd: null, known: false, isAir: false, isMirror: false, isImmersion: false, glass: null };
}

function classifyLensShape(c1, c2, power) {
  if (Math.abs(c1) < 1e-6 && Math.abs(c2) < 1e-6) return 'Plano';
  if (Math.abs(c1) < 1e-6 || Math.abs(c2) < 1e-6) return power >= 0 ? 'Plano-Convex' : 'Plano-Concave';
  if (c1 > 0 && c2 < 0) return 'Biconvex';
  if (c1 < 0 && c2 > 0) return 'Biconcave';
  return power >= 0 ? 'Pos. Meniscus' : 'Neg. Meniscus';
}

function surfaceCurvature(surface) {
  const r = toFinite(surface?.radius);
  return (r != null && Number.isFinite(r) && r !== 0) ? 1.0 / r : 0.0;
}

/**
 * Compute exact Gullstrand ABCD thick-group power and Petzval sum across contiguous surfaces [startIdx..endIdx]
 * using true boundary refractive indices (nIn before startIdx, media inside, nOut after endIdx).
 */
function computeGroupAbcd(surfaces, mediaAfter, startIdx, endIdx) {
  const nIn = mediaAfter[startIdx - 1]?.nd;
  const nOut = mediaAfter[endIdx]?.nd;
  if (nIn == null || nOut == null) return null;

  let m11 = 1.0, m12 = 0.0, m21 = 0.0, m22 = 1.0;
  let nCur = nIn;
  let petzval = 0.0;

  for (let idx = startIdx; idx <= endIdx; idx++) {
    const s = surfaces[idx];
    if (!isCoaxialRefractiveSurfaceType(s?.type)) return null;
    const med = mediaAfter[idx];
    if (!med || med.isMirror || med.nd == null) return null;
    const nNext = idx === endIdx ? nOut : med.nd;
    const c = surfaceCurvature(s);
    const phi = (nNext - nCur) * c;

    // Refraction matrix [[1, 0], [-phi, 1]] * M
    const r21 = -phi * m11 + m21;
    const r22 = -phi * m12 + m22;
    m21 = r21;
    m22 = r22;

    petzval += ((nNext - nCur) / (nCur * nNext)) * c;

    if (idx < endIdx) {
      const d = toFinite(s.thickness);
      if (d == null || !Number.isFinite(d)) return null;
      const t = d / nNext;
      // Transfer matrix [[1, d/n], [0, 1]] * M
      m11 = m11 + t * m21;
      m12 = m12 + t * m22;
    }
    nCur = nNext;
  }

  const power = -m21;
  return {
    power,
    efl: Math.abs(power) > 1e-7 ? 1.0 / power : null,
    petzval,
    nIn,
    nOut,
  };
}

/**
 * Compute read-only first-order optical, cemented-group, per-surface paraxial, and mechanical envelope telemetry
 * directly from a model snapshot.
 */
export function computeOpticalTelemetry(model, dfm = null) {
  if (!model || !Array.isArray(model.surfaces) || model.surfaces.length < 3) {
    return null;
  }

  const surfaces = model.surfaces;
  const units = model.units || 'mm';
  const lastPhysicalIdx = surfaces.length - 2;
  const mediaAfter = surfaces.map((s) => resolveMedium(s?.material));

  let totalTrack = 0;
  let maxSemi = 0;
  let elementCount = 0;
  let maxAirGap = 0;
  let firstGlassIdx = -1;
  let lastGlassBackIdx = -1;
  const glassesUsed = [];

  const zPositions = new Map();
  let curZ = 0;
  for (let i = 1; i < surfaces.length; i++) {
    const s = surfaces[i];
    zPositions.set(s.index, curZ);
    const sd = toFinite(s.semi_diameter);
    if (i < surfaces.length - 1 && sd != null && Number.isFinite(sd) && sd > maxSemi) {
      maxSemi = sd;
    }
    const thick = toFinite(s.thickness);
    if (i < surfaces.length - 1 && thick != null && Number.isFinite(thick)) {
      totalTrack += thick;
      curZ += thick;
    }
  }

  // Detect true terminal object-space & image-space immersion (contiguous immersion fluid from S0 or before IMA),
  // never misclassifying internal cemented glass-glass boundaries or internal fluid lenses.
  let leadingImmersionEnd = -1;
  for (let i = 0; i <= lastPhysicalIdx; i++) {
    if (mediaAfter[i].isImmersion) leadingImmersionEnd = i;
    else break;
  }
  const objectImmersion = leadingImmersionEnd >= 0;

  let trailingImmersionStart = surfaces.length - 1;
  for (let i = lastPhysicalIdx; i >= 1; i--) {
    if (mediaAfter[i].isImmersion) trailingImmersionStart = i;
    else break;
  }
  const imageImmersion = trailingImmersionStart <= lastPhysicalIdx;

  let seenGlass = false;
  let pendingAirGap = 0;
  let inAirBetweenElements = false;

  for (let i = 1; i <= lastPhysicalIdx; i++) {
    const s = surfaces[i];
    const med = mediaAfter[i];
    const mat = String(s.material || '').trim();
    const thick = toFinite(s.thickness);
    const isTerminalImmersion = i <= leadingImmersionEnd || i >= trailingImmersionStart;

    if (!med.isAir && !med.isMirror && !isTerminalImmersion) {
      if (inAirBetweenElements && pendingAirGap > 0) {
        maxAirGap = Math.max(maxAirGap, pendingAirGap);
      }
      pendingAirGap = 0;
      inAirBetweenElements = false;
      seenGlass = true;
      elementCount += 1;
      if (firstGlassIdx < 0) firstGlassIdx = i;
      lastGlassBackIdx = i + 1;

      const g = med.glass;
      const backSurf = surfaces[i + 1];
      const r1 = toFinite(s.radius);
      const r2 = toFinite(backSurf?.radius);
      const d = thick != null && Number.isFinite(thick) ? thick : 0.0;

      glassesUsed.push({
        label: `L${elementCount}`,
        surfacePos: i,
        backSurfacePos: i + 1,
        surfaceIndex: s.index,
        backSurfaceIndex: backSurf?.index ?? s.index + 1,
        material: mat,
        nd: g?.nd ?? null,
        vd: g?.vd ?? null,
        family: g?.family ?? 'custom',
        catalog: g?.catalog ?? 'CUSTOM',
        known: Boolean(g),
        ct: d,
        r1,
        r2,
        semiDiameter: toFinite(s.semi_diameter),
        nBefore: mediaAfter[i - 1]?.nd ?? null,
        nAfter: mediaAfter[i + 1]?.nd ?? null,
        isCemented: false,
        cementedFront: false,
        cementedBack: false,
        cementedGroup: null,
        frontSurfacePower: null,
        backSurfacePower: null,
        power: null,
        elementEfl: null,
        groupPower: null,
        groupEfl: null,
        petzval: null,
        chromatic: null,
        shape: null,
      });
    } else if (seenGlass && i < lastPhysicalIdx && !isTerminalImmersion) {
      // Accumulate contiguous air spaces across Stop / Dummy / Air surfaces between glass elements
      if (thick != null && Number.isFinite(thick) && thick >= 0) {
        pendingAirGap += thick;
        inAirBetweenElements = true;
      }
    }
  }

  // Group contiguous cemented elements (where L_k.backSurfacePos === L_{k+1}.surfacePos) and compute
  // boundary-exact surface powers, non-double-counted element powers/Petzval, and exact ABCD cemented-group powers.
  const cementedGroups = [];
  let groupSeq = 0;
  for (let idx = 0; idx < glassesUsed.length;) {
    let end = idx;
    while (
      end + 1 < glassesUsed.length
      && glassesUsed[end].backSurfacePos === glassesUsed[end + 1].surfacePos
    ) {
      end += 1;
    }
    const members = glassesUsed.slice(idx, end + 1);
    const isCementedGrp = members.length > 1;
    const startPos = members[0].surfacePos;
    const endPos = members.at(-1).backSurfacePos;
    const grpAbcd = computeGroupAbcd(surfaces, mediaAfter, startPos, endPos);

    let groupLabel = null;
    if (isCementedGrp) {
      groupSeq += 1;
      groupLabel = `G${groupSeq}`;
      cementedGroups.push({
        label: groupLabel,
        elements: members.map((m) => m.label),
        surfaceRange: [members[0].surfaceIndex, members.at(-1).backSurfaceIndex],
        materials: members.map((m) => m.material),
        nIn: grpAbcd?.nIn ?? mediaAfter[startPos - 1]?.nd ?? null,
        nOut: grpAbcd?.nOut ?? mediaAfter[endPos]?.nd ?? null,
        power: grpAbcd?.power ?? null,
        efl: grpAbcd?.efl ?? null,
        petzval: grpAbcd?.petzval ?? null,
      });
    }

    for (let k = 0; k < members.length; k++) {
      const el = members[k];
      const cementedFront = isCementedGrp && k > 0;
      const cementedBack = isCementedGrp && k < members.length - 1;
      el.isCemented = isCementedGrp;
      el.cementedFront = cementedFront;
      el.cementedBack = cementedBack;
      el.cementedGroup = groupLabel;
      el.groupPower = grpAbcd?.power ?? null;
      el.groupEfl = grpAbcd?.efl ?? null;

      const sFront = surfaces[el.surfacePos];
      const sBack = surfaces[el.backSurfacePos];
      const c1 = surfaceCurvature(sFront);
      const c2 = surfaceCurvature(sBack);
      const n = el.nd;
      const nPrev = mediaAfter[el.surfacePos - 1]?.nd ?? null;
      const nNext = mediaAfter[el.backSurfacePos]?.nd ?? null;

      if (n != null && isCoaxialRefractiveSurfaceType(sFront?.type) && isCoaxialRefractiveSurfaceType(sBack?.type)) {
        if (nPrev != null) el.frontSurfacePower = (n - nPrev) * c1;
        if (nNext != null) el.backSurfacePower = (nNext - n) * c2;

        // Exact ambient indices on exposed faces; virtual air boundary on internal cemented interfaces
        // prevents double-counting (n2 - n1)*c_cemented across adjacent glasses while keeping Petzval exact.
        const nEffIn = cementedFront ? 1.0 : nPrev;
        const nEffOut = cementedBack ? 1.0 : nNext;
        if (nEffIn != null && nEffOut != null) {
          const phi1 = (n - nEffIn) * c1;
          const phi2 = (nEffOut - n) * c2;
          const phi = phi1 + phi2 - (el.ct / n) * phi1 * phi2;
          el.power = phi;
          el.elementEfl = Math.abs(phi) > 1e-7 ? 1.0 / phi : null;
          el.petzval = ((n - nEffIn) / (nEffIn * n)) * c1 + ((nEffOut - n) / (n * nEffOut)) * c2;
          el.chromatic = el.vd && el.vd > 0 ? phi / el.vd : null;
          el.shape = classifyLensShape(c1, c2, phi);
        }
      }
    }
    idx = end + 1;
  }

  const barrelLength = (firstGlassIdx > 0 && lastGlassBackIdx > firstGlassIdx)
    ? (zPositions.get(surfaces[lastGlassBackIdx].index) ?? 0) - (zPositions.get(surfaces[firstGlassIdx].index) ?? 0)
    : null;
  const bfl = lastGlassBackIdx > 0 && lastGlassBackIdx <= surfaces.length - 1
    ? (zPositions.get(surfaces.at(-1).index) ?? 0) - (zPositions.get(surfaces[lastGlassBackIdx].index) ?? 0)
    : null;
  const maxDiameter = maxSemi > 0 ? maxSemi * 2 : null;
  const barrelAspectRatio = (barrelLength != null && maxDiameter && maxDiameter > 0)
    ? barrelLength / maxDiameter
    : null;

  // Deterministic per-surface paraxial marginal ray trace (unit height y=1, u=0 at S1)
  let paraxialEfl = null;
  let workingFNumber = null;
  let entrancePupilRadius = null;
  let paraxialRayScaled = false;
  let paraxialSkipReason = null;
  let allKnown = elementCount > 0;
  let y = 1.0;
  let u = 0.0;
  let nBefore = 1.0;
  const rawParaxial = [];

  if (!allKnown) {
    paraxialSkipReason = 'no_refractive_elements';
  } else if (mediaAfter[0].isMirror) {
    allKnown = false;
    paraxialSkipReason = 'mirror_surface';
  } else if (!mediaAfter[0].known) {
    allKnown = false;
    paraxialSkipReason = 'unknown_object_medium';
  } else {
    nBefore = mediaAfter[0].nd;
  }

  if (allKnown) {
    for (let i = 1; i <= lastPhysicalIdx; i++) {
      const s = surfaces[i];
      if (!isCoaxialRefractiveSurfaceType(s.type)) {
        allKnown = false;
        paraxialSkipReason = 'non_standard_surface';
        break;
      }
      const med = mediaAfter[i];
      if (med.isMirror) {
        allKnown = false;
        paraxialSkipReason = 'mirror_surface';
        break;
      }
      if (!med.known || med.nd == null) {
        allKnown = false;
        paraxialSkipReason = 'unknown_glass';
        break;
      }
      const nAfter = med.nd;
      const r = toFinite(s.radius);
      const c = (r != null && Number.isFinite(r) && r !== 0) ? 1.0 / r : 0.0;
      const thick = toFinite(s.thickness);
      if (thick == null || !Number.isFinite(thick)) {
        allKnown = false;
        paraxialSkipReason = 'non_finite_thickness';
        break;
      }
      const uBefore = u;
      const incidenceUnit = uBefore + y * c;
      const surfacePower = (nAfter - nBefore) * c;
      const surfacePetzval = ((nAfter - nBefore) / (nBefore * nAfter)) * c;
      const uAfter = (nBefore * uBefore - y * surfacePower) / nAfter;
      const prevMed = mediaAfter[i - 1];
      const isCemented = !prevMed.isAir && !prevMed.isMirror && !prevMed.isImmersion
        && !med.isAir && !med.isMirror && !med.isImmersion;

      rawParaxial.push({
        index: s.index,
        comment: s.comment || '',
        material: med.raw,
        isStop: Boolean(s.is_stop),
        isImage: false,
        isCemented,
        nBefore,
        nAfter,
        radius: r,
        curvature: c,
        thickness: thick,
        yUnit: y,
        uBeforeUnit: uBefore,
        uAfterUnit: uAfter,
        incidenceUnit,
        surfacePower,
        petzval: surfacePetzval,
      });

      u = uAfter;
      y += thick * uAfter;
      nBefore = nAfter;
    }

    // Append Image plane intercept row
    if (allKnown) {
      const ima = surfaces.at(-1);
      rawParaxial.push({
        index: ima.index,
        comment: ima.comment || 'IMAGE',
        material: mediaAfter[lastPhysicalIdx]?.raw || 'AIR',
        isStop: Boolean(ima.is_stop),
        isImage: true,
        isCemented: false,
        nBefore,
        nAfter: nBefore,
        radius: toFinite(ima.radius),
        curvature: surfaceCurvature(ima),
        thickness: 0,
        yUnit: y,
        uBeforeUnit: u,
        uAfterUnit: u,
        incidenceUnit: u + y * surfaceCurvature(ima),
        surfacePower: 0,
        petzval: 0,
      });
    }
  }

  const nImage = nBefore;
  const reducedSlope = nImage * u;
  if (allKnown && Math.abs(reducedSlope) > 1e-7 && Number.isFinite(reducedSlope)) {
    // Zemax EFFL = 1 / Phi = -y1 / (n_image * u_image)
    paraxialEfl = -1.0 / reducedSlope;
    const apRaw = String(model.settings?.aperture_type || '');
    const apNorm = apRaw.toLowerCase().replace(/[^a-z0-9]/g, '');
    const apVal = toFinite(model.settings?.aperture_value);
    if (apVal && apVal > 0) {
      if (apNorm.includes('epd') || apNorm.includes('pupil')) {
        workingFNumber = Math.abs(paraxialEfl) / apVal;
        entrancePupilRadius = apVal * 0.5;
      } else if (/f\s*\/?\s*#|f[\s._-]*(?:num|no|number)/i.test(apRaw) || apNorm.includes('fnum') || apNorm.includes('fno') || apNorm.includes('fnumber')) {
        workingFNumber = apVal;
        entrancePupilRadius = Math.abs(paraxialEfl) / (2.0 * apVal);
      } else if (apNorm === 'na' || apNorm.includes('imagespacena') || apNorm.includes('numericalaperture')) {
        workingFNumber = 1.0 / (2.0 * apVal);
        entrancePupilRadius = Math.abs(paraxialEfl) * apVal;
      }
    }
  }

  paraxialRayScaled = entrancePupilRadius != null && Number.isFinite(entrancePupilRadius) && entrancePupilRadius > 0;
  const rayScale = paraxialRayScaled ? entrancePupilRadius : 1.0;

  const paraxialSurfaces = allKnown
    ? rawParaxial.map((row) => {
      const yScaled = row.yUnit * rayScale;
      const uBefore = row.uBeforeUnit * rayScale;
      const uAfter = row.uAfterUnit * rayScale;
      const incidenceRad = row.incidenceUnit * rayScale;
      const incidenceDeg = (incidenceRad * 180.0) / Math.PI;
      const absDeg = Math.abs(incidenceDeg);
      const isRefracting = !row.isImage && Math.abs(row.nAfter - row.nBefore) > 1e-6;
      const raidRisk = !isRefracting
        ? 'none'
        : !paraxialRayScaled
          ? 'unscaled'
          : absDeg >= 45.0
            ? 'high'
            : absDeg >= 30.0
              ? 'warn'
              : 'ok';
      return {
        index: row.index,
        comment: row.comment,
        material: row.material,
        isStop: row.isStop,
        isImage: row.isImage,
        isCemented: row.isCemented,
        nBefore: row.nBefore,
        nAfter: row.nAfter,
        radius: row.radius,
        curvature: row.curvature,
        thickness: row.thickness,
        y: yScaled,
        uBefore,
        uAfter,
        incidenceRad,
        incidenceDeg,
        surfacePower: row.surfacePower,
        petzval: row.petzval,
        raidRisk,
      };
    })
    : [];

  const maxIncidenceDeg = paraxialRayScaled && paraxialSurfaces.length
    ? paraxialSurfaces
      .filter((row) => !row.isImage && Math.abs(row.nAfter - row.nBefore) > 1e-6)
      .reduce((acc, row) => Math.max(acc, Math.abs(row.incidenceDeg)), 0)
    : null;

  // Aggregate first-order Petzval (exact surface sum when paraxial succeeds, else element sum) & chromatic power sum
  const knownElements = glassesUsed.filter((g) => g.power != null);
  const petzvalSum = paraxialSurfaces.length
    ? paraxialSurfaces.reduce((acc, row) => acc + (row.petzval || 0), 0)
    : (knownElements.length ? knownElements.reduce((acc, g) => acc + (g.petzval || 0), 0) : null);
  const chromaticSum = knownElements.length
    ? knownElements.reduce((acc, g) => acc + (g.chromatic || 0), 0)
    : null;

  // Per-surface DFM map for LDE & Inspector badges
  const surfaceDfmMap = new Map();
  if (dfm?.status === 'success') {
    for (const el of dfm.elements || []) {
      surfaceDfmMap.set(el.front_surface, el);
    }
  }

  return {
    units,
    totalTrack: Number.isFinite(totalTrack) ? totalTrack : null,
    barrelLength: barrelLength != null && Number.isFinite(barrelLength) ? barrelLength : null,
    bfl: bfl != null && Number.isFinite(bfl) ? bfl : null,
    maxDiameter,
    barrelAspectRatio,
    elementCount,
    maxAirGap: maxAirGap > 0 ? maxAirGap : null,
    paraxialEfl,
    workingFNumber,
    entrancePupilRadius,
    paraxialRayScaled,
    maxIncidenceDeg,
    paraxialSkipReason,
    paraxialSurfaces,
    cementedGroups,
    objectImmersion,
    imageImmersion,
    petzvalSum,
    chromaticSum,
    glassesUsed,
    surfaceDfmMap,
  };
}

/**
 * Build a precision Zeiss/Schott-style Abbe Glass Map (nd vs reversed Vd) ECharts option.
 */
export function buildGlassMapOption(glassesUsed = [], { isDark = false, locale = 'zh' } = {}) {
  const isEn = locale === 'en';
  const monoFont = '"JetBrains Mono", "Cascadia Mono", "Consolas", ui-monospace, monospace';
  const textCol = isDark ? '#dbe2ea' : '#14171a';
  const mutedCol = isDark ? '#8b949e' : '#64748b';
  const axisCol = isDark ? 'rgba(241, 244, 248, 0.28)' : 'rgba(15, 23, 42, 0.28)';
  const gridCol = isDark ? 'rgba(241, 244, 248, 0.08)' : 'rgba(15, 23, 42, 0.07)';
  const tooltipBg = isDark ? 'rgba(20, 23, 27, 0.96)' : 'rgba(255, 255, 255, 0.97)';
  const tooltipBorder = isDark ? 'rgba(255, 255, 255, 0.14)' : 'rgba(15, 23, 42, 0.14)';

  const familyColors = isDark
    ? { ed: '#4dc3ae', crown: '#6da1f5', lacrown: '#b29df0', laflint: '#d8be7e', flint: '#e49b66' }
    : { ed: '#167262', crown: '#255290', lacrown: '#64488b', laflint: '#8a6822', flint: '#b8532a' };

  const catalogPts = OPTICAL_GLASS_CATALOG
    .filter((g) => !g.isImmersion)
    .map((g) => ({
      value: [g.vd, g.nd],
      name: g.name,
      catalog: g.catalog,
      family: g.family,
      itemStyle: { color: familyColors[g.family] || mutedCol, opacity: 0.36 },
    }));

  // Group elements sharing the same glass coordinates so labels never collide (e.g. "L1, L3 · N-SK16")
  const activeGrouped = new Map();
  for (const g of glassesUsed || []) {
    if (!g.known || !Number.isFinite(g.nd) || !Number.isFinite(g.vd)) continue;
    const key = `${g.material.toUpperCase()}:${g.vd.toFixed(2)}:${g.nd.toFixed(4)}`;
    if (!activeGrouped.has(key)) {
      activeGrouped.set(key, { ...g, labels: [g.label], surfaceIndices: [g.surfaceIndex] });
    } else {
      activeGrouped.get(key).labels.push(g.label);
      activeGrouped.get(key).surfaceIndices.push(g.surfaceIndex);
    }
  }
  const activePts = [...activeGrouped.values()].map((g) => {
    const prefix = g.labels.join(', ');
    return {
      value: [g.vd, g.nd],
      name: `${prefix} · ${g.material}`,
      labelText: `${prefix} · ${g.material}`,
      surfaceIndex: g.surfaceIndex,
      surfaceIndices: g.surfaceIndices,
      family: g.family,
      catalog: g.catalog,
      itemStyle: {
        color: familyColors[g.family] || textCol,
        borderColor: isDark ? '#0b0c0e' : '#ffffff',
        borderWidth: 2,
      },
    };
  });

  return {
    animationDuration: 260,
    tooltip: {
      trigger: 'item',
      backgroundColor: tooltipBg,
      borderColor: tooltipBorder,
      borderWidth: 1,
      padding: [6, 10],
      textStyle: { color: textCol, fontSize: 11, fontFamily: monoFont },
      formatter: (p) => {
        const [vd, nd] = p.value || [];
        const sub = p.data?.catalog ? ` (${p.data.catalog})` : '';
        const clickHint = Number.isInteger(p.data?.surfaceIndex)
          ? `<br/><span style="opacity:0.7">${isEn ? 'Click to inspect in Layout' : '点击跳转至光路视图'}</span>`
          : '';
        return `<strong>${p.name}</strong>${sub}<br/>nd = ${Number(nd).toFixed(4)} · Vd = ${Number(vd).toFixed(2)}${clickHint}`;
      },
    },
    grid: { left: 56, right: 26, top: 24, bottom: 52 },
    xAxis: {
      type: 'value',
      inverse: true, // Standard Abbe diagram: high Vd (Crown/ED) on left -> low Vd (Flint) on right
      min: 18,
      max: 98,
      name: isEn ? 'Abbe Number Vd (Crown ← | → Flint)' : '阿贝数 Vd（冕牌 ← | → 火石）',
      nameLocation: 'middle',
      nameGap: 28,
      nameTextStyle: { color: mutedCol, fontSize: 11, fontFamily: monoFont },
      axisLine: { show: true, onZero: false, lineStyle: { color: axisCol } },
      axisTick: { show: true, lineStyle: { color: axisCol } },
      splitLine: { show: true, lineStyle: { color: gridCol } },
      axisLabel: { color: mutedCol, fontSize: 10.5, fontFamily: monoFont },
    },
    yAxis: {
      type: 'value',
      min: 1.42,
      max: 2.00,
      name: isEn ? 'Refractive Index nd' : '折射率 nd',
      nameLocation: 'middle',
      nameGap: 40,
      nameTextStyle: { color: mutedCol, fontSize: 11, fontFamily: monoFont },
      axisLine: { show: true, onZero: false, lineStyle: { color: axisCol } },
      axisTick: { show: true, lineStyle: { color: axisCol } },
      splitLine: { show: true, lineStyle: { color: gridCol } },
      axisLabel: { color: mutedCol, fontSize: 10.5, fontFamily: monoFont },
    },
    series: [
      {
        name: isEn ? 'Preferred Catalog (Schott / CDGM)' : '优选玻璃参考库 (Schott / CDGM)',
        type: 'scatter',
        symbolSize: 7,
        data: catalogPts,
        markLine: {
          symbol: 'none',
          silent: true,
          lineStyle: { color: axisCol, type: [4, 4], width: 1 },
          label: { color: mutedCol, fontSize: 10, fontFamily: monoFont, formatter: 'Vd = 50' },
          data: [{ xAxis: 50 }],
        },
      },
      {
        name: isEn ? 'Active Lens Elements' : '当前镜头玻璃',
        type: 'scatter',
        symbolSize: 13,
        z: 10,
        cursor: 'pointer',
        data: activePts,
        label: {
          show: true,
          position: 'top',
          distance: 6,
          formatter: (p) => p.data?.labelText || p.name,
          color: textCol,
          fontSize: 10.5,
          fontWeight: 600,
          fontFamily: monoFont,
          backgroundColor: isDark ? 'rgba(17,19,22,0.78)' : 'rgba(255,255,255,0.86)',
          padding: [2, 5],
          borderRadius: 4,
        },
      },
    ],
  };
}
