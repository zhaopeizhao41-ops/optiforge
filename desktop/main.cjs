const { app, BrowserWindow, Menu, dialog, ipcMain, nativeImage, nativeTheme, screen, shell } = require('electron');
const { spawn, execFileSync } = require('node:child_process');
const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');

if (process.platform === 'win32' && typeof app.setAppUserModelId === 'function') {
  app.setAppUserModelId('com.optiforge.studio');
}

function resolveAppIconPath() {
  const candidates = process.platform === 'win32'
    ? [path.join(__dirname, 'icon.ico'), path.join(__dirname, 'icon.png')]
    : [path.join(__dirname, 'icon.png'), path.join(__dirname, 'icon.ico')];
  return candidates.find((p) => fs.existsSync(p)) || undefined;
}

const WORKTREE_ROOT = path.resolve(__dirname, '..');
const MAIN_VENV_PYTHON = 'd:\\optiforge\\.venv\\Scripts\\python.exe';
const LOCAL_VENV_PYTHON = path.join(WORKTREE_ROOT, '.venv', 'Scripts', 'python.exe');
const OPTILAND_VENV_PYTHON = 'D:\\optiland\\.venv\\Scripts\\python.exe';
const SIBLING_OPTILAND_PYTHON = path.resolve(WORKTREE_ROOT, '..', 'optiland', '.venv', 'Scripts', 'python.exe');

const TITLEBAR_THEMES = {
  dark: { color: '#0d0f12', symbolColor: '#e6eaf0', height: 42 },
  light: { color: '#fafafb', symbolColor: '#14171a', height: 42 },
};

if (
  process.argv.includes('--smoke-test')
  || process.argv.includes('--capture-dir')
  || process.env.OPTIFORGE_DISABLE_GPU === '1'
) {
  app.disableHardwareAcceleration();
}

function resolvePython(opts) {
  const candidates = opts && opts.engine === 'optiland'
    ? [
      process.env.OPTIFORGE_OPTILAND_PYTHON,
      process.env.OPTIFORGE_PYTHON,
      OPTILAND_VENV_PYTHON,
      SIBLING_OPTILAND_PYTHON,
      MAIN_VENV_PYTHON,
      LOCAL_VENV_PYTHON,
    ]
    : [process.env.OPTIFORGE_PYTHON, MAIN_VENV_PYTHON, LOCAL_VENV_PYTHON];
  for (const candidate of candidates) {
    if (candidate && fs.existsSync(candidate)) return candidate;
  }
  return 'python';
}

function parseCliArgs(argv) {
  const args = argv.slice(app.isPackaged ? 1 : 2);
  const out = {
    demo: false,
    workflowOnly: false,
    smokeTest: false,
    model: null,
    captureDir: null,
    engine: 'zemax',
    agfDirs: [],
  };
  for (let i = 0; i < args.length; i++) {
    const token = args[i];
    if (token === '--demo') out.demo = true;
    else if (token === '--workflow-only') out.workflowOnly = true;
    else if (token === '--smoke-test') out.smokeTest = true;
    else if (token === '--model' && i + 1 < args.length) out.model = args[++i];
    else if (token === '--capture-dir' && i + 1 < args.length) out.captureDir = args[++i];
    else if (token === '--engine' && i + 1 < args.length) out.engine = args[++i];
    else if (token === '--agf-dir' && i + 1 < args.length) out.agfDirs.push(args[++i]);
  }
  return out;
}

function checkHealth(url) {
  return new Promise((resolve) => {
    const req = http.get(`${url}/api/health`, (res) => {
      res.resume();
      resolve(res.statusCode === 200);
    });
    req.on('error', () => resolve(false));
    req.setTimeout(1500, () => {
      req.destroy();
      resolve(false);
    });
  });
}

let backendProc = null;
let backendUrl = null;
let backendServiceFile = null;
let backendOwnsIsolatedServiceFile = false;
let mainWindow = null;
let cliOptions = parseCliArgs(process.argv);

const IS_ISOLATED_RUN = Boolean(cliOptions.smokeTest || cliOptions.captureDir || cliOptions.demo);
if (IS_ISOLATED_RUN) {
  const isolatedTag = cliOptions.smokeTest || cliOptions.captureDir ? `smoke-${process.pid}` : 'demo';
  app.setPath('userData', path.join(app.getPath('temp'), `optiforge-studio-${isolatedTag}`));
} else {
  const gotSingleLock = app.requestSingleInstanceLock({ model: cliOptions.model || null });
  if (!gotSingleLock) {
    app.exit(0);
  } else {
    app.on('second-instance', (_event, secondArgv, _workingDir, additionalData) => {
      if (mainWindow && !mainWindow.isDestroyed()) {
        if (mainWindow.isMinimized()) mainWindow.restore();
        mainWindow.show();
        mainWindow.focus();
        const secondOpts = parseCliArgs(secondArgv || []);
        const nextModel = (additionalData && additionalData.model) || secondOpts.model;
        if (nextModel) {
          const resolvedModel = path.resolve(nextModel);
          mainWindow.webContents.executeJavaScript(
            `window.dispatchEvent(new CustomEvent('optiforge-desktop-open', { detail: ${JSON.stringify(resolvedModel)} }))`,
          ).catch(() => {});
        }
      }
    });
  }
}

function cleanupServiceFile() {
  if (!backendServiceFile) return;
  try {
    if (backendOwnsIsolatedServiceFile) {
      fs.rmSync(backendServiceFile, { force: true });
    } else if (backendUrl && fs.existsSync(backendServiceFile)) {
      const raw = JSON.parse(fs.readFileSync(backendServiceFile, 'utf8'));
      if (raw && raw.url === backendUrl) {
        fs.rmSync(backendServiceFile, { force: true });
      }
    }
  } catch { /* ignore */ }
  backendServiceFile = null;
  backendOwnsIsolatedServiceFile = false;
}

function stopBackend() {
  if (backendProc && !backendProc.killed) {
    const pid = backendProc.pid;
    backendProc = null;
    if (pid) {
      if (process.platform === 'win32') {
        try {
          execFileSync('taskkill', ['/pid', String(pid), '/T', '/F'], { stdio: 'ignore' });
        } catch { /* already exited */ }
      } else {
        try { process.kill(pid, 'SIGTERM'); } catch { /* ignore */ }
      }
    }
  }
  cleanupServiceFile();
}

function startBackend(opts) {
  return new Promise((resolve, reject) => {
    const py = resolvePython(opts);
    const pyArgs = ['-B', path.join(WORKTREE_ROOT, 'workbench_v2.py'), '--desktop', '--port', '0'];
    if (opts.engine && opts.engine !== 'zemax') pyArgs.push('--engine', opts.engine);
    if (Array.isArray(opts.agfDirs)) {
      for (const dir of opts.agfDirs) {
        if (dir) pyArgs.push('--agf-dir', dir);
      }
    }
    if (opts.demo) {
      pyArgs.push('--demo');
      backendServiceFile = null;
      backendOwnsIsolatedServiceFile = false;
    } else if (opts.smokeTest || opts.captureDir) {
      const isolatedSvc = path.join(WORKTREE_ROOT, 'output', 'workbench_service', `smoke-${process.pid}.json`);
      pyArgs.push('--service-file', isolatedSvc);
      backendServiceFile = isolatedSvc;
      backendOwnsIsolatedServiceFile = true;
    } else {
      backendServiceFile = path.join(WORKTREE_ROOT, 'output', 'workbench_service', 'service.json');
      backendOwnsIsolatedServiceFile = false;
    }
    if (opts.workflowOnly) pyArgs.push('--workflow-only');
    if (opts.model) pyArgs.push('--model', opts.model);

    const env = { ...process.env };
    delete env.OPTIFORGE_SERVICE_URL;
    const child = spawn(py, pyArgs, {
      cwd: WORKTREE_ROOT,
      env,
      stdio: ['ignore', 'pipe', 'pipe'],
      windowsHide: true,
    });
    backendProc = child;

    let settled = false;
    let stderrBuf = '';
    let stdoutBuf = '';
    const timeout = setTimeout(() => {
      if (!settled) {
        settled = true;
        reject(new Error(`OptiForge backend startup timed out.\n${stderrBuf}`));
      }
    }, 30000);

    child.stdout.on('data', async (chunk) => {
      stdoutBuf += chunk.toString('utf8');
      const match = stdoutBuf.match(/OPTIFORGE_READY_URL=(http:\/\/127\.0\.0\.1:\d+)/);
      if (match && !settled) {
        const url = match[1];
        for (let attempt = 0; attempt < 25; attempt++) {
          if (await checkHealth(url)) {
            settled = true;
            clearTimeout(timeout);
            backendUrl = url;
            resolve(url);
            return;
          }
          await new Promise((r) => setTimeout(r, 120));
        }
      }
    });

    child.stderr.on('data', (chunk) => {
      stderrBuf += chunk.toString('utf8');
      if (stderrBuf.length > 4000) stderrBuf = stderrBuf.slice(-4000);
    });

    child.on('exit', (code) => {
      if (!settled) {
        settled = true;
        clearTimeout(timeout);
        reject(new Error(`Backend exited early with code ${code}.\n${stderrBuf}`));
      }
    });
  });
}

function applyWindowTheme(win, themeName) {
  const t = themeName === 'dark' ? TITLEBAR_THEMES.dark : TITLEBAR_THEMES.light;
  try {
    win.setBackgroundColor(t.color);
    if (process.platform !== 'darwin' && typeof win.setTitleBarOverlay === 'function') {
      win.setTitleBarOverlay(t);
    }
  } catch { /* ignore unsupported platforms */ }
}

function windowStatePath() {
  return path.join(app.getPath('userData'), 'window-state.json');
}

function isVisibleOnDisplay(bounds, workArea) {
  const overlapW = Math.min(bounds.x + bounds.width, workArea.x + workArea.width) - Math.max(bounds.x, workArea.x);
  const overlapH = Math.min(bounds.y + bounds.height, workArea.y + workArea.height) - Math.max(bounds.y, workArea.y);
  return overlapW >= 120 && overlapH >= 80;
}

function loadWindowState(opts) {
  const fallback = { width: 1440, height: 900 };
  if (opts?.smokeTest || opts?.captureDir) return fallback;
  try {
    const raw = fs.readFileSync(windowStatePath(), 'utf8');
    const data = JSON.parse(raw);
    let width = Math.max(1080, Math.min(3840, Number(data?.width) || 1440));
    let height = Math.max(680, Math.min(2160, Number(data?.height) || 900));
    const displays = typeof screen?.getAllDisplays === 'function' ? screen.getAllDisplays() : [];
    const out = { width, height };
    if (Number.isFinite(data?.x) && Number.isFinite(data?.y)) {
      const candidate = { x: Math.round(data.x), y: Math.round(data.y), width, height };
      const matched = displays.find((d) => d?.workArea && isVisibleOnDisplay(candidate, d.workArea));
      if (matched) {
        const wa = matched.workArea;
        out.width = Math.min(width, Math.max(1080, wa.width));
        out.height = Math.min(height, Math.max(680, wa.height));
        out.x = Math.max(wa.x, Math.min(candidate.x, wa.x + wa.width - 120));
        out.y = Math.max(wa.y, Math.min(candidate.y, wa.y + wa.height - 80));
      }
    }
    return out;
  } catch {
    return fallback;
  }
}

function saveWindowState(win, opts) {
  if (!win || win.isDestroyed() || opts?.smokeTest || opts?.captureDir) return;
  try {
    const b = win.getNormalBounds();
    fs.mkdirSync(path.dirname(windowStatePath()), { recursive: true });
    fs.writeFileSync(windowStatePath(), JSON.stringify({ x: b.x, y: b.y, width: b.width, height: b.height }), 'utf8');
  } catch { /* ignore */ }
}

function resolveWindowTitle(opts) {
  if (opts?.demo) return 'OptiForge Studio · Demo';
  if (opts?.workflowOnly) return 'OptiForge Studio · Workflow';
  if (opts?.engine === 'optiland') return 'OptiForge Studio · Optiland';
  return 'OptiForge Studio · Zemax';
}

function createWindow(url, opts) {
  const initialTheme = nativeTheme.shouldUseDarkColors ? TITLEBAR_THEMES.dark : TITLEBAR_THEMES.light;
  const savedBounds = loadWindowState(opts);
  const appIconPath = resolveAppIconPath();
  const win = new BrowserWindow({
    ...savedBounds,
    minWidth: 1080,
    minHeight: 680,
    show: false,
    title: resolveWindowTitle(opts),
    ...(appIconPath ? { icon: appIconPath } : {}),
    backgroundColor: initialTheme.color,
    titleBarStyle: 'hidden',
    ...(process.platform !== 'darwin' ? { titleBarOverlay: initialTheme } : {}),
    webPreferences: {
      preload: path.join(__dirname, 'preload.cjs'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });
  if (appIconPath) {
    try {
      const iconImg = nativeImage.createFromPath(appIconPath);
      if (!iconImg.isEmpty()) win.setIcon(iconImg);
    } catch { /* ignore */ }
  }

  win.on('close', () => saveWindowState(win, opts));

  Menu.setApplicationMenu(null);

  // Restrict navigation strictly to the local workbench backend origin (guards against file:// drop navigation)
  let allowedOrigin = null;
  try { allowedOrigin = new URL(url).origin; } catch { /* ignore */ }
  win.webContents.on('will-navigate', (event, targetUrl) => {
    try {
      if (allowedOrigin && new URL(targetUrl).origin === allowedOrigin) return;
    } catch { /* fall through and block */ }
    event.preventDefault();
  });
  win.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));

  if (!opts.smokeTest) {
    win.once('ready-to-show', () => {
      win.show();
      win.focus();
    });
  }

  win.webContents.on('before-input-event', (event, input) => {
    if (input.type !== 'keyDown') return;
    if ((input.control || input.meta) && input.key.toLowerCase() === 'o') {
      event.preventDefault();
      const allowJson = cliOptions?.engine === 'optiland';
      dialog.showOpenDialog(win, {
        title: allowJson ? '选择光学模型 (.zmx / .zos / .json)' : '选择 Zemax 光学模型',
        properties: ['openFile'],
        filters: [{
          name: allowJson ? 'Optical Models (Zemax / Optiland JSON)' : 'Zemax Optical Models',
          extensions: allowJson ? ['zmx', 'zos', 'json'] : ['zmx', 'zos'],
        }],
      }).then((res) => {
        if (!res.canceled && res.filePaths[0]) {
          win.webContents.executeJavaScript(
            `window.dispatchEvent(new CustomEvent('optiforge-desktop-open', { detail: ${JSON.stringify(res.filePaths[0])} }))`,
          ).catch(() => {});
        }
      }).catch(() => {});
    } else if (input.key === 'F12' || ((input.control || input.meta) && input.shift && input.key.toLowerCase() === 'i')) {
      event.preventDefault();
      win.webContents.toggleDevTools();
    } else if ((input.control || input.meta) && input.key.toLowerCase() === 'r') {
      event.preventDefault();
      win.webContents.reload();
    }
  });

  win.loadURL(url);
  mainWindow = win;
  return win;
}

ipcMain.handle('optiforge:open-model-dialog', async () => {
  if (!mainWindow) return null;
  const allowJson = cliOptions?.engine === 'optiland';
  const res = await dialog.showOpenDialog(mainWindow, {
    title: allowJson ? '选择光学模型 (.zmx / .zos / .json)' : '选择 Zemax 光学模型',
    properties: ['openFile'],
    filters: [{
      name: allowJson ? 'Optical Models (Zemax / Optiland JSON)' : 'Zemax Optical Models',
      extensions: allowJson ? ['zmx', 'zos', 'json'] : ['zmx', 'zos'],
    }],
  });
  return res.canceled ? null : res.filePaths[0] || null;
});

ipcMain.handle('optiforge:open-in-explorer', async (_event, targetPath) => {
  if (typeof targetPath !== 'string' || !targetPath) return false;
  const resolved = path.resolve(targetPath);
  const allowedRoots = [path.join(WORKTREE_ROOT, 'output'), path.join(require('node:os').tmpdir())];
  const inside = allowedRoots.some((root) => {
    const r = path.resolve(root);
    return resolved === r || resolved.startsWith(r + path.sep);
  });
  if (!inside || !fs.existsSync(resolved)) return false;
  if (fs.statSync(resolved).isDirectory()) {
    await shell.openPath(resolved);
  } else {
    shell.showItemInFolder(resolved);
  }
  return true;
});

ipcMain.handle('optiforge:set-titlebar-theme', async (_event, themeName) => {
  if (mainWindow) applyWindowTheme(mainWindow, themeName);
  return true;
});

ipcMain.handle('optiforge:get-info', async () => ({
  appVersion: app.getVersion(),
  backendUrl,
  demoMode: Boolean(cliOptions?.demo),
  engine: cliOptions?.demo ? 'demo' : (cliOptions?.workflowOnly ? 'workflow_only' : (cliOptions?.engine || 'zemax')),
  platform: process.platform,
}));

async function captureDesktopScreenshots(win, dir) {
  fs.mkdirSync(dir, { recursive: true });
  // Ensure the window has an active compositor surface so capturePage() resolves promptly on Windows.
  if (!win.isVisible()) win.showInactive();
  const saveShot = async (filename) => {
    const img = await win.webContents.capturePage();
    fs.writeFileSync(path.join(dir, filename), img.toPNG());
  };
  const checks = {};

  // 1. Porcelain Light + Chinese + 2D Viewport Parity (Rays + Barrel Clearance + Field Toggle + Surface Hover Readout)
  await win.webContents.executeJavaScript(`(() => {
    const root = document.getElementById('optiforge-soft-studio');
    if (root && root.dataset.theme === 'dark') document.querySelector('[data-action="toggle-theme"]')?.click();
    const raysBtn = document.querySelector('[data-action="toggle-rays"]');
    if (raysBtn && raysBtn.getAttribute('aria-pressed') !== 'true') raysBtn.click();
    document.querySelector('[data-viewport-mode="2d"]')?.click();
  })()`);
  await new Promise((r) => setTimeout(r, 900));
  await win.webContents.executeJavaScript(`(() => {
    const bBtn = document.querySelector('[data-action="toggle-2d-barrel"]');
    if (bBtn && bBtn.getAttribute('aria-pressed') !== 'true') bBtn.click();
    const hit = document.querySelector('.trace-scene [data-surface-index="1"]');
    if (hit) {
      const r = hit.getBoundingClientRect();
      hit.dispatchEvent(new PointerEvent('pointerover', { bubbles: true, clientX: r.left + r.width * 0.5, clientY: r.top + r.height * 0.5 }));
      hit.dispatchEvent(new PointerEvent('pointermove', { bubbles: true, clientX: r.left + r.width * 0.5, clientY: r.top + r.height * 0.5 }));
    }
  })()`);
  await new Promise((r) => setTimeout(r, 350));
  checks.layout2dParity = await win.webContents.executeJavaScript(`(() => {
    const hasBarrel = Boolean(document.querySelector('[data-testid="scene-2d-barrel-overlay"]'));
    const hasHoverReadout = Boolean(document.querySelector('[data-testid="scene-2d-hover-readout"]'));
    const hoverText = document.querySelector('[data-testid="scene-2d-hover-readout"]')?.textContent?.trim() || '';
    const fieldBtns = document.querySelectorAll('[data-testid="scene-2d-field-toggles"] button').length;
    const hasParaxialInspector = Boolean(document.querySelector('[data-testid="inspector-paraxial-card"]'));
    return { hasBarrel, hasHoverReadout, hoverText, fieldBtns, hasParaxialInspector };
  })()`);
  await saveShot('01_layout_2d_parity_light.png');

  // 2. Switch to 3D Cutaway -> Live front/back dome click test -> Wireframe pick -> Wheel zoom -> Obsidian Dark + LDE + Agent Drawer + '/' slash menu
  await win.webContents.executeJavaScript(`(() => {
    document.querySelector('[data-viewport-mode="3d"]')?.click();
  })()`);
  await new Promise((r) => setTimeout(r, 550));
  // Switch to YZ Side preset in 3D Solid mode and perform real pointer sweep + click asserting distinct S1 vs S2 selection
  await win.webContents.executeJavaScript(`(() => {
    document.querySelector('[data-3d-mode="solid"]')?.click();
    document.querySelector('[data-3d-preset="side_yz"]')?.click();
  })()`);
  await new Promise((r) => setTimeout(r, 320));
  checks.layout3dFrontBackPick = await win.webContents.executeJavaScript(`(async () => {
    const canvas = document.querySelector('[data-testid="optical-scene-3d"] canvas');
    if (!canvas) return { ok: false };
    const rect = canvas.getBoundingClientRect();
    let s1Pt = null;
    let s2Pt = null;
    for (let ix = 14; ix <= 48; ix++) {
      const cx = rect.left + rect.width * (ix / 100);
      const cy = rect.top + rect.height * 0.50;
      canvas.dispatchEvent(new PointerEvent('pointermove', { clientX: cx, clientY: cy, pointerId: 1, bubbles: true }));
      await new Promise((r) => setTimeout(r, 12));
      const txt = document.querySelector('[data-testid="scene-3d-hover-readout"]')?.textContent?.trim() || '';
      if (!s1Pt && txt.includes('S1 (S1–S2)')) s1Pt = { x: cx, y: cy, txt };
      if (!s2Pt && txt.includes('S2 (S1–S2)')) s2Pt = { x: cx, y: cy, txt };
      if (s1Pt && s2Pt) break;
    }
    let clickedS1 = '';
    let clickedS2 = '';
    const clickAt = async (pt) => {
      canvas.dispatchEvent(new PointerEvent('pointerdown', { button: 0, clientX: pt.x, clientY: pt.y, pointerId: 2, bubbles: true }));
      canvas.dispatchEvent(new PointerEvent('pointerup', { button: 0, clientX: pt.x, clientY: pt.y, pointerId: 2, bubbles: true }));
      await new Promise((r) => setTimeout(r, 100));
      return document.querySelector('aside[aria-label="Inspector"] .studio-picker-value')?.textContent?.trim() || '';
    };
    if (s1Pt) clickedS1 = await clickAt(s1Pt);
    if (s2Pt) clickedS2 = await clickAt(s2Pt);
    // Restore ISO + wireframe for next check
    document.querySelector('[data-3d-preset="iso"]')?.click();
    document.querySelector('[data-3d-mode="wireframe"]')?.click();
    return {
      foundS1Hover: Boolean(s1Pt),
      foundS2Hover: Boolean(s2Pt),
      s1Hover: s1Pt?.txt || '',
      s2Hover: s2Pt?.txt || '',
      clickedS1,
      clickedS2,
      distinctFrontBackClick: Boolean(s1Pt && s2Pt && clickedS1.startsWith('S1') && clickedS2.startsWith('S2')),
    };
  })()`);
  await new Promise((r) => setTimeout(r, 250));
  checks.layout3d = await win.webContents.executeJavaScript(`(() => {
    const canvas = document.querySelector('[data-testid="optical-scene-3d"] canvas');
    let wheelPrevented = false;
    if (canvas) {
      const rect = canvas.getBoundingClientRect();
      for (const fx of [0.22, 0.28, 0.34, 0.40]) {
        canvas.dispatchEvent(new PointerEvent('pointermove', { clientX: rect.left + rect.width * fx, clientY: rect.top + rect.height * 0.48, pointerId: 1, bubbles: true }));
      }
      const ev = new WheelEvent('wheel', { deltaY: -120, clientX: rect.left + rect.width * 0.4, clientY: rect.top + rect.height * 0.5, bubbles: true, cancelable: true });
      canvas.dispatchEvent(ev);
      wheelPrevented = ev.defaultPrevented;
    }
    const ctrl = document.querySelector('[data-testid="scene-3d-controls"]')?.getBoundingClientRect();
    const dock = document.querySelector('[data-action="toggle-lde"]')?.closest('.glass-surface')?.getBoundingClientRect();
    const overlapsDock = Boolean(ctrl && dock && !(ctrl.right < dock.left || ctrl.left > dock.right || ctrl.bottom < dock.top || ctrl.top > dock.bottom));
    const ghostShark = Boolean(document.querySelector('[data-testid="shark-status-pill"]'));
    return { wheelPrevented, overlapsDock, ghostShark, hasFieldToggles: Boolean(document.querySelector('[data-testid="scene-3d-field-toggles"]')), fieldBtnCount: document.querySelectorAll('[data-testid="scene-3d-field-toggles"] button').length };
  })()`);
  // Switch back to cutaway for crisp dark screenshot
  await win.webContents.executeJavaScript(`(() => {
    const cutBtn = [...document.querySelectorAll('[data-testid="scene-3d-controls"] button')].find((b) => /剖切|Cutaway/i.test(b.textContent || ''));
    cutBtn?.click();
  })()`);
  await new Promise((r) => setTimeout(r, 250));
  await win.webContents.executeJavaScript(`(() => {
    document.querySelector('[data-action="toggle-theme"]')?.click();
    const ldeBtn = document.querySelector('[data-action="toggle-lde"]');
    if (ldeBtn && ldeBtn.getAttribute('aria-pressed') !== 'true') ldeBtn.click();
    const agentBtn = document.querySelector('[data-action="toggle-agent"]');
    if (agentBtn && agentBtn.getAttribute('aria-pressed') !== 'true') agentBtn.click();
  })()`);
  await new Promise((r) => setTimeout(r, 650));
  const beforeResizeW = await win.webContents.executeJavaScript(`(() => {
    const handle = document.querySelector('[data-testid="agent-drawer-resizer"]');
    const beforeW = Math.round(handle?.parentElement?.getBoundingClientRect().width || 0);
    if (handle) {
      const r = handle.getBoundingClientRect();
      handle.dispatchEvent(new PointerEvent('pointerdown', { clientX: r.left, clientY: r.top + 40, pointerId: 1, bubbles: true }));
      window.dispatchEvent(new PointerEvent('pointermove', { clientX: r.left - 44, clientY: r.top + 40, pointerId: 1, bubbles: true }));
      window.dispatchEvent(new PointerEvent('pointerup', { clientX: r.left - 44, clientY: r.top + 40, pointerId: 1, bubbles: true }));
    }
    const ta = document.querySelector('textarea');
    if (ta) {
      const setter = Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, 'value').set;
      setter.call(ta, '/');
      ta.dispatchEvent(new Event('input', { bubbles: true }));
    }
    return beforeW;
  })()`);
  await new Promise((r) => setTimeout(r, 450));
  checks.drawerAndOverlapDark = await win.webContents.executeJavaScript(`(() => {
    const handle = document.querySelector('[data-testid="agent-drawer-resizer"]');
    const afterW = Math.round(handle?.parentElement?.getBoundingClientRect().width || 0);
    const topHud = document.querySelector('[data-testid="layout-top-hud-row"]')?.getBoundingClientRect();
    const ctrl3d = document.querySelector('[data-testid="scene-3d-controls"]')?.getBoundingClientRect();
    const dock = document.querySelector('[data-action="toggle-lde"]')?.closest('.glass-surface')?.getBoundingClientRect();
    const hudOverlaps3d = Boolean(topHud && ctrl3d && !(topHud.right <= ctrl3d.left + 1 || topHud.left >= ctrl3d.right - 1 || topHud.bottom <= ctrl3d.top + 1 || topHud.top >= ctrl3d.bottom - 1));
    const ctrlOverlapsDock = Boolean(ctrl3d && dock && !(ctrl3d.right <= dock.left + 1 || ctrl3d.left >= dock.right - 1 || ctrl3d.bottom <= dock.top + 1 || ctrl3d.top >= dock.bottom - 1));
    const slashCmds = [...document.querySelectorAll('[data-slash-cmd]')].map((el) => el.dataset.slashCmd);
    const hasExportButtons = Boolean(document.querySelector('[data-action="copy-optical-summary"]') && document.querySelector('[data-action="export-chat-md"]'));
    return { beforeW: ${beforeResizeW}, afterW, hudOverlaps3d, ctrlOverlapsDock, slashCmds, hasExportButtons };
  })()`);
  await saveShot('02_layout_3d_dark_lde_slash.png');

  // 3. Porcelain Light + close Agent & LDE + Analysis -> Per-Surface Paraxial Ray & Power Table
  await win.webContents.executeJavaScript(`(() => {
    document.querySelector('[data-action="toggle-theme"]')?.click();
    const agentBtn = document.querySelector('[data-action="toggle-agent"]');
    if (agentBtn && agentBtn.getAttribute('aria-pressed') === 'true') agentBtn.click();
    const ldeBtn = document.querySelector('[data-action="toggle-lde"]');
    if (ldeBtn && ldeBtn.getAttribute('aria-pressed') === 'true') ldeBtn.click();
    document.querySelector('[data-nav-view="analysis"]')?.click();
  })()`);
  await new Promise((r) => setTimeout(r, 450));
  await win.webContents.executeJavaScript(`(() => {
    document.querySelector('[data-analysis-tab="paraxial"]')?.click();
  })()`);
  await new Promise((r) => setTimeout(r, 500));
  checks.paraxial = await win.webContents.executeJavaScript(`({
    hasParaxialTable: Boolean(document.querySelector('[data-testid="analysis-paraxial-table"]')),
    rowCount: document.querySelectorAll('[data-testid="analysis-paraxial-table"] tbody tr').length
  })`);
  await saveShot('03_analysis_paraxial_light.png');

  // 4. Wavefront non-passive wheel zoom check (assert defaultPrevented + zoom increase + zero parent scroll) + English locale Overview Specs & SIM badge
  await win.webContents.executeJavaScript(`(() => {
    document.querySelector('[data-analysis-tab="wavefront"]')?.click();
  })()`);
  await new Promise((r) => setTimeout(r, 400));
  checks.wavefrontWheel = await win.webContents.executeJavaScript(`(async () => {
    const box = document.querySelector('[data-testid="wavefront-pupil-box"]');
    const scroller = document.querySelector('[data-view="analysis"]');
    if (!box) return { ok: false };
    const zoomBefore = Number(box.dataset.wfZoom || '1');
    const scrollBefore = scroller ? scroller.scrollTop : 0;
    const r = box.getBoundingClientRect();
    const ev = new WheelEvent('wheel', { deltaY: -120, clientX: r.left + 80, clientY: r.top + 80, bubbles: true, cancelable: true });
    box.dispatchEvent(ev);
    await new Promise((res) => setTimeout(res, 120));
    const zoomAfter = Number(box.dataset.wfZoom || '1');
    const scrollAfter = scroller ? scroller.scrollTop : 0;
    return {
      ok: ev.defaultPrevented && zoomAfter > zoomBefore && scrollBefore === scrollAfter,
      defaultPrevented: ev.defaultPrevented,
      zoomBefore,
      zoomAfter,
      scrollUnchanged: scrollBefore === scrollAfter,
    };
  })()`);
  await new Promise((r) => setTimeout(r, 200));
  await win.webContents.executeJavaScript(`(() => {
    document.querySelector('[data-action="toggle-locale"]')?.click();
    document.querySelector('[data-analysis-tab="overview"]')?.click();
  })()`);
  await new Promise((r) => setTimeout(r, 550));
  checks.analysisOverviewEn = await win.webContents.executeJavaScript(`({
    hasSpecsCard: Boolean(document.querySelector('[data-testid="analysis-specs-card"]')),
    engineBadge: document.querySelector('[data-testid="analysis-engine-badge"]')?.textContent?.trim() || '',
    hasNativeFieldScan: document.body.innerText.includes('native +Y field scan'),
    hasSimulatedFieldScan: document.body.innerText.includes('simulated +Y field scan')
  })`);
  await saveShot('04_analysis_overview_en_clean.png');

  // 5. English + Dark Theme -> Quantitative Analysis A/B Revision Comparison modal (assert SIM provenance, zero native mislabel, zero CJK leak)
  await win.webContents.executeJavaScript(`(() => {
    document.querySelector('[data-action="toggle-theme"]')?.click();
    document.querySelector('[data-action="open-analysis-history"]')?.click();
  })()`);
  await new Promise((r) => setTimeout(r, 700));
  await win.webContents.executeJavaScript(`(() => {
    document.querySelector('[data-action="quick-compare-ab"]')?.click();
  })()`);
  await new Promise((r) => setTimeout(r, 800));
  checks.analysisAbCompareEn = await win.webContents.executeJavaScript(`(() => {
    const modal = document.querySelector('.analysis-history-dialog');
    const txt = modal?.innerText || '';
    const cleaned = txt.replace(/演示_cooke_triplet|SIMULATED Python 实光线追迹（演示，非 Zemax）/g, '');
    const cjkMatch = cleaned.match(/[\u4e00-\u9fff][^\\n]{0,40}/);
    const badges = [...document.querySelectorAll('[data-history-engine-badge]')].map((el) => el.dataset.historyEngineBadge);
    return {
      hasDeltaStrip: Boolean(document.querySelector('[data-testid="analysis-ab-delta"]')),
      hasFieldTable: Boolean(document.querySelector('[data-testid="analysis-ab-field-table"]')),
      hasAskAgentBtn: Boolean(document.querySelector('[data-action="ask-agent-compare"]')),
      hasNativeFieldScan: txt.includes('native +Y field scan'),
      hasSimulatedFieldScan: txt.includes('simulated +Y field scan'),
      historyEngineBadges: badges,
      unexpectedCjkInEn: Boolean(cjkMatch),
      cjkSample: cjkMatch ? cjkMatch[0] : ''
    };
  })()`);
  await saveShot('05_analysis_ab_compare_en_dark.png');

  // 5b. Close history modal -> Verify EVEN verdict count (uncheck 1 analysis in Settings -> Re-run -> 4 verdicts -> Specs spans 2 columns!)
  await win.webContents.executeJavaScript(`(() => {
    document.querySelector('.analysis-history-dialog .studio-dialog-close, .analysis-history-dialog button[aria-label]')?.click();
    document.querySelector('[data-action="toggle-theme"]')?.click();
  })()`);
  await new Promise((r) => setTimeout(r, 300));
  await win.webContents.executeJavaScript(`(() => {
    const settingsBtn = [...document.querySelectorAll('[data-view="analysis"] button')].find((b) => /Settings|分析设置/i.test(b.title || ''));
    settingsBtn?.click();
  })()`);
  await new Promise((r) => setTimeout(r, 300));
  await win.webContents.executeJavaScript(`(() => {
    const modal = document.querySelector('.analysis-settings');
    if (modal) {
      const boxList = [...modal.querySelectorAll('fieldset:first-of-type input[type="checkbox"]')];
      // Uncheck Ray Aberration (index 3) so 4 analyses remain (even count)
      if (boxList[3] && boxList[3].checked) boxList[3].click();
      modal.querySelector('.analysis-run')?.click();
    }
  })()`);
  await new Promise((r) => setTimeout(r, 250));
  await win.webContents.executeJavaScript(`(() => {
    const runBtn = [...document.querySelectorAll('[data-view="analysis"] button')].find((b) => /Re-run|Run Analysis|重新分析|运行分析/i.test(b.textContent || ''));
    runBtn?.click();
  })()`);
  await new Promise((r) => setTimeout(r, 1500));
  checks.analysisEvenVerdicts = await win.webContents.executeJavaScript(`(() => {
    const specs = document.querySelector('[data-testid="analysis-specs-card"]');
    const matrix = specs?.parentElement;
    const verdictCards = matrix ? [...matrix.children].filter((el) => el !== specs) : [];
    const specsRect = specs?.getBoundingClientRect();
    const firstRect = verdictCards[0]?.getBoundingClientRect();
    return {
      verdictCount: verdictCards.length,
      hasSpecsCard: Boolean(specs),
      engineBadge: document.querySelector('[data-testid="analysis-engine-badge"]')?.textContent?.trim() || '',
      specsSpansTwoCols: Boolean(specsRect && firstRect && specsRect.width > firstRect.width * 1.7),
      specsWidth: Math.round(specsRect?.width || 0),
      verdictWidth: Math.round(firstRect?.width || 0),
    };
  })()`);
  await saveShot('04b_analysis_even_verdicts_specs_en.png');

  // Switch back to ZH -> Deliverables
  await win.webContents.executeJavaScript(`(() => {
    document.querySelector('[data-action="toggle-locale"]')?.click();
    document.querySelector('[data-nav-view="deliverables"]')?.click();
  })()`);
  await new Promise((r) => setTimeout(r, 700));

  // 6. Deliverables -> DXF Blueprint with 2-Point Measure Overlay + Wheel Zoom
  await win.webContents.executeJavaScript(`(() => {
    document.querySelector('[data-deliverable-file="cooke_L1_gbt13323.dxf"]')?.click();
  })()`);
  await new Promise((r) => setTimeout(r, 550));
  await win.webContents.executeJavaScript(`(() => {
    document.querySelector('[data-action="dxf-measure"]')?.click();
  })()`);
  await new Promise((r) => setTimeout(r, 180));
  await win.webContents.executeJavaScript(`(() => {
    const c = document.querySelector('[data-testid="dxf-blueprint-viewer"] canvas');
    if (c) {
      const r = c.getBoundingClientRect();
      c.dispatchEvent(new PointerEvent('pointerdown', { button: 0, clientX: r.left + r.width * 0.42, clientY: r.top + r.height * 0.48, pointerId: 1, bubbles: true }));
      c.dispatchEvent(new PointerEvent('pointerup', { button: 0, clientX: r.left + r.width * 0.42, clientY: r.top + r.height * 0.48, pointerId: 1, bubbles: true }));
    }
  })()`);
  await new Promise((r) => setTimeout(r, 120));
  checks.dxfMeasure = await win.webContents.executeJavaScript(`(() => {
    const c = document.querySelector('[data-testid="dxf-blueprint-viewer"] canvas');
    if (c) {
      const r = c.getBoundingClientRect();
      c.dispatchEvent(new PointerEvent('pointermove', { clientX: r.left + r.width * 0.62, clientY: r.top + r.height * 0.48, pointerId: 1, bubbles: true }));
      c.dispatchEvent(new PointerEvent('pointerdown', { button: 0, clientX: r.left + r.width * 0.62, clientY: r.top + r.height * 0.48, pointerId: 1, bubbles: true }));
      c.dispatchEvent(new PointerEvent('pointerup', { button: 0, clientX: r.left + r.width * 0.62, clientY: r.top + r.height * 0.48, pointerId: 1, bubbles: true }));
      c.dispatchEvent(new WheelEvent('wheel', { deltaY: -100, clientX: r.left + r.width * 0.5, clientY: r.top + r.height * 0.5, bubbles: true, cancelable: true }));
      c.dispatchEvent(new WheelEvent('wheel', { deltaY: 100, clientX: r.left + r.width * 0.5, clientY: r.top + r.height * 0.5, bubbles: true, cancelable: true }));
    }
    return { hasOverlayCanvas: Boolean(document.querySelector('[data-testid="dxf-measure-overlay"]')) };
  })()`);
  await new Promise((r) => setTimeout(r, 250));
  checks.dxfMeasure.readout = await win.webContents.executeJavaScript(`document.querySelector('[data-testid="dxf-measure-readout"]')?.textContent?.trim() || ''`);
  await saveShot('06_deliverables_dxf_measure.png');

  // 7. Deliverables -> STEP Assembly Breakdown + Markdown Rich/Raw + CSV Sort
  await win.webContents.executeJavaScript(`(() => {
    document.querySelector('[data-deliverable-file="cooke_L1_assembly.step"]')?.click();
  })()`);
  await new Promise((r) => setTimeout(r, 550));
  checks.stepViewer = await win.webContents.executeJavaScript(`({
    hasStepViewer: Boolean(document.querySelector('[data-testid="step-info-viewer"]')),
    hasUnitBadge: Boolean(document.querySelector('[data-testid="step-unit-badge"]')),
    hasBoundsBar: Boolean(document.querySelector('[data-testid="step-bounds-bar"]')),
    hasBreakdown: Boolean(document.querySelector('[data-testid="step-assembly-breakdown"]')),
    hasMeshViewer: Boolean(document.querySelector('[data-testid="mesh-3d-viewer"]'))
  })`);
  await saveShot('07_deliverables_step_assembly.png');

  await win.webContents.executeJavaScript(`(() => {
    document.querySelector('[data-deliverable-file="demo_summary.md"]')?.click();
  })()`);
  await new Promise((r) => setTimeout(r, 400));
  await win.webContents.executeJavaScript(`document.querySelector('[data-md-mode="raw"]')?.click()`);
  await new Promise((r) => setTimeout(r, 180));
  checks.markdownViewer = await win.webContents.executeJavaScript(`(() => {
    const hasMd = Boolean(document.querySelector('[data-testid="markdown-report-viewer"]'));
    const rawPre = Boolean(document.querySelector('[data-testid="markdown-report-viewer"] pre'));
    return { hasMd, rawPre };
  })()`);
  await win.webContents.executeJavaScript(`document.querySelector('[data-md-mode="rich"]')?.click()`);
  await new Promise((r) => setTimeout(r, 150));

  await win.webContents.executeJavaScript(`(() => {
    document.querySelector('[data-deliverable-file="cooke_prescription.csv"]')?.click();
  })()`);
  await new Promise((r) => setTimeout(r, 400));
  const csvFirstBefore = await win.webContents.executeJavaScript(`document.querySelector('[data-testid="csv-table-viewer"] tbody tr td')?.textContent?.trim() || ''`);
  await win.webContents.executeJavaScript(`document.querySelector('[data-csv-sort-col="0"]')?.click()`);
  await new Promise((r) => setTimeout(r, 140));
  await win.webContents.executeJavaScript(`document.querySelector('[data-csv-sort-col="0"]')?.click()`);
  await new Promise((r) => setTimeout(r, 140));
  checks.csvViewer = await win.webContents.executeJavaScript(`(() => {
    const hasCsv = Boolean(document.querySelector('[data-testid="csv-table-viewer"]'));
    const firstAfterDesc = document.querySelector('[data-testid="csv-table-viewer"] tbody tr td')?.textContent?.trim() || '';
    const hasCopy = Boolean(document.querySelector('[data-action="csv-copy"]'));
    const hasDl = Boolean(document.querySelector('[data-action="csv-download"]'));
    return { hasCsv, hasCopy, hasDl, firstBefore: ${JSON.stringify(csvFirstBefore)}, firstAfterDesc, sortChanged: firstAfterDesc !== ${JSON.stringify(csvFirstBefore)} };
  })()`);

  // 8. Workflow -> Milestones with Clickable Convergence Curve + Narrow viewport responsiveness check
  await win.webContents.executeJavaScript(`(() => {
    document.querySelector('[data-nav-view="workflow"]')?.click();
  })()`);
  await new Promise((r) => setTimeout(r, 650));
  checks.workflow = await win.webContents.executeJavaScript(`({
    badgeText: document.querySelector('[data-testid="workflow-convergence-badge"]')?.textContent?.trim() || '',
    stageButtons: document.querySelectorAll('[data-convergence-stage]').length
  })`);
  await saveShot('08_workflow_convergence_light.png');

  await win.webContents.executeJavaScript(`(() => {
    document.querySelector('[data-convergence-stage="stage_2"]')?.click();
  })()`);
  await new Promise((r) => setTimeout(r, 500));
  checks.workflowModalOpened = await win.webContents.executeJavaScript(`Boolean(document.querySelector('[data-workflow-modal]'))`);

  // Narrow viewport (1080x700) titlebar overflow check
  win.setSize(1080, 700);
  await new Promise((r) => setTimeout(r, 300));
  checks.narrowResponsive = await win.webContents.executeJavaScript(`(() => {
    const bar = document.querySelector('.app-titlebar');
    return {
      viewportW: window.innerWidth,
      titlebarOverflowX: bar ? (bar.scrollWidth > bar.clientWidth + 2) : false
    };
  })()`);
  win.setSize(1440, 900);

  return checks;
}

app.whenReady().then(async () => {
  cliOptions = parseCliArgs(process.argv);
  try {
    const url = await startBackend(cliOptions);
    const win = createWindow(url, cliOptions);
    if (cliOptions.smokeTest) {
      let failed = false;
      const consoleErrors = [];
      win.webContents.on('render-process-gone', () => { failed = true; });
      win.webContents.on('did-fail-load', () => { failed = true; });
      win.webContents.on('console-message', (details) => {
        const level = typeof details?.level === 'number' ? details.level : 0;
        const message = String(details?.message || '');
        if (level >= 2) consoleErrors.push({ level, message });
      });
      win.webContents.once('did-finish-load', async () => {
        try {
          let probe = {};
          for (let attempt = 0; attempt < 24; attempt++) {
            await new Promise((r) => setTimeout(r, 250));
            probe = await win.webContents.executeJavaScript(`({
              isDesktop: Boolean(window.optiforgeDesktop && window.optiforgeDesktop.isDesktop),
              hasRoot: Boolean(document.querySelector('[data-studio-v2="true"]')),
              hasTitlebar: Boolean(document.querySelector('.app-titlebar')),
              serviceInstance: document.querySelector('[data-studio-v2="true"]')?.dataset.serviceInstance || '',
              modelRevision: document.querySelector('[data-studio-v2="true"]')?.dataset.modelRevision || '',
              svgPathCount: document.querySelectorAll('.trace-scene svg path').length
            })`);
            const ready = cliOptions.demo
              ? (probe.isDesktop && probe.hasRoot && probe.hasTitlebar && probe.modelRevision && probe.svgPathCount > 0)
              : (probe.isDesktop && probe.hasRoot && probe.hasTitlebar && probe.serviceInstance);
            if (failed || ready) break;
          }
          const passed = !failed && (cliOptions.demo
            ? (probe.isDesktop && probe.hasRoot && probe.hasTitlebar && probe.modelRevision && probe.svgPathCount > 0)
            : (probe.isDesktop && probe.hasRoot && probe.hasTitlebar && probe.serviceInstance));
          if (!passed) {
            console.error('DESKTOP_SMOKE_FAILED', JSON.stringify(probe));
            stopBackend();
            app.exit(1);
            return;
          }
          if (!cliOptions.demo && !cliOptions.captureDir) {
            let emptyFlickers = 0;
            let idleSharksSeen = 0;
            for (let k = 0; k < 10; k++) {
              await new Promise((r) => setTimeout(r, 360));
              const settle = await win.webContents.executeJavaScript(`({
                text: document.querySelector('[data-testid="layout-empty-state"] p')?.textContent || '',
                hasSharks: Boolean(document.querySelector('[data-testid="layout-ascii-sharks"]')),
                hasChatSharks: Boolean(document.querySelector('[data-testid="chat-hero-sharks"]'))
              })`);
              if (settle.text.includes('正在读取') || settle.text.includes('Loading optical')) emptyFlickers += 1;
              if (settle.hasSharks || settle.hasChatSharks) idleSharksSeen += 1;
            }
            probe.emptyFlickers = emptyFlickers;
            probe.idleSharksSeen = idleSharksSeen;
            if (emptyFlickers > 0 || idleSharksSeen > 0) {
              console.error('DESKTOP_SMOKE_STABILITY_FAILED', JSON.stringify(probe));
              stopBackend();
              app.exit(1);
              return;
            }
          }
          if (cliOptions.captureDir) {
            probe.captureChecks = await captureDesktopScreenshots(win, cliOptions.captureDir);
          }
          probe.consoleErrors = consoleErrors;
          console.log('DESKTOP_SMOKE_OK', JSON.stringify({ url, demo: cliOptions.demo, ...probe }));
          stopBackend();
          app.exit(consoleErrors.some((c) => c.level >= 3) ? 1 : 0);
        } catch (err) {
          console.error('DESKTOP_SMOKE_ERROR', err);
          stopBackend();
          app.exit(1);
        }
      });
    }
  } catch (err) {
    console.error(err);
    if (!cliOptions.smokeTest) {
      dialog.showErrorBox('OptiForge Studio 启动失败', String(err && err.stack ? err.stack : err));
    }
    stopBackend();
    app.exit(1);
  }
});

app.on('before-quit', () => stopBackend());
app.on('window-all-closed', () => {
  stopBackend();
  app.quit();
});
