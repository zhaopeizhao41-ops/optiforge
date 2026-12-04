/**
 * Transparent ASCII rasterizer for OptiForge Studio ported from stackedlol/ascii-sharks.
 * Adapted for transparent light/dark optical-bench integration inspired by OGHong/dsh-ascii-sharks.
 * Copyright (c) 2026 drewdi (MIT License)
 */
import { clamp, hash3, smoothstep } from './math.js';
import { SHARK_NODES } from './world.js';

const ALPHA_LEVELS = 6;
const FISH_ALPHAS = [0.28, 0.42, 0.58, 0.74, 0.9];
const WAKE_IDX = 4;

const PAPER = [250, 250, 251];
const INK = [42, 52, 65];

const PALETTES = {
  light: {
    fish: [42, 52, 65],
    wake: [59, 130, 246],
    wakeAlpha: 0.35,
    heatHot: [59, 130, 246],
    heatCool: [100, 116, 139],
    glyphLit: '#2a3441',
    glyphShadow: '#1e293b',
    eye: '#fafafb',
    fleck: '#fafafb',
    spot: '#fafafb',
    mouth: '#fafafb',
    accents: [],
    tone: (level, tr, tg, tb) => {
      const k = clamp(level / 255, 0, 1);
      const ch = (i, t) =>
        Math.max(0, Math.min(PAPER[i], Math.round((INK[i] + (PAPER[i] - INK[i]) * k) * (1 + (t - 1) * 0.5))));
      return `rgb(${ch(0, tr)},${ch(1, tg)},${ch(2, tb)})`;
    },
    line: 'rgba(42,52,65,0.65)',
  },
  dark: {
    fish: [216, 228, 242],
    wake: [56, 189, 248],
    wakeAlpha: 0.55,
    heatHot: [56, 189, 248],
    heatCool: [96, 165, 250],
    glyphLit: '#0f1318',
    glyphShadow: '#19212c',
    eye: '#94a3b8',
    fleck: '#f1f5f9',
    spot: '#e2e8f0',
    mouth: '#cbd5e1',
    accents: ['#38bdf8', '#60a5fa', '#34d399', '#94a3b8'],
    tone: (level, tr, tg, tb) =>
      `rgb(${Math.min(255, Math.round(level * tr * 0.85))},${Math.min(255, Math.round(level * tg * 0.9))},${Math.min(255, Math.round(level * tb * 0.96 + 8))})`,
    line: 'rgba(216,228,242,0.72)',
  },
};

const SKIN_RAMP = ':;t%SX8#@';
const FIN_GLYPHS = '%;tS:';
const RIDGE_GLYPHS = '@8%';
const EDGE_HEAVY = ':;';
const EDGE_LIGHT = ".',`";

const FLAG_BODY = 1;
const FLAG_EDGE = 2;
const FLAG_FIN = 3;
const FLAG_RIDGE = 4;
const FLAG_EYE = 5;
const FLAG_MARK = 6;
const MARK_GLYPHS = '#%@';
const FLAG_SPOT = 7;
const FLAG_FLECK = 8;
const FLAG_MOUTH = 9;
const SPOT_GLYPHS = 'oo°';
const FLECK_GLYPHS = '·°·';

const SUBSAMPLES = [0.25, 0.3, 0.75, 0.3, 0.25, 0.72, 0.75, 0.72];

function classicHalfWidth(s) {
  if (s < 0.13) return 0.09 * Math.pow(Math.sin(((s / 0.13) * Math.PI) / 2), 0.95);
  if (s < 0.3) return 0.09 + 0.016 * smoothstep(0.13, 0.3, s);
  if (s < 0.84) return 0.019 + 0.087 * Math.pow(1 - (s - 0.3) / 0.54, 1.25);
  const k = (s - 0.84) / 0.16;
  return 0.019 * (1 - k) + 0.012 * Math.sin(k * Math.PI);
}

const WHALE_OUTLINE = [
  [0, 0.074], [0.025, 0.1], [0.06, 0.115], [0.12, 0.125], [0.22, 0.128], [0.35, 0.118],
  [0.5, 0.096], [0.62, 0.074], [0.74, 0.05], [0.82, 0.032], [0.88, 0.024], [1, 0.012],
];

function whaleHalfWidth(s) {
  for (let i = 1; i < WHALE_OUTLINE.length; i++) {
    const [s1, w1] = WHALE_OUTLINE[i];
    if (s > s1) continue;
    const [s0, w0] = WHALE_OUTLINE[i - 1];
    return w0 + (w1 - w0) * smoothstep(s0, s1, s);
  }
  return WHALE_OUTLINE[WHALE_OUTLINE.length - 1][1];
}

function inLobe(s, r, lobe) {
  if (r < 0 || r > lobe.tipR) return false;
  const k = r / lobe.tipR;
  const lead = lobe.lead + (lobe.tipS - lobe.lead) * k;
  const trail = lobe.trail + (lobe.tipS - lobe.trail) * k * k;
  return s >= lead && s <= trail;
}

const SHAPES = {
  classic: {
    halfWidth: classicHalfWidth,
    pectoral: [0.15, 0.43, 0.55, 0.26],
    falcate: true,
    pelvic: [0.57, 0.65, 0.69, 0.085],
    caudal: 0.085,
    dorsal: [0.33, 0.47],
    secondDorsal: [0.71, 0.76],
    eye: [0.1, 0.14],
    gills: [0.19, 0.29],
    tint: [0.92, 0.97, 1.05],
  },
  hammerhead: {
    halfWidth: (s) => {
      if (s < 0.06) return 0.045;
      if (s < 0.3) return 0.045 + 0.061 * smoothstep(0.06, 0.3, s);
      return classicHalfWidth(s) * 0.92;
    },
    head: { span: 0.17, sweep: 0.035, depth: 0.09, notch: 0 },
    pectoral: [0.17, 0.4, 0.5, 0.22],
    falcate: true,
    pelvic: [0.56, 0.63, 0.67, 0.075],
    caudal: 0.11,
    dorsal: [0.28, 0.44],
    secondDorsal: [0.7, 0.74],
    eye: null,
    gills: [0.16, 0.26],
    tint: [0.8, 0.9, 1.16],
  },
  tiger: {
    halfWidth: (s) => {
      if (s < 0.13) return 0.1 * Math.pow(Math.sin(((s / 0.13) * Math.PI) / 2), 0.45);
      if (s < 0.3) return 0.1 + 0.014 * smoothstep(0.13, 0.3, s);
      if (s < 0.84) return 0.019 + 0.095 * Math.pow(1 - (s - 0.3) / 0.54, 1.2);
      const k = (s - 0.84) / 0.16;
      return 0.019 * (1 - k) + 0.012 * Math.sin(k * Math.PI);
    },
    pectoral: [0.15, 0.42, 0.53, 0.25],
    falcate: true,
    pelvic: [0.57, 0.65, 0.69, 0.085],
    caudal: 0.095,
    dorsal: [0.33, 0.46],
    secondDorsal: [0.71, 0.75],
    eye: [0.08, 0.12],
    gills: [0.19, 0.28],
    tint: [1.02, 0.95, 0.84],
  },
  zebra: {
    halfWidth: (s) => {
      if (s < 0.1) return 0.075 * Math.pow(Math.sin(((s / 0.1) * Math.PI) / 2), 0.7);
      if (s < 0.28) return 0.075 + 0.025 * smoothstep(0.1, 0.28, s);
      if (s < 0.55) return 0.022 + 0.078 * Math.pow(1 - (s - 0.28) / 0.27, 1.1);
      const k = (s - 0.55) / 0.45;
      return 0.022 * (1 - k * k) + 0.012 * Math.sin(k * Math.PI);
    },
    pectoral: [0.12, 0.3, 0.36, 0.19],
    falcate: false,
    pelvic: [0.42, 0.48, 0.51, 0.065],
    caudal: 0,
    dorsal: [0.36, 0.44],
    secondDorsal: [0.49, 0.53],
    eye: [0.06, 0.09],
    gills: [0.13, 0.2],
    tint: [1.08, 0.97, 0.74],
  },
  greathammer: {
    halfWidth: (s) => {
      if (s < 0.05) return 0.04;
      if (s < 0.3) return 0.04 + 0.07 * smoothstep(0.05, 0.3, s);
      return classicHalfWidth(s) * 0.95;
    },
    head: { span: 0.21, sweep: 0.006, depth: 0.085, notch: 0.014 },
    pectoral: [0.16, 0.38, 0.49, 0.24],
    falcate: true,
    pelvic: [0.55, 0.62, 0.67, 0.085],
    caudal: 0.13,
    dorsal: [0.24, 0.45],
    secondDorsal: [0.68, 0.74],
    eye: null,
    gills: [0.15, 0.25],
    tint: [0.86, 0.93, 1.02],
  },
  mako: {
    halfWidth: (s) => {
      if (s < 0.17) return 0.088 * Math.pow(Math.sin(((s / 0.17) * Math.PI) / 2), 1.5);
      if (s < 0.32) return 0.088 + 0.012 * smoothstep(0.17, 0.32, s);
      if (s < 0.86) return 0.014 + 0.086 * Math.pow(1 - (s - 0.32) / 0.54, 1.45);
      const k = (s - 0.86) / 0.14;
      return 0.014 * (1 - k) + 0.01 * Math.sin(k * Math.PI);
    },
    pectoral: [0.18, 0.4, 0.5, 0.21],
    falcate: true,
    pelvic: [0.58, 0.64, 0.68, 0.06],
    caudal: 0.13,
    dorsal: [0.34, 0.45],
    secondDorsal: [0.76, 0.79],
    eye: [0.11, 0.15],
    gills: [0.2, 0.3],
    tint: [0.78, 0.9, 1.2],
  },
  thresher: {
    halfWidth: (s) => {
      if (s < 0.08) return 0.07 * Math.pow(Math.sin(((s / 0.08) * Math.PI) / 2), 0.75);
      if (s < 0.2) return 0.07 + 0.02 * smoothstep(0.08, 0.2, s);
      if (s < 0.48) return 0.012 + 0.078 * Math.pow(1 - (s - 0.2) / 0.28, 1.3);
      const k = (s - 0.48) / 0.52;
      return 0.012 * (1 - k) + 0.006 * Math.sin(k * Math.PI * 0.9) + 0.002;
    },
    pectoral: [0.12, 0.27, 0.36, 0.2],
    falcate: true,
    pelvic: [0.37, 0.41, 0.44, 0.045],
    caudal: 0,
    dorsal: [0.24, 0.32],
    secondDorsal: [0.45, 0.47],
    eye: [0.05, 0.1],
    gills: [0.11, 0.18],
    tint: [1.0, 0.9, 1.08],
  },
  nurse: {
    halfWidth: (s) => {
      if (s < 0.08) return 0.085 * Math.pow(Math.sin(((s / 0.08) * Math.PI) / 2), 0.4);
      if (s < 0.3) return 0.085 + 0.02 * smoothstep(0.08, 0.3, s);
      if (s < 0.72) return 0.022 + 0.083 * Math.pow(1 - (s - 0.3) / 0.42, 1.1);
      const k = (s - 0.72) / 0.28;
      return 0.022 * (1 - k * k) + 0.014 * Math.sin(k * Math.PI);
    },
    pectoral: [0.16, 0.34, 0.4, 0.17],
    falcate: false,
    pelvic: [0.45, 0.52, 0.55, 0.075],
    caudal: 0,
    dorsal: [0.5, 0.58],
    secondDorsal: [0.63, 0.69],
    eye: [0.05, 0.075],
    gills: [0.14, 0.22],
    tint: [1.1, 0.96, 0.76],
  },
  whale: {
    halfWidth: whaleHalfWidth,
    flatHead: true,
    mouth: 0.024,
    pectoral: [0.17, 0.36, 0.52, 0.3],
    falcate: false,
    pelvic: [0.6, 0.68, 0.74, 0.07],
    caudal: 0,
    lobes: {
      upper: { tipS: 0.99, tipR: 0.27, lead: 0.85, trail: 0.965 },
      lower: { tipS: 0.985, tipR: 0.17, lead: 0.865, trail: 0.96 },
    },
    dorsal: [0.47, 0.57],
    dorsalAcross: 0.16,
    secondDorsal: [0.74, 0.77],
    eye: [0.035, 0.062],
    eyeAcross: 0.8,
    gills: [0.11, 0.2],
    ridges: true,
    spots: true,
    tint: [0.8, 0.92, 1.12],
  },
};

const KINDS = Object.keys(SHAPES);

function inTriangle(px, py, ax, ay, bx, by, cx, cy) {
  const d1 = (px - bx) * (ay - by) - (ax - bx) * (py - by);
  const d2 = (px - cx) * (by - cy) - (bx - cx) * (py - cy);
  const d3 = (px - ax) * (cy - ay) - (cx - ax) * (py - ay);
  const neg = d1 < 0 || d2 < 0 || d3 < 0;
  const pos = d1 > 0 || d2 > 0 || d3 > 0;
  return !(neg && pos);
}

export class AsciiRenderer {
  constructor(canvas) {
    const ctx = canvas.getContext('2d', { alpha: true });
    if (!ctx) throw new Error('2D canvas unavailable');
    this.canvas = canvas;
    this.ctx = ctx;
    this.dpr = 1;
    this.width = 0;
    this.height = 0;
    this.cw = 11;
    this.ch = 16;
    this.cols = 0;
    this.rows = 0;
    this.fontFamily = '"JetBrains Mono", "Cascadia Mono", Consolas, ui-monospace, monospace';
    this.palette = PALETTES.light;
    this.stage = 'full';
    this.sharkOpacity = 1;

    this.energy = new Float32Array(0);
    this.energyTmp = new Float32Array(0);
    this.heat = new Float32Array(0);
    this.wakeBucketOf = new Uint8Array(0);
    this.wakeBucketOrder = new Int32Array(0);
    this.wakeBucketCounts = new Int32Array(ALPHA_LEVELS + 1);
    this.wakeStyles = [];

    this.sharkFlag = new Uint8Array(0);
    this.sharkShade = new Float32Array(0);
    this.sharkKey = new Uint32Array(0);
    this.sharkDepth = new Float32Array(0);
    this.sharkKind = new Uint8Array(0);
    this.spine = new Float32Array(SHARK_NODES * 2);
    this.arc = new Float32Array(SHARK_NODES);
    this.arcTotal = 1;
    this.shape = SHAPES.classic;
    this.sharkId = 0;
    this.finTipLeft = 0;
    this.finTipRight = 0;
    this.hitFlag = 0;
    this.hitShade = 0;
    this.hitS = 0;
    this.hitV = 0;
    this.hitDist = 0;

    this.fishStamp = new Uint32Array(0);
    this.frameId = 0;
    this.fishBuckets = FISH_ALPHAS.map(() => []);
    this.fishStyles = [];

    this.setTheme('light');
  }

  setTheme(theme) {
    const key = theme === 'dark' ? 'dark' : 'light';
    const p = (this.palette = PALETTES[key]);
    const [wr, wg, wb] = p.wake;
    this.wakeStyles = [];
    for (let l = 0; l < ALPHA_LEVELS; l++) {
      const a = (p.wakeAlpha * (l + 1)) / ALPHA_LEVELS;
      this.wakeStyles.push(`rgba(${wr},${wg},${wb},${a.toFixed(3)})`);
    }
    const [fr, fg, fb] = p.fish;
    this.fishStyles = FISH_ALPHAS.map((a) => `rgba(${fr},${fg},${fb},${a})`);
  }

  get cellWidth() {
    return this.cw;
  }

  get cellHeight() {
    return this.ch;
  }

  setFontFamily(family) {
    if (family) this.fontFamily = family;
  }

  resize(width, height, dpr) {
    const prevCols = this.cols;
    const prevRows = this.rows;
    this.width = width;
    this.height = height;
    this.dpr = dpr;
    this.cw = clamp(Math.round(width / 108), 9, 13);
    this.ch = Math.round(this.cw * 1.45);
    this.cols = Math.ceil(width / this.cw);
    this.rows = Math.ceil(height / this.ch);

    this.canvas.width = Math.round(width * dpr);
    this.canvas.height = Math.round(height * dpr);

    // Resize guard (1c3a384): reallocate cell buffers only when grid dimensions change
    if (this.cols !== prevCols || this.rows !== prevRows) {
      const n = this.cols * this.rows;
      this.energy = new Float32Array(n);
      this.energyTmp = new Float32Array(n);
      this.heat = new Float32Array(n);
      this.wakeBucketOf = new Uint8Array(n);
      this.wakeBucketOrder = new Int32Array(n);
      this.sharkFlag = new Uint8Array(n);
      this.sharkShade = new Float32Array(n);
      this.sharkKey = new Uint32Array(n);
      this.sharkDepth = new Float32Array(n);
      this.sharkKind = new Uint8Array(n);
      this.fishStamp = new Uint32Array(n);
    }
  }

  clear() {
    this.ctx.setTransform(1, 0, 0, 1, 0, 0);
    this.ctx.clearRect(0, 0, this.canvas.width, this.canvas.height);
  }

  render(world, dt) {
    const { ctx, dpr, cols, ch } = this;
    if (cols === 0) return;
    const t = world.time;

    this.consumeEvents(world);
    if (this.stage === 'spine' || this.sharkOpacity <= 0) {
      this.sharkFlag.fill(0);
    } else {
      this.rasterizeSharks(world.sharks, t);
    }
    this.depositWake(world);
    this.diffuse(dt);

    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, this.canvas.width, this.canvas.height);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    this.markFish(world);
    this.drawWakeDots();

    ctx.font = `600 ${Math.round(ch * 0.74)}px ${this.fontFamily}`;
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';

    this.drawHeat();
    this.drawFish();
    if (this.sharkOpacity > 0) {
      ctx.globalAlpha = this.sharkOpacity;
      if (this.stage === 'spine') this.drawSpines(world);
      else this.drawSharks(t);
      ctx.globalAlpha = 1;
    }
  }

  cellIndex(x, y) {
    const c = Math.floor(x / this.cw);
    const r = Math.floor(y / this.ch);
    if (c < 0 || r < 0 || c >= this.cols || r >= this.rows) return -1;
    return r * this.cols + c;
  }

  stamp(field, x, y, radius, amount) {
    const c0 = Math.floor(x / this.cw);
    const r0 = Math.floor(y / this.ch);
    for (let r = r0 - radius; r <= r0 + radius; r++) {
      for (let c = c0 - radius; c <= c0 + radius; c++) {
        if (c < 0 || r < 0 || c >= this.cols || r >= this.rows) continue;
        const d = Math.hypot(c - c0, (r - r0) * 1.4);
        if (d > radius + 0.5) continue;
        const i = r * this.cols + c;
        field[i] = Math.min(1.6, field[i] + amount * (1 - d / (radius + 1)));
      }
    }
  }

  consumeEvents(world) {
    for (const e of world.events) {
      if (e.kind === 'eat') {
        this.stamp(this.heat, e.x, e.y, 2, 0.9);
        this.stamp(this.energy, e.x, e.y, 3, 0.85);
      } else {
        this.stamp(this.energy, e.x, e.y, 6, 1.3);
      }
    }
    world.events.length = 0;
  }

  depositWake(world) {
    const { energy } = this;
    for (const f of world.fish) {
      if (!f.alive) continue;
      const i = this.cellIndex(f.x, f.y);
      if (i >= 0) energy[i] = Math.min(1.6, energy[i] + 0.014 + f.alarm * 0.032);
    }
    for (const sh of world.sharks) {
      for (let k = SHARK_NODES - 6; k < SHARK_NODES; k++) {
        const i = this.cellIndex(sh.nodes[k * 2], sh.nodes[k * 2 + 1]);
        if (i >= 0) energy[i] = Math.min(1.6, energy[i] + 0.055 + sh.speed * 0.0014);
      }
    }
    if (world.pointer.active && !world.departing) {
      this.stamp(energy, world.pointer.x, world.pointer.y, 1, 0.07);
    }
  }

  diffuse(dt) {
    const { cols, rows, energy, energyTmp: tmp, heat } = this;
    const decay = Math.exp(-dt * 1.5);
    for (let r = 0; r < rows; r++) {
      for (let c = 0; c < cols; c++) {
        const i = r * cols + c;
        const l = c > 0 ? energy[i - 1] : energy[i];
        const rt = c < cols - 1 ? energy[i + 1] : energy[i];
        const u = r > 0 ? energy[i - cols] : energy[i];
        const d = r < rows - 1 ? energy[i + cols] : energy[i];
        tmp[i] = (energy[i] * 4 + l + rt + u + d) * 0.125 * decay;
      }
    }
    this.energy = tmp;
    this.energyTmp = energy;
    const heatDecay = Math.exp(-dt * 2.2);
    for (let i = 0; i < heat.length; i++) heat[i] *= heatDecay;
  }

  sampleShark(px, py, L) {
    const { spine, arc } = this;
    const N = SHARK_NODES;
    let best = Infinity;
    let bestS = 0;
    let bestSign = 1;
    let bestNx = 0;
    let bestNy = 0;
    let ahead = false;
    for (let k = 0; k < N - 1; k++) {
      const ax = spine[k * 2];
      const ay = spine[k * 2 + 1];
      const sx = spine[(k + 1) * 2] - ax;
      const sy = spine[(k + 1) * 2 + 1] - ay;
      const len2 = sx * sx + sy * sy || 1;
      const raw = ((px - ax) * sx + (py - ay) * sy) / len2;
      const u = clamp(raw, 0, 1);
      const qx = ax + sx * u;
      const qy = ay + sy * u;
      const d2 = (px - qx) ** 2 + (py - qy) ** 2;
      if (d2 < best) {
        best = d2;
        const len = Math.sqrt(len2);
        bestS = (arc[k] + u * len) / this.arcTotal;
        bestSign = sx * (py - ay) - sy * (px - ax) >= 0 ? 1 : -1;
        bestNx = (-sy / len) * bestSign;
        bestNy = (sx / len) * bestSign;
        ahead = k === 0 && raw < 0;
      }
    }

    const a = Math.sqrt(best);
    const s = bestS;
    const u = s * L;
    const shape = this.shape;
    const w = shape.halfWidth(s) * L;
    this.hitDist = a;
    this.hitS = s;
    this.hitV = a * bestSign;
    if (shape.flatHead && ahead) return false;

    const head = this.shape.head;
    if (head && u < L * (head.sweep + head.depth + head.notch)) {
      const span = L * head.span;
      const r = a / span;
      const front = L * head.sweep * r * r + L * head.notch * Math.max(0, 1 - r / 0.14);
      const depth = L * head.depth * (1 - 0.2 * r * r * r * r);
      if (r <= 1 && u >= front && u <= front + depth) {
        this.hitFlag = r > 0.84 ? FLAG_EYE : FLAG_BODY;
        this.hitShade = r > 0.84 ? 0 : 0.62 - 0.2 * r + (u < front + L * 0.012 ? 0.1 : 0);
        return true;
      }
    }

    if (a <= w) {
      const across = a / (w || 1);
      const facing = (bestNx * -0.6 + bestNy * -0.8) * across;
      let shade = 0.58 - across * across * 0.42 + facing * 0.26;
      let flag = FLAG_BODY;
      const spot = shape.spots ? this.spotted(s, a * bestSign, L) : 0;
      if (shape.mouth && s < shape.mouth && across < 0.86) {
        flag = FLAG_MOUTH;
        shade = 0;
      } else if (s > shape.dorsal[0] && s < shape.dorsal[1] && across < (shape.dorsalAcross ?? 0.3)) {
        flag = FLAG_RIDGE;
        shade = 1;
      } else if (s > shape.secondDorsal[0] && s < shape.secondDorsal[1] && across < 0.4) {
        shade = Math.max(shade, 0.82);
      } else if (shape.eye && s > shape.eye[0] && s < shape.eye[1] && across > (shape.eyeAcross ?? 0.6)) {
        flag = FLAG_EYE;
        shade = 0;
      } else if (s > shape.gills[0] && s < shape.gills[1] && across > 0.58) {
        if (Math.floor(((s - shape.gills[0]) / (shape.gills[1] - shape.gills[0])) * 5) % 2 === 0) shade *= 0.45;
      } else if (spot) {
        flag = spot;
      } else if (!shape.flatHead && s < 0.05) {
        shade = Math.max(shade, 0.7);
      } else if (shape === SHAPES.zebra && s > 0.08 && s < 0.55 && (across < 0.1 || Math.abs(across - 0.6) < 0.08)) {
        shade = Math.max(shade, 0.8);
      } else if (shape.ridges && s > 0.2 && s < 0.8 && (across < 0.09 || Math.abs(across - 0.5) < 0.07)) {
        shade = Math.min(1, shade + 0.14);
      } else if (this.marked(s, a * bestSign, L, across)) {
        flag = FLAG_MARK;
      }
      this.hitFlag = flag;
      this.hitShade = shade;
      return true;
    }

    const tip = bestSign > 0 ? this.finTipRight : this.finTipLeft;
    const [p0, p1, p2] = shape.pectoral;
    if (
      inTriangle(u, a, L * p0, 0, L * p1, 0, L * p2, tip) &&
      !(shape.falcate && inTriangle(u, a, L * p1, 0, L * (p1 + (p2 - p1) * 0.33), tip * 0.55, L * p2, tip))
    ) {
      this.hitFlag = shape.spots
        ? this.spotted(s, a * bestSign, L) || FLAG_FIN
        : this.marked(s, a * bestSign, L, 0)
          ? FLAG_MARK
          : FLAG_FIN;
      this.hitShade = 0.38 + 0.22 * (1 - clamp(a / Math.max(1, tip), 0, 1));
      return true;
    }
    const [v0, v1, v2, vr] = shape.pelvic;
    if (
      inTriangle(u, a, L * v0, 0, L * v1, 0, L * v2, L * vr) ||
      (shape.caudal > 0 && inTriangle(u, a, L * 0.86, 0, L * 0.95, 0, L, L * shape.caudal))
    ) {
      this.hitFlag = FLAG_FIN;
      this.hitShade = 0.36;
      return true;
    }
    if (shape.lobes) {
      const lobe = bestSign > 0 ? shape.lobes.upper : shape.lobes.lower;
      if (inLobe(s, a / L, lobe)) {
        this.hitFlag = FLAG_FIN;
        this.hitShade = 0.3 + 0.2 * (1 - a / (L * lobe.tipR));
        return true;
      }
    }
    return false;
  }

  spotted(s, v, L) {
    if (s < 0.03 || s > 0.84) return 0;
    const head = s < 0.2;
    const pu = this.cw * (head ? 1.5 : 1.9);
    const pv = this.ch * (head ? 1.15 : 1.45);
    const gu = (s * L) / pu;
    const gv = v / pv;
    const cu = Math.floor(gu);
    const cv = Math.floor(gv);
    if (hash3(cu, cv, 29) < 0.14) return 0;
    const du = (gu - cu - 0.25 - 0.5 * hash3(cu, cv, 5)) * pu;
    const dv = (gv - cv - 0.25 - 0.5 * hash3(cu, cv, 17)) * pv;
    const r = head ? 3.2 : 4.1;
    if (du * du + dv * dv >= r * r) return 0;
    return head ? FLAG_FLECK : FLAG_SPOT;
  }

  marked(s, v, L, across) {
    if (this.shape === SHAPES.tiger) {
      if (s < 0.2 || s > 0.9 || across > 0.85) return false;
      const wobble = 0.35 * Math.sin((v / L) * 25 + s * 5);
      const bar = Math.sin(s * Math.PI * 2 * 9 + wobble);
      return bar > 0.65 - 0.5 * smoothstep(0.2, 0.42, s) + 0.4 * smoothstep(0.8, 0.9, s);
    }
    if (this.shape === SHAPES.zebra) {
      if (s < 0.07) return false;
      const gu = (s * L) / (L * 0.06);
      const gv = v / (L * 0.045);
      const cu = Math.floor(gu);
      const cv = Math.floor(gv);
      const jx = hash3(cu, cv, this.sharkId) * 0.5 + 0.25;
      const jy = hash3(cu, cv, this.sharkId + 11) * 0.5 + 0.25;
      return (gu - cu - jx) ** 2 + (gv - cv - jy) ** 2 < 0.08;
    }
    return false;
  }

  rasterizeSharks(sharks, t) {
    const { sharkFlag, sharkShade, sharkKey, sharkDepth, sharkKind, spine, arc, cw, ch, cols, rows } = this;
    sharkFlag.fill(0);

    for (const sh of sharks) {
      const L = sh.length;
      const N = SHARK_NODES;
      const n = sh.nodes;
      const swim = clamp(sh.speed / 60, 0.4, 1.5);
      this.shape = SHAPES[sh.kind] || SHAPES.classic;
      this.sharkId = sh.id;
      const kIdx = KINDS.indexOf(sh.kind);
      const kindIndex = kIdx >= 0 ? kIdx : 0;

      for (let k = 0; k < N; k++) {
        const s = k / (N - 1);
        const a = Math.max(0, k - 1);
        const b = Math.min(N - 1, k + 1);
        let tx = n[a * 2] - n[b * 2];
        let ty = n[a * 2 + 1] - n[b * 2 + 1];
        const tl = Math.hypot(tx, ty) || 1;
        tx /= tl;
        ty /= tl;
        const amp = L * 0.05 * (0.1 + 0.9 * Math.pow(s, 1.8)) * swim;
        const off = amp * Math.sin(sh.phase - s * 5.2);
        spine[k * 2] = n[k * 2] - ty * off;
        spine[k * 2 + 1] = n[k * 2 + 1] + tx * off;
      }
      arc[0] = 0;
      for (let k = 1; k < N; k++) {
        arc[k] = arc[k - 1] + Math.hypot(spine[k * 2] - spine[(k - 1) * 2], spine[k * 2 + 1] - spine[(k - 1) * 2 + 1]);
      }
      this.arcTotal = arc[N - 1] || 1;

      const bank = clamp(sh.turn * 0.45, -0.35, 0.35);
      const flex = 1 + 0.06 * Math.sin(sh.phase * 0.5);
      const reachFin = this.shape.pectoral[3];
      this.finTipRight = L * reachFin * flex * (1 - bank);
      this.finTipLeft = L * reachFin * flex * (1 + bank);

      let minX = Infinity;
      let minY = Infinity;
      let maxX = -Infinity;
      let maxY = -Infinity;
      for (let k = 0; k < N; k++) {
        minX = Math.min(minX, spine[k * 2]);
        maxX = Math.max(maxX, spine[k * 2]);
        minY = Math.min(minY, spine[k * 2 + 1]);
        maxY = Math.max(maxY, spine[k * 2 + 1]);
      }
      const reach = L * 0.36;
      const c0 = Math.max(0, Math.floor((minX - reach) / cw));
      const c1 = Math.min(cols - 1, Math.floor((maxX + reach) / cw));
      const r0 = Math.max(0, Math.floor((minY - reach) / ch));
      const r1 = Math.min(rows - 1, Math.floor((maxY + reach) / ch));
      if (c0 > c1 || r0 > r1) continue;

      const skipBeyond = reach + Math.hypot(cw, ch);

      for (let r = r0; r <= r1; r++) {
        for (let c = c0; c <= c1; c++) {
          const x = c * cw;
          const y = r * ch;
          const centerHit = this.sampleShark(x + cw / 2, y + ch / 2, L);
          if (!centerHit && this.hitDist > skipBeyond) continue;
          const flag = this.hitFlag;
          const shade = this.hitShade;
          const s = this.hitS;
          const v = this.hitV;

          let hits = centerHit ? 1 : 0;
          for (let k = 0; k < SUBSAMPLES.length; k += 2) {
            if (this.sampleShark(x + SUBSAMPLES[k] * cw, y + SUBSAMPLES[k + 1] * ch, L)) hits++;
          }
          if (hits === 0) continue;
          const coverage = hits / 5;

          const i = r * cols + c;
          const key = (hash3(Math.round(s * 52), Math.round(v / (cw * 0.9)), sh.id) * 4294967295) >>> 0;
          sharkKey[i] = key;
          sharkDepth[i] = sh.depth;
          sharkKind[i] = kindIndex;

          if (centerHit && coverage >= 0.6) {
            sharkFlag[i] = flag;
            const flicker = (hash3(c, r, Math.floor(t * 2.2)) - 0.5) * 0.04;
            sharkShade[i] = clamp(shade + flicker, 0, 1);
          } else {
            sharkFlag[i] = FLAG_EDGE;
            sharkShade[i] = coverage;
          }
        }
      }
    }
  }

  drawSharks(t) {
    const { ctx, cols, rows, cw, ch, sharkFlag, sharkShade, sharkKey, sharkDepth, sharkKind, palette, stage } = this;
    const n = cols * rows;
    for (let i = 0; i < n; i++) {
      const flag = sharkFlag[i];
      if (!flag) continue;
      const col = i % cols;
      const row = (i / cols) | 0;
      const x = col * cw;
      const y = row * ch;
      const key = sharkKey[i];
      const shade = sharkShade[i];
      const dim = 0.7 + 0.3 * sharkDepth[i];
      const [tr, tg, tb] = SHAPES[KINDS[sharkKind[i]]].tint;

      const tick = Math.floor(t * 1.0 + (key % 997) / 97);
      const roll = hash3(key, tick, 7);

      if (flag === FLAG_EDGE) {
        const set = shade >= 0.5 ? EDGE_HEAVY : EDGE_LIGHT;
        const g = (70 + shade * 80) * dim;
        ctx.fillStyle =
          stage === 'full' && palette.accents.length && roll < 0.07
            ? palette.accents[key % palette.accents.length]
            : palette.tone(g, tr, tg, tb);
        ctx.fillText(set[(key >>> 8) % set.length], x + cw / 2, y + ch / 2 + 1);
        continue;
      }

      let level;
      let glyph;
      if (flag === FLAG_RIDGE) {
        level = 226;
        glyph = RIDGE_GLYPHS[(key >>> 8) % RIDGE_GLYPHS.length];
      } else if (flag === FLAG_EYE) {
        level = 12;
        glyph = 'o';
      } else if (flag === FLAG_MARK) {
        level = 24 + shade * 22;
        glyph = MARK_GLYPHS[(key >>> 8) % MARK_GLYPHS.length];
      } else if (flag === FLAG_SPOT || flag === FLAG_FLECK) {
        level = 40 + shade * 130;
        glyph = flag === FLAG_SPOT ? SPOT_GLYPHS[(key >>> 8) % SPOT_GLYPHS.length] : FLECK_GLYPHS[(key >>> 8) % FLECK_GLYPHS.length];
      } else if (flag === FLAG_MOUTH) {
        level = 72;
        glyph = '=';
      } else if (flag === FLAG_FIN) {
        level = 40 + shade * 120;
        glyph = FIN_GLYPHS[(key >>> 8) % FIN_GLYPHS.length];
      } else {
        level = 46 + shade * 160;
        const jitter = ((key >>> 4) % 3) - 1;
        glyph = SKIN_RAMP[clamp(Math.floor((1 - shade) * 8.99) + jitter, 0, SKIN_RAMP.length - 1)];
      }
      if (stage === 'silhouette') level = 150;
      level *= dim;
      ctx.fillStyle = palette.tone(level, tr, tg, tb);
      ctx.fillRect(x + 1, y + 1, cw - 1, ch - 1);
      if (stage !== 'full') continue;

      let color;
      if (flag === FLAG_EYE) color = palette.eye;
      else if (flag === FLAG_MARK) color = palette.tone(70, tr, tg, tb);
      else if (flag === FLAG_SPOT || flag === FLAG_FLECK) color = palette.spot;
      else if (flag === FLAG_MOUTH) color = palette.mouth;
      else if (palette.accents.length && roll < 0.09) color = palette.accents[key % palette.accents.length];
      else if (roll < 0.13) color = palette.fleck;
      else color = shade > 0.55 ? palette.glyphLit : palette.glyphShadow;
      ctx.fillStyle = color;
      ctx.fillText(glyph, x + cw / 2, y + ch / 2 + 1);
    }
  }

  drawSpines(world) {
    const { ctx, palette } = this;
    ctx.strokeStyle = palette.line;
    ctx.fillStyle = palette.line;
    ctx.lineWidth = 1;
    for (const sh of world.sharks) {
      const n = sh.nodes;
      ctx.beginPath();
      ctx.moveTo(n[0], n[1]);
      for (let k = 1; k < SHARK_NODES; k++) ctx.lineTo(n[k * 2], n[k * 2 + 1]);
      ctx.stroke();
      for (let k = 0; k < SHARK_NODES; k++) ctx.fillText(k === 0 ? 'o' : '+', n[k * 2], n[k * 2 + 1]);
    }
  }

  markFish(world) {
    const { fishStamp, fishBuckets, sharkFlag } = this;
    const frame = ++this.frameId;
    for (const bucket of fishBuckets) bucket.length = 0;
    for (let pass = 0; pass < 2; pass++) {
      for (const f of world.fish) {
        if (!f.alive || (f.depth > 0.78 ? 0 : 1) !== pass) continue;
        const i = this.cellIndex(f.x, f.y);
        if (i < 0 || fishStamp[i] === frame || sharkFlag[i]) continue;
        fishStamp[i] = frame;
        const glint = clamp(Math.abs(f.turn) / 3.5, 0, 1);
        const v = 0.3 + (0.4 * (f.depth - 0.55)) / 0.45 + 0.3 * Math.max(glint, f.alarm);
        fishBuckets[clamp(Math.floor(v * FISH_ALPHAS.length), 0, FISH_ALPHAS.length - 1)].push(i);
      }
    }
  }

  drawFish() {
    const { ctx, cw, ch, cols, fishBuckets } = this;
    for (let b = 0; b < fishBuckets.length; b++) {
      const bucket = fishBuckets[b];
      if (!bucket.length) continue;
      ctx.fillStyle = this.fishStyles[b];
      for (const i of bucket) {
        ctx.fillText('-', (i % cols) * cw + cw / 2, ((i / cols) | 0) * ch + ch / 2 + 1);
      }
    }
  }

  drawHeat() {
    const { ctx, heat, cols, cw, ch, palette } = this;
    for (let i = 0; i < heat.length; i++) {
      const h = heat[i];
      if (h < 0.08) continue;
      const col = i % cols;
      const row = (i / cols) | 0;
      const [r, g, b] = h > 0.5 ? palette.heatHot : palette.heatCool;
      ctx.fillStyle = `rgba(${r},${g},${b},${(h > 0.5 ? h * 0.55 : h).toFixed(2)})`;
      ctx.fillText(h > 0.6 ? '*' : '·', col * cw + cw / 2, row * ch + ch / 2 + 1);
    }
  }

  /** Render ONLY active hydrodynamic wake droplets so the underlying OptiForge dot grid stays calm. */
  drawWakeDots() {
    const { ctx, cols, rows, cw, ch, energy, sharkFlag, fishStamp, frameId } = this;
    const { wakeBucketOf, wakeBucketOrder, wakeBucketCounts } = this;
    const n = cols * rows;
    const SKIP = ALPHA_LEVELS;
    wakeBucketCounts.fill(0);

    for (let i = 0; i < n; i++) {
      const e = energy[i];
      if (e <= 0.38 || sharkFlag[i] || fishStamp[i] === frameId) {
        wakeBucketOf[i] = SKIP;
        continue;
      }
      const level = clamp(Math.floor((e - 0.38) * 5), 0, ALPHA_LEVELS - 1);
      wakeBucketOf[i] = level;
      wakeBucketCounts[level]++;
    }

    const starts = new Int32Array(wakeBucketCounts.length);
    for (let b = 1; b < wakeBucketCounts.length; b++) starts[b] = starts[b - 1] + wakeBucketCounts[b - 1];
    const cursor = starts.slice();
    for (let i = 0; i < n; i++) {
      const b = wakeBucketOf[i];
      if (b !== SKIP) wakeBucketOrder[cursor[b]++] = i;
    }

    const size = Math.max(2, Math.round(cw * 0.22));
    for (let b = 0; b < SKIP; b++) {
      const count = wakeBucketCounts[b];
      if (!count) continue;
      ctx.fillStyle = this.wakeStyles[b];
      const start = starts[b];
      for (let k = start; k < start + count; k++) {
        const i = wakeBucketOrder[k];
        const col = i % cols;
        const row = (i / cols) | 0;
        ctx.fillRect(Math.round(col * cw + cw * 0.66 - size / 2), Math.round(row * ch + ch * 0.64 - size / 2), size, size);
      }
    }
  }
}
