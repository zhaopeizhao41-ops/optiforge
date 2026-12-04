/**
 * Boids fish schools + predator shark steering ported from stackedlol/ascii-sharks,
 * extended with smooth swim-away departure physics (`setDeparting` / `allCleared`).
 * Copyright (c) 2026 drewdi (MIT License)
 */
import { angleDiff, clamp, current, rand, randInt, TAU } from './math.js';
import { pickSpecies, SPECIES } from './species.js';

export const SHARK_NODES = 20;

const DEFAULT_SHARKS = [
  { kind: 'classic', size: 1 },
  { kind: 'mako', size: 0.78 },
  { kind: 'hammerhead', size: 0.72 },
];

const FISH_SEPARATION_K = 220;
const FISH_ALIGN_K = 1.4;
const FISH_COHESION_K = 1;
const FISH_FLEE_K = 420;
const BLIND_COS = -0.6;

export class World {
  constructor(
    sharkSpecs = DEFAULT_SHARKS,
    fishCount = undefined,
    clearCentre = true,
    contain = false,
  ) {
    this.sharkSpecs = sharkSpecs || DEFAULT_SHARKS;
    this.fishCount = fishCount;
    this.clearCentre = clearCentre;
    this.contain = contain;

    this.width = 0;
    this.height = 0;
    this.time = 0;
    this.fish = [];
    this.sharks = [];
    this.events = [];
    this.pointer = { x: 0, y: 0, active: false };

    this.departing = false;
    this.departElapsed = 0;
    this.departDirs = new Map();

    this.perception = 60;
    this.sepX = [];
    this.sepY = [];
    this.foreignSep = 40;
    this.bucketCols = 0;
    this.bucketRows = 0;
    this.bucketHead = new Int32Array(0);
    this.bucketCount = new Uint16Array(0);
    this.bucketNext = new Int32Array(0);
    this.lastSpawn = 0;
    this.tmp = { x: 0, y: 0 };
  }

  insetFor(length) {
    return length * 0.3;
  }

  fitInFrame(nodes, inset) {
    let minX = Infinity;
    let maxX = -Infinity;
    let minY = Infinity;
    let maxY = -Infinity;
    for (let k = 0; k < SHARK_NODES; k++) {
      const x = nodes[k * 2];
      const y = nodes[k * 2 + 1];
      if (x < minX) minX = x;
      if (x > maxX) maxX = x;
      if (y < minY) minY = y;
      if (y > maxY) maxY = y;
    }
    const sx = minX < inset ? inset - minX : maxX > this.width - inset ? this.width - inset - maxX : 0;
    const sy = minY < inset ? inset - minY : maxY > this.height - inset ? this.height - inset - maxY : 0;
    if (sx === 0 && sy === 0) return;
    for (let k = 0; k < SHARK_NODES; k++) {
      nodes[k * 2] += sx;
      nodes[k * 2 + 1] += sy;
    }
  }

  /**
   * Transition sharks and fish schools into or out of graceful departure mode.
   * While departing, sharks pick horizontal exit bearings, accelerate tail beats,
   * and swim clear off-screen without wall clamping.
   */
  setDeparting(flag) {
    const next = Boolean(flag);
    if (next) {
      if (this.departing) return;
      this.departing = true;
      this.departElapsed = 0;
      this.departDirs.clear();
      for (const sh of this.sharks) {
        sh.target = null;
        const sx = sh.nodes[0];
        const dir =
          this.width > 0 && sx < this.width * 0.35
            ? Math.PI
            : this.width > 0 && sx > this.width * 0.65
              ? 0
              : Math.cos(sh.heading) >= 0
                ? 0
                : Math.PI;
        this.departDirs.set(sh.id, dir);
      }
      return;
    }

    const wasDeparting = this.departing;
    this.departing = false;
    this.departElapsed = 0;
    this.departDirs.clear();

    if (wasDeparting && this.width > 0 && this.height > 0 && this.#allSharksOutside()) {
      this.#reenterSharks();
    }
  }

  #allSharksOutside() {
    if (!this.sharks.length) return false;
    const pad = 50;
    for (const sh of this.sharks) {
      const nodes = sh.nodes;
      for (let k = 0; k < SHARK_NODES; k++) {
        const x = nodes[k * 2];
        const y = nodes[k * 2 + 1];
        if (x >= -pad && x <= this.width + pad && y >= -pad && y <= this.height + pad) {
          return false;
        }
      }
    }
    return true;
  }

  #reenterSharks() {
    const W = this.width;
    const H = this.height;
    this.sharks.forEach((sh, i) => {
      const L = sh.length;
      const fromLeft = i % 2 === 0;
      const x = fromLeft ? -L * 0.2 : W + L * 0.2;
      const y = H * (0.22 + ((i * 0.29) % 0.56));
      const heading = fromLeft ? rand(-0.22, 0.22) : Math.PI + rand(-0.22, 0.22);
      sh.heading = heading;
      sh.speed = 13 + L * 0.018;
      sh.target = null;
      const seg = L / (SHARK_NODES - 1);
      for (let k = 0; k < SHARK_NODES; k++) {
        sh.nodes[k * 2] = x - Math.cos(heading) * seg * k;
        sh.nodes[k * 2 + 1] = y - Math.sin(heading) * seg * k;
      }
    });
    for (const f of this.fish) {
      if (!f.alive || f.x < -40 || f.x > W + 40) {
        f.alive = false;
        f.respawnAt = this.time + rand(0.1, 0.8);
      }
    }
  }

  allCleared() {
    if (!this.departing) return false;
    if (this.departElapsed >= 0.9) return true;
    return this.#allSharksOutside();
  }

  resize(width, height, cellW, cellH) {
    const first = this.width === 0;
    this.width = width;
    this.height = height;
    this.sepX = SPECIES.map((sp) => sp.spacing[0] * cellW);
    this.sepY = SPECIES.map((sp) => sp.spacing[1] * cellH);
    this.perception = Math.max(cellH * 3, cellW * 5.5);
    this.foreignSep = cellW * 3;

    if (first || this.fish.length === 0) {
      this.seed();
      return;
    }
    if (!this.departing) {
      for (const f of this.fish) {
        f.x = clamp(f.x, 0, width);
        f.y = clamp(f.y, 0, height);
      }
    }
  }

  seed() {
    const { width: W, height: H } = this;
    const minSide = Math.min(W, H);
    const baseLength = clamp(minSide * 0.44, 150, 380);
    const sharkCount = this.sharkSpecs.length;

    this.sharks = [];
    for (let i = 0; i < sharkCount; i++) {
      const { kind, size } = this.sharkSpecs[i];
      const length = baseLength * size;
      const inset = this.insetFor(length);
      const orbitRadius = this.contain
        ? Math.max(
            minSide * 0.1,
            Math.min(
              minSide * rand(0.28, 0.4),
              H / 2 - inset - length * 0.1,
              (W / 2 - inset) / (Math.max(0.5, W / Math.max(1, minSide)) * 0.9),
            ),
          )
        : minSide * rand(0.28, 0.4);
      const a = (i / Math.max(1, sharkCount)) * TAU + rand(-0.4, 0.4);
      const orbitDir = i % 2 === 0 ? 1 : -1;
      const x = W / 2 + Math.cos(a) * orbitRadius * (W / Math.max(1, minSide)) * 0.9;
      const y = H / 2 + Math.sin(a) * orbitRadius;
      const heading = a + (orbitDir * Math.PI) / 2;
      const nodes = new Float32Array(SHARK_NODES * 2);
      const seg = length / (SHARK_NODES - 1);
      for (let n = 0; n < SHARK_NODES; n++) {
        nodes[n * 2] = x - Math.cos(heading) * seg * n;
        nodes[n * 2 + 1] = y - Math.sin(heading) * seg * n;
      }
      if (this.contain) this.fitInFrame(nodes, inset);
      this.sharks.push({
        id: i + 1,
        kind,
        length,
        nodes,
        heading,
        speed: 12,
        phase: rand(0, TAU),
        turn: 0,
        hunger: rand(0.2, 0.55),
        wander: 0,
        orbitDir,
        orbitRadius,
        target: null,
        retargetAt: 0,
        depth: clamp(size, 0, 1),
      });
    }
    this.sharks.sort((a, b) => a.length - b.length);

    const total = this.fishCount ?? clamp(Math.round((W * H) / 4800), 60, 260);
    this.fish = [];
    while (this.fish.length < total) {
      const species = pickSpecies();
      const sp = SPECIES[species];
      const size = Math.min(randInt(sp.schoolSize[0], sp.schoolSize[1]), total - this.fish.length);
      const millDir = Math.random() < 0.5 ? 1 : -1;
      const cx = rand(W * 0.06, W * 0.94);
      const cy = rand(H * 0.08, H * 0.92);
      const dir = (Math.random() < 0.5 ? 0 : Math.PI) + rand(-0.5, 0.5);
      for (let k = 0; k < size; k++) {
        this.fish.push({
          x: cx + rand(-1, 1) * this.sepX[species] * Math.sqrt(size),
          y: cy + rand(-1, 1) * this.sepY[species] * Math.sqrt(size) * 0.6,
          vx: Math.cos(dir) * sp.cruise,
          vy: Math.sin(dir) * sp.cruise,
          species,
          alarm: 0,
          alive: true,
          respawnAt: 0,
          phase: rand(0, TAU),
          turn: 0,
          depth: rand(0.55, 1),
          millDir,
        });
      }
    }
    this.bucketNext = new Int32Array(this.fish.length);
  }

  splash(x, y) {
    this.events.push({ kind: 'splash', x, y });
    const r = 240;
    for (const f of this.fish) {
      if (!f.alive) continue;
      const dx = f.x - x;
      const dy = f.y - y;
      const d = Math.hypot(dx, dy);
      if (d > r || d < 1e-3) continue;
      const k = (1 - d / r) * 260;
      f.vx += (dx / d) * k;
      f.vy += (dy / d) * k;
      f.alarm = 1;
    }
  }

  step(dt) {
    this.time += dt;
    if (this.departing) this.departElapsed += dt;
    this.rebuildHash();
    this.stepFish(dt);
    this.stepSharks(dt);
    if (!this.departing) this.respawn();
  }

  rebuildHash() {
    const size = Math.max(12, this.perception);
    const pad = 2;
    this.bucketCols = Math.max(4, Math.ceil(this.width / size) + pad * 2);
    this.bucketRows = Math.max(4, Math.ceil(this.height / size) + pad * 2);
    const n = this.bucketCols * this.bucketRows;
    if (this.bucketHead.length !== n) {
      this.bucketHead = new Int32Array(n);
      this.bucketCount = new Uint16Array(n);
    }
    this.bucketHead.fill(-1);
    this.bucketCount.fill(0);
    if (this.bucketNext.length !== this.fish.length) {
      this.bucketNext = new Int32Array(this.fish.length);
    }
    for (let i = 0; i < this.fish.length; i++) {
      const f = this.fish[i];
      if (!f.alive) continue;
      const b = this.bucketOf(f.x, f.y);
      this.bucketNext[i] = this.bucketHead[b];
      this.bucketHead[b] = i;
      this.bucketCount[b]++;
    }
  }

  bucketOf(x, y) {
    const size = Math.max(12, this.perception);
    const c = clamp(Math.floor(x / size) + 2, 0, this.bucketCols - 1);
    const r = clamp(Math.floor(y / size) + 2, 0, this.bucketRows - 1);
    return r * this.bucketCols + c;
  }

  stepFish(dt) {
    const { fish, sharks, pointer, width: W, height: H, time, departing } = this;
    const R = this.perception;
    const R2 = R * R;
    const foreignSep = this.foreignSep;
    const size = Math.max(12, R);
    const cols = this.bucketCols;
    const rows = this.bucketRows;
    const head = this.bucketHead;
    const next = this.bucketNext;
    const cur = this.tmp;
    const calmDecay = Math.exp(-dt * 0.7);
    const contagion = Math.min(1, dt * 6);

    for (let i = 0; i < fish.length; i++) {
      const f = fish[i];
      if (!f.alive) continue;
      const sp = SPECIES[f.species];
      const spread = 1 + 1.8 * f.alarm;
      const sepX = this.sepX[f.species] * spread;
      const sepY = this.sepY[f.species] * spread;

      const speed = Math.hypot(f.vx, f.vy) || 1;
      const hx = f.vx / speed;
      const hy = f.vy / speed;

      let ax = 0;
      let ay = 0;
      let sx = 0;
      let sy = 0;
      let avx = 0;
      let avy = 0;
      let cx = 0;
      let cy = 0;
      let n = 0;
      let neighbourAlarm = 0;

      const bc = clamp(Math.floor(f.x / size) + 2, 0, cols - 1);
      const br = clamp(Math.floor(f.y / size) + 2, 0, rows - 1);
      for (let r = Math.max(0, br - 1); r <= Math.min(rows - 1, br + 1); r++) {
        for (let c = Math.max(0, bc - 1); c <= Math.min(cols - 1, bc + 1); c++) {
          let j = head[r * cols + c];
          while (j !== -1) {
            if (j !== i) {
              const o = fish[j];
              const dx = o.x - f.x;
              const dy = o.y - f.y;
              const d2 = dx * dx + dy * dy;
              if (d2 < R2 && d2 > 1e-6) {
                const d = Math.sqrt(d2);
                if ((dx * hx + dy * hy) / d > BLIND_COS) {
                  const qx = dx / sepX;
                  const qy = dy / sepY;
                  const q2 = qx * qx + qy * qy;
                  if (q2 < 1) {
                    const q = Math.sqrt(q2) || 1e-3;
                    const k = (1 - q) / q;
                    sx -= qx * k;
                    sy -= qy * k;
                  }
                  if (o.species === f.species) {
                    avx += o.vx;
                    avy += o.vy;
                    cx += dx;
                    cy += dy;
                    n++;
                  } else if (d < foreignSep) {
                    const k = ((1 - d / foreignSep) / d) * 0.6;
                    sx -= dx * k;
                    sy -= dy * k;
                  }
                  if (o.alarm > neighbourAlarm) neighbourAlarm = o.alarm;
                }
              }
            }
            j = next[j];
          }
        }
      }

      ax += sx * FISH_SEPARATION_K;
      ay += sy * FISH_SEPARATION_K;
      if (n > 0) {
        const alignK = FISH_ALIGN_K * sp.align;
        const cohesionK = FISH_COHESION_K * sp.cohesion * (1 - 0.8 * f.alarm);
        ax += (avx / n - f.vx) * alignK + (cx / n) * cohesionK;
        ay += (avy / n - f.vy) * alignK + (cy / n) * cohesionK;
        if (sp.mill > 0 && !departing) {
          const cl = Math.hypot(cx, cy) || 1;
          ax += (-cy / cl) * f.millDir * sp.mill * (1 - f.alarm);
          ay += (cx / cl) * f.millDir * sp.mill * (1 - f.alarm);
        }
      }

      let fear = 0;
      for (const sh of sharks) {
        const fearR = sh.length * 0.6 + 60;
        let best = Infinity;
        let bx = 0;
        let by = 0;
        for (let k = 0; k <= 12; k += 3) {
          const nx = sh.nodes[k * 2];
          const ny = sh.nodes[k * 2 + 1];
          const d2 = (f.x - nx) ** 2 + (f.y - ny) ** 2;
          if (d2 < best) {
            best = d2;
            bx = nx;
            by = ny;
          }
        }
        const d = Math.sqrt(best);
        if (d >= fearR || d < 1e-3) continue;
        let w = 1 - d / fearR;
        w *= w;
        const awayX = (f.x - bx) / d;
        const awayY = (f.y - by) / d;
        const shx = Math.cos(sh.heading);
        const shy = Math.sin(sh.heading);
        const side = shx * (f.y - sh.nodes[1]) - shy * (f.x - sh.nodes[0]) >= 0 ? 1 : -1;
        ax += (awayX * 0.7 - shy * side * 0.9) * FISH_FLEE_K * w;
        ay += (awayY * 0.7 + shx * side * 0.9) * FISH_FLEE_K * w;
        fear = Math.max(fear, Math.sqrt(w));
      }

      if (pointer.active && !departing) {
        const pr = 130;
        const dx = f.x - pointer.x;
        const dy = f.y - pointer.y;
        const d = Math.hypot(dx, dy);
        if (d < pr && d > 1e-3) {
          const w = (1 - d / pr) ** 2;
          ax += (dx / d) * FISH_FLEE_K * w;
          ay += (dy / d) * FISH_FLEE_K * w;
          fear = Math.max(fear, Math.sqrt(w) * 0.8);
        }
      }

      let alarm = Math.max(f.alarm * calmDecay, fear);
      const relayed = neighbourAlarm * 0.86;
      if (relayed > alarm) alarm += (relayed - alarm) * contagion;
      if (departing) {
        alarm = Math.max(alarm, 0.25);
        ax += (f.x >= W / 2 ? 1 : -1) * 55;
      }
      f.alarm = alarm;

      if (!departing) {
        const m = 36;
        if (f.x < m) ax += (m - f.x) * 7;
        else if (f.x > W - m) ax -= (f.x - (W - m)) * 7;
        if (f.y < m) ay += (m - f.y) * 7;
        else if (f.y > H - m) ay -= (f.y - (H - m)) * 7;
      }

      current(f.x, f.y, time, cur);
      ax += cur.x * 0.5 + (Math.random() - 0.5) * sp.jitter;
      ay += cur.y * 0.5 + (Math.random() - 0.5) * sp.jitter;
      ay -= f.vy * sp.verticalDrag * (1 - 0.7 * f.alarm);

      const preferred = sp.cruise * (1 + 0.65 * f.alarm);
      ax += (preferred - speed) * hx * 1.6;
      ay += (preferred - speed) * hy * 1.6;

      const before = Math.atan2(f.vy, f.vx);
      f.vx += ax * dt;
      f.vy += ay * dt;
      const maxSpeed = sp.maxSpeed * (departing ? 1.5 : 1 + 0.75 * f.alarm);
      const s = Math.hypot(f.vx, f.vy);
      if (s > maxSpeed) {
        f.vx *= maxSpeed / s;
        f.vy *= maxSpeed / s;
      } else if (s < sp.minSpeed && s > 1e-3) {
        f.vx *= sp.minSpeed / s;
        f.vy *= sp.minSpeed / s;
      }
      f.turn += (angleDiff(before, Math.atan2(f.vy, f.vx)) / dt - f.turn) * Math.min(1, dt * 6);
      f.phase += dt * (3.2 + Math.hypot(f.vx, f.vy) * 0.06);

      if (departing) {
        f.x += f.vx * dt;
        f.y += f.vy * dt;
        if (f.x < -80 || f.x > W + 80 || f.y < -80 || f.y > H + 80) {
          f.alive = false;
        }
      } else {
        f.x = clamp(f.x + f.vx * dt, -60, W + 60);
        f.y = clamp(f.y + f.vy * dt, -60, H + 60);
      }
    }
  }

  stepSharks(dt) {
    const { sharks, width: W, height: H, time, departing } = this;
    const minSide = Math.min(W, H);
    const cxW = W / 2;
    const cyW = H / 2;

    for (const sh of sharks) {
      const L = sh.length;
      const nodes = sh.nodes;
      const hx = nodes[0];
      const hy = nodes[1];
      const cruise = 11 + L * 0.015;

      if (departing) {
        const desired = this.departDirs.get(sh.id) ?? (Math.cos(sh.heading) >= 0 ? 0 : Math.PI);
        const maxTurn = 1.2 * dt;
        const turned = clamp(angleDiff(sh.heading, desired), -maxTurn, maxTurn);
        sh.heading += turned;
        sh.turn += (turned / dt - sh.turn) * Math.min(1, dt * 3.5);

        const targetSpeed = cruise * 1.35;
        sh.speed += (targetSpeed - sh.speed) * Math.min(1, dt * 2.2);
        sh.phase += dt * (1.0 + sh.speed / 40);

        nodes[0] += Math.cos(sh.heading) * sh.speed * dt;
        nodes[1] += Math.sin(sh.heading) * sh.speed * dt;

        const seg = L / (SHARK_NODES - 1);
        const maxBend = 0.16;
        let prevAngle = sh.heading + Math.PI;
        for (let k = 1; k < SHARK_NODES; k++) {
          const px = nodes[(k - 1) * 2];
          const py = nodes[(k - 1) * 2 + 1];
          let angle = Math.atan2(nodes[k * 2 + 1] - py, nodes[k * 2] - px);
          angle = prevAngle + clamp(angleDiff(prevAngle, angle), -maxBend, maxBend);
          nodes[k * 2] = px + Math.cos(angle) * seg;
          nodes[k * 2 + 1] = py + Math.sin(angle) * seg;
          prevAngle = angle;
        }
        continue;
      }

      sh.hunger = Math.min(1, sh.hunger + dt * 0.015);

      let dx = Math.cos(sh.heading);
      let dy = Math.sin(sh.heading);

      sh.wander = clamp(sh.wander + (Math.random() - 0.5) * dt * 1.2, -0.75, 0.75);
      dx += Math.cos(sh.heading + sh.wander) * 0.35;
      dy += Math.sin(sh.heading + sh.wander) * 0.35;

      if (time >= sh.retargetAt) {
        sh.target = this.findPrey(sh);
        sh.retargetAt = time + 0.45;
      }
      const t = sh.target;
      let hunting = false;
      let closing = 0;
      if (t && t.alive && sh.hunger > 0.3) {
        const tx = t.x + t.vx * 0.35 - hx;
        const ty = t.y + t.vy * 0.35 - hy;
        const d = Math.hypot(tx, ty) || 1;
        const w = 1.4 + 2.6 * sh.hunger;
        dx += (tx / d) * w;
        dy += (ty / d) * w;
        hunting = true;
        closing = clamp(1 - d / (L * 0.9), 0, 1);
      } else {
        const rx = (hx - cxW) / Math.max(0.5, W / Math.max(1, minSide));
        const ry = hy - cyW;
        const r = Math.hypot(rx, ry) || 1;
        const radius = sh.orbitRadius * (1 + 0.15 * Math.sin(time * 0.05 + sh.id));
        const radial = clamp((radius - r) / Math.max(1, radius), -1, 1);
        dx += ((-ry / r) * sh.orbitDir + (rx / r) * radial * 0.9) * 0.55;
        dy += ((rx / r) * sh.orbitDir + (ry / r) * radial * 0.9) * 0.55;
      }

      for (const other of sharks) {
        if (other === sh) continue;
        for (let k = 0; k < SHARK_NODES; k += 4) {
          const ox = hx - other.nodes[k * 2];
          const oy = hy - other.nodes[k * 2 + 1];
          const d = Math.hypot(ox, oy);
          const range = (L + other.length) * 0.45;
          if (d < range && d > 1e-3) {
            const w = (1 - d / range) * 3;
            dx += (ox / d) * w;
            dy += (oy / d) * w;
          }
        }
      }

      const ex = (hx - cxW) / Math.max(1, W * 0.3);
      const ey = (hy - cyW) / Math.max(1, H * 0.16);
      const e2 = ex * ex + ey * ey;
      if (this.clearCentre && e2 < 1) {
        const e = Math.sqrt(e2) || 1e-3;
        const w = (1 - e) * (hunting ? 1 : 2.5);
        dx += (ex / e) * w;
        dy += (ey / e) * w;
      }

      const inset = this.insetFor(L);
      if (this.contain) {
        const band = L * 0.65;
        let minX = hx;
        let maxX = hx;
        let minY = hy;
        let maxY = hy;
        for (let k = 1; k < SHARK_NODES; k++) {
          const x = nodes[k * 2];
          const y = nodes[k * 2 + 1];
          if (x < minX) minX = x;
          else if (x > maxX) maxX = x;
          if (y < minY) minY = y;
          else if (y > maxY) maxY = y;
        }
        let px = 0;
        let py = 0;
        if (minX - inset < band) px += 1 - (minX - inset) / band;
        if (W - inset - maxX < band) px -= 1 - (W - inset - maxX) / band;
        if (minY - inset < band) py += 1 - (minY - inset) / band;
        if (H - inset - maxY < band) py -= 1 - (H - inset - maxY) / band;
        const m = Math.hypot(px, py);
        if (m > 1e-3) {
          const w = Math.sqrt(Math.min(1, m)) * 8;
          dx += (px / m) * w;
          dy += (py / m) * w;
        }
      } else {
        const over = Math.max(-hx, hx - W, -hy, hy - H);
        if (over > -L * 0.05) {
          const w = clamp((over + L * 0.05) / (L * 0.35), 0, 1) * 3.5;
          const toX = cxW - hx;
          const toY = cyW - hy;
          const d = Math.hypot(toX, toY) || 1;
          dx += (toX / d) * w;
          dy += (toY / d) * w;
        }
      }

      const desired = Math.atan2(dy, dx);
      const agility = Math.min(hunting ? 0.55 + closing * 0.25 : 0.36, sh.speed / (L * 0.32));
      const maxTurn = agility * dt;
      const turned = clamp(angleDiff(sh.heading, desired), -maxTurn, maxTurn);
      sh.heading += turned;
      sh.turn += (turned / dt - sh.turn) * Math.min(1, dt * 2.2);

      const targetSpeed = hunting ? cruise * (1.06 + closing * 0.14) : cruise;
      sh.speed += (targetSpeed - sh.speed) * Math.min(1, dt * 0.85);
      sh.phase += dt * (0.85 + sh.speed / 44);

      nodes[0] += Math.cos(sh.heading) * sh.speed * dt;
      nodes[1] += Math.sin(sh.heading) * sh.speed * dt;
      if (this.contain) {
        nodes[0] = clamp(nodes[0], inset, W - inset);
        nodes[1] = clamp(nodes[1], inset, H - inset);
      }

      const seg = L / (SHARK_NODES - 1);
      const maxBend = 0.16;
      let prevAngle = sh.heading + Math.PI;
      for (let k = 1; k < SHARK_NODES; k++) {
        const px = nodes[(k - 1) * 2];
        const py = nodes[(k - 1) * 2 + 1];
        let angle = Math.atan2(nodes[k * 2 + 1] - py, nodes[k * 2] - px);
        angle = prevAngle + clamp(angleDiff(prevAngle, angle), -maxBend, maxBend);
        nodes[k * 2] = px + Math.cos(angle) * seg;
        nodes[k * 2 + 1] = py + Math.sin(angle) * seg;
        prevAngle = angle;
      }
      if (this.contain) this.fitInFrame(nodes, inset);

      if (sh.hunger > 0.15) {
        const mouthR = L * 0.05 + 8;
        const mx = nodes[0];
        const my = nodes[1];
        for (const f of this.fish) {
          if (!f.alive) continue;
          if ((f.x - mx) ** 2 + (f.y - my) ** 2 < mouthR * mouthR) {
            f.alive = false;
            f.respawnAt = time + rand(3, 8);
            sh.hunger = Math.max(0, sh.hunger - 0.16);
            this.events.push({ kind: 'eat', x: f.x, y: f.y });
          }
        }
      }
    }
  }

  findPrey(sh) {
    const range = sh.length * 0.9 + 160;
    const hx = sh.nodes[0];
    const hy = sh.nodes[1];
    const fx = Math.cos(sh.heading);
    const fy = Math.sin(sh.heading);
    const inset = this.contain ? this.insetFor(sh.length) : 0;
    let best = null;
    let bestScore = Infinity;
    let currentScore = Infinity;

    for (const f of this.fish) {
      if (!f.alive) continue;
      if (inset && (f.x < inset || f.x > this.width - inset || f.y < inset || f.y > this.height - inset)) continue;
      const dx = f.x - hx;
      const dy = f.y - hy;
      const d = Math.hypot(dx, dy);
      if (d > range || d < 1e-3) continue;
      const cos = (dx * fx + dy * fy) / d;
      if (cos < 0.2) continue;
      const crowd = this.bucketCount[this.bucketOf(f.x, f.y)];
      const score = d * (1 + (1 - cos) * 0.8) * (1 + crowd * 0.07);
      if (score < bestScore) {
        bestScore = score;
        best = f;
      }
      if (f === sh.target) currentScore = score;
    }
    if (sh.target && currentScore < bestScore * 1.3) return sh.target;
    return best;
  }

  respawn() {
    const { time, width: W, height: H } = this;
    const due = [];
    for (const f of this.fish) if (!f.alive && f.respawnAt <= time) due.push(f);
    if (due.length === 0) return;
    if (due.length < 6 && time - this.lastSpawn < 9) return;
    this.lastSpawn = time;

    const side = randInt(0, 3);
    const along = rand(0.15, 0.85);
    const x = side === 0 ? -20 : side === 1 ? W + 20 : along * W;
    const y = side === 2 ? -20 : side === 3 ? H + 20 : along * H;
    const inward = Math.atan2(H / 2 - y, W / 2 - x) + rand(-0.5, 0.5);
    const species = pickSpecies();
    const sp = SPECIES[species];
    const millDir = Math.random() < 0.5 ? 1 : -1;
    for (const f of due.slice(0, sp.schoolSize[1])) {
      f.alive = true;
      f.species = species;
      f.alarm = 0;
      f.turn = 0;
      f.millDir = millDir;
      f.x = x + rand(-1, 1) * this.perception;
      f.y = y + rand(-1, 1) * this.perception;
      f.vx = Math.cos(inward) * sp.cruise * 1.4;
      f.vy = Math.sin(inward) * sp.cruise * 1.4;
    }
  }
}
