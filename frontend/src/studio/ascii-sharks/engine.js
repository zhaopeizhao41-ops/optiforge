/**
 * Fixed-timestep OceanEngine lifecycle controller ported from stackedlol/ascii-sharks.
 * Copyright (c) 2026 drewdi (MIT License)
 */
import { AsciiRenderer } from './renderer.js';
import { World } from './world.js';

const STEP = 1 / 60;
const MAX_STEPS = 8;

export class OceanEngine {
  constructor(canvas, sharks, options = {}) {
    this.canvas = canvas;
    this.world = new World(
      sharks,
      options.fish,
      options.clearCentre ?? true,
      options.contain ?? false,
    );
    this.renderer = new AsciiRenderer(canvas);
    this.renderer.setFontFamily(options.fontFamily || getComputedStyle(canvas).fontFamily);
    this.renderer.setTheme(options.theme ?? 'light');
    this.renderer.stage = options.stage ?? 'full';
    if (typeof options.sharkOpacity === 'number') {
      this.renderer.sharkOpacity = options.sharkOpacity;
    }

    this.still = Boolean(options.still);
    this.pointer = options.pointer ?? true;
    this.onDeparted = options.onDeparted ?? null;

    this.raf = 0;
    this.last = 0;
    this.acc = 0;
    this.departStartMs = 0;
    this.departTimer = 0;
    this.visible = true;
    this.disposed = false;
    this.reducedMotion = typeof window !== 'undefined' && window.matchMedia
      ? window.matchMedia('(prefers-reduced-motion: reduce)')
      : { matches: false, addEventListener() {}, removeEventListener() {} };

    this.onMotionPreference = () => {
      if (this.frozen) {
        cancelAnimationFrame(this.raf);
        this.drawStill();
      } else {
        this.schedule();
      }
    };

    this.toLocal = (e) => {
      const rect = this.canvas.getBoundingClientRect();
      const x = e.clientX - rect.left;
      const y = e.clientY - rect.top;
      const inside = x >= 0 && y >= 0 && x <= rect.width && y <= rect.height;
      return { x, y, inside };
    };

    this.onPointerMove = (e) => {
      const { x, y, inside } = this.toLocal(e);
      const p = this.world.pointer;
      p.x = x;
      p.y = y;
      p.active = inside && e.pointerType !== 'touch';
    };

    this.onPointerDown = (e) => {
      const { x, y, inside } = this.toLocal(e);
      if (inside && !this.frozen && !this.world.departing) this.world.splash(x, y);
    };

    this.onPointerLeave = () => {
      this.world.pointer.active = false;
    };

    this.frame = (now) => {
      if (this.disposed) return;
      const dt = Math.min(0.1, (now - this.last) / 1000);
      this.last = now;
      this.acc += dt;
      let steps = 0;
      while (this.acc >= STEP && steps < MAX_STEPS) {
        this.world.step(STEP);
        this.acc -= STEP;
        steps++;
      }
      if (steps === MAX_STEPS) this.acc = 0;

      if (
        this.world.departing &&
        (this.world.allCleared() || (this.departStartMs > 0 && now - this.departStartMs >= 950))
      ) {
        clearTimeout(this.departTimer);
        this.departTimer = 0;
        this.renderer.clear();
        this.raf = 0;
        this.onDeparted?.();
        return;
      }

      this.renderer.render(this.world, dt);
      this.raf = requestAnimationFrame(this.frame);
    };

    this.resizeObserver = typeof ResizeObserver !== 'undefined'
      ? new ResizeObserver(() => this.resize())
      : null;
    this.resizeObserver?.observe(canvas);

    this.intersectionObserver = typeof IntersectionObserver !== 'undefined'
      ? new IntersectionObserver(([entry]) => {
          this.visible = Boolean(entry?.isIntersecting);
          this.schedule();
        })
      : null;
    this.intersectionObserver?.observe(canvas);

    this.reducedMotion.addEventListener?.('change', this.onMotionPreference);
    if (this.pointer && typeof window !== 'undefined') {
      window.addEventListener('pointermove', this.onPointerMove, { passive: true });
      window.addEventListener('pointerdown', this.onPointerDown, { passive: true });
      document.documentElement.addEventListener('pointerleave', this.onPointerLeave);
      window.addEventListener('blur', this.onPointerLeave);
    }

    this.resize();
    this.schedule();
  }

  get frozen() {
    return this.still || Boolean(this.reducedMotion?.matches);
  }

  setTheme(theme) {
    this.renderer.setTheme(theme);
    if (this.frozen && !this.disposed) this.drawStill();
  }

  setDeparting(flag) {
    const next = Boolean(flag);
    clearTimeout(this.departTimer);
    this.departTimer = 0;
    this.departStartMs = next ? (typeof performance !== 'undefined' ? performance.now() : Date.now()) : 0;
    this.world.setDeparting(next);
    if (next && this.frozen && !this.disposed) {
      this.renderer.clear();
      this.onDeparted?.();
      return;
    }
    if (next && !this.disposed) {
      this.departTimer = setTimeout(() => {
        if (this.disposed || !this.world.departing) return;
        cancelAnimationFrame(this.raf);
        this.raf = 0;
        this.renderer.clear();
        this.onDeparted?.();
      }, 1100);
    }
    if (!this.raf && this.visible && !this.frozen && !this.disposed) {
      this.schedule();
    }
  }

  resize() {
    const rect = this.canvas.getBoundingClientRect();
    if (rect.width < 1 || rect.height < 1) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    this.renderer.resize(rect.width, rect.height, dpr);
    this.world.resize(rect.width, rect.height, this.renderer.cellWidth, this.renderer.cellHeight);
    if (this.frozen) this.drawStill();
  }

  schedule() {
    cancelAnimationFrame(this.raf);
    this.raf = 0;
    if (this.disposed || !this.visible || this.frozen) return;
    this.last = performance.now();
    this.raf = requestAnimationFrame(this.frame);
  }

  drawStill() {
    if (this.world.time < 4) {
      for (let i = 0; i < 240; i++) this.world.step(STEP);
    }
    this.renderer.render(this.world, STEP);
  }

  destroy() {
    this.disposed = true;
    clearTimeout(this.departTimer);
    this.departTimer = 0;
    cancelAnimationFrame(this.raf);
    this.raf = 0;
    this.resizeObserver?.disconnect();
    this.intersectionObserver?.disconnect();
    this.reducedMotion.removeEventListener?.('change', this.onMotionPreference);
    if (this.pointer && typeof window !== 'undefined') {
      window.removeEventListener('pointermove', this.onPointerMove);
      window.removeEventListener('pointerdown', this.onPointerDown);
      document.documentElement.removeEventListener('pointerleave', this.onPointerLeave);
      window.removeEventListener('blur', this.onPointerLeave);
    }
  }
}
