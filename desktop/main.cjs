const { app, BrowserWindow, Menu, dialog, ipcMain, nativeImage, nativeTheme, screen, session, shell } = require('electron');
const { spawn, execFileSync } = require('node:child_process');
const crypto = require('node:crypto');
const fs = require('node:fs');
const http = require('node:http');
const os = require('node:os');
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
const VENV_PY_REL = process.platform === 'win32'
  ? path.join('.venv', 'Scripts', 'python.exe')
  : path.join('.venv', 'bin', 'python');
const LOCAL_VENV_PYTHON = path.join(WORKTREE_ROOT, VENV_PY_REL);
const SIBLING_OPTILAND_PYTHON = path.resolve(WORKTREE_ROOT, '..', 'optiland', VENV_PY_REL);

const TITLEBAR_THEMES = {
  dark: { color: '#0d0f12', symbolColor: '#e6eaf0', height: 42 },
  light: { color: '#fafafb', symbolColor: '#14171a', height: 42 },
};

if (process.argv.includes('--smoke-test') || process.env.OPTIFORGE_DISABLE_GPU === '1') {
  app.disableHardwareAcceleration();
}

function resolvePython(opts) {
  const candidates = opts && opts.engine === 'optiland'
    ? [
      process.env.OPTIFORGE_OPTILAND_PYTHON,
      process.env.OPTIFORGE_PYTHON,
      LOCAL_VENV_PYTHON,
      SIBLING_OPTILAND_PYTHON,
    ]
    : [process.env.OPTIFORGE_PYTHON, LOCAL_VENV_PYTHON];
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
    allowShell: false,
    model: null,
    engine: 'optiland',
    agfDirs: [],
  };
  for (let i = 0; i < args.length; i++) {
    const token = args[i];
    if (token === '--demo') out.demo = true;
    else if (token === '--workflow-only') out.workflowOnly = true;
    else if (token === '--smoke-test') out.smokeTest = true;
    else if (token === '--allow-shell') out.allowShell = true;
    else if (token === '--model' && i + 1 < args.length) out.model = args[++i];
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

const sessionToken = crypto.randomBytes(32).toString('base64url');
let backendProc = null;
let backendUrl = null;
let allowedOrigin = null;
let demoTempDir = null;
let backendServiceFile = null;
let backendOwnsIsolatedServiceFile = false;
let mainWindow = null;
let cliOptions = parseCliArgs(process.argv);

const IS_ISOLATED_RUN = Boolean(cliOptions.smokeTest || cliOptions.demo);
if (IS_ISOLATED_RUN) {
  const isolatedTag = cliOptions.smokeTest ? `smoke-${process.pid}` : 'demo';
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

function isAuthorizedIpcSender(event) {
  if (!allowedOrigin || !event || !event.senderFrame) return false;
  try {
    const frameUrl = event.senderFrame.url;
    if (!frameUrl) return false;
    return new URL(frameUrl).origin === allowedOrigin;
  } catch {
    return false;
  }
}

function isWithinDirectory(candidatePath, rootPath) {
  const rel = path.relative(rootPath, candidatePath);
  return rel === '' || (!rel.startsWith('..') && !path.isAbsolute(rel));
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
    if (!opts.demo && !opts.workflowOnly && opts.engine) {
      pyArgs.push('--engine', opts.engine);
    }
    if (opts.allowShell && !opts.demo && !opts.workflowOnly) {
      pyArgs.push('--allow-shell');
    }
    if (Array.isArray(opts.agfDirs)) {
      for (const dir of opts.agfDirs) {
        if (dir) pyArgs.push('--agf-dir', dir);
      }
    }
    if (opts.demo) {
      pyArgs.push('--demo');
      backendServiceFile = null;
      backendOwnsIsolatedServiceFile = false;
    } else if (opts.smokeTest) {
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

    const env = { ...process.env, OPTIFORGE_SESSION_TOKEN: sessionToken };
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
      if (opts.demo && !demoTempDir) {
        const demoMatch = stdoutBuf.match(/OPTIFORGE_DEMO_DIR=(.+)/);
        if (demoMatch) {
          const candidateDir = demoMatch[1].trim();
          try {
            const realTmp = fs.realpathSync(os.tmpdir());
            const realDemo = fs.realpathSync(candidateDir);
            if (isWithinDirectory(realDemo, realTmp) && path.basename(realDemo).startsWith('optiforge-v2-demo-')) {
              demoTempDir = realDemo;
            }
          } catch { /* ignore invalid demo dir */ }
        }
      }
      const match = stdoutBuf.match(/OPTIFORGE_READY_URL=(http:\/\/127\.0\.0\.1:\d+)/);
      if (match && !settled) {
        const url = match[1];
        for (let attempt = 0; attempt < 25; attempt++) {
          if (await checkHealth(url)) {
            settled = true;
            clearTimeout(timeout);
            backendUrl = url;
            try { allowedOrigin = new URL(url).origin; } catch { allowedOrigin = null; }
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
  if (opts?.smokeTest) return fallback;
  try {
    const raw = fs.readFileSync(windowStatePath(), 'utf8');
    const data = JSON.parse(raw);
    const width = Math.max(1080, Math.min(3840, Number(data?.width) || 1440));
    const height = Math.max(680, Math.min(2160, Number(data?.height) || 900));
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
  if (!win || win.isDestroyed() || opts?.smokeTest) return;
  try {
    const b = win.getNormalBounds();
    fs.mkdirSync(path.dirname(windowStatePath()), { recursive: true });
    fs.writeFileSync(windowStatePath(), JSON.stringify({ x: b.x, y: b.y, width: b.width, height: b.height }), 'utf8');
  } catch { /* ignore */ }
}

function resolveWindowTitle(opts) {
  if (opts?.demo) return 'OptiForge Studio · Demo';
  if (opts?.workflowOnly) return 'OptiForge Studio · Workflow';
  if (opts?.engine === 'zemax') return 'OptiForge Studio · Zemax';
  return 'OptiForge Studio · Optiland';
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
      if (!app.isPackaged) {
        win.webContents.toggleDevTools();
      }
    } else if ((input.control || input.meta) && input.key.toLowerCase() === 'r') {
      event.preventDefault();
      win.webContents.reload();
    }
  });

  win.loadURL(url);
  mainWindow = win;
  return win;
}

ipcMain.handle('optiforge:get-session-token', async (event) => {
  if (!isAuthorizedIpcSender(event)) {
    throw new Error('Unauthorized IPC origin');
  }
  return sessionToken;
});

ipcMain.handle('optiforge:open-model-dialog', async (event) => {
  if (!isAuthorizedIpcSender(event)) {
    throw new Error('Unauthorized IPC origin');
  }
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

ipcMain.handle('optiforge:open-in-explorer', async (event, targetPath) => {
  if (!isAuthorizedIpcSender(event)) {
    throw new Error('Unauthorized IPC origin');
  }
  if (typeof targetPath !== 'string' || !targetPath) return false;
  let resolved;
  try {
    resolved = fs.realpathSync(targetPath);
  } catch {
    return false;
  }
  const rawRoots = [path.join(WORKTREE_ROOT, 'output')];
  if (cliOptions?.demo && demoTempDir) {
    rawRoots.push(demoTempDir);
  }
  const allowedRoots = [];
  for (const root of rawRoots) {
    try {
      allowedRoots.push(fs.realpathSync(root));
    } catch { /* ignore nonexistent root */ }
  }
  const inside = allowedRoots.some((root) => isWithinDirectory(resolved, root));
  if (!inside) return false;
  const segments = resolved.split(path.sep).map((s) => s.toLowerCase());
  if (segments.includes('workbench_service')) return false;
  if (fs.statSync(resolved).isDirectory()) {
    await shell.openPath(resolved);
  } else {
    shell.showItemInFolder(resolved);
  }
  return true;
});

ipcMain.handle('optiforge:set-titlebar-theme', async (event, themeName) => {
  if (!isAuthorizedIpcSender(event)) {
    throw new Error('Unauthorized IPC origin');
  }
  if (mainWindow) applyWindowTheme(mainWindow, themeName);
  return true;
});

ipcMain.handle('optiforge:get-info', async (event) => {
  if (!isAuthorizedIpcSender(event)) {
    throw new Error('Unauthorized IPC origin');
  }
  return {
    appVersion: app.getVersion(),
    backendUrl,
    demoMode: Boolean(cliOptions?.demo),
    engine: cliOptions?.demo ? 'demo' : (cliOptions?.workflowOnly ? 'workflow_only' : (cliOptions?.engine || 'optiland')),
    platform: process.platform,
  };
});

app.whenReady().then(async () => {
  if (session && session.defaultSession) {
    session.defaultSession.setPermissionRequestHandler((_webContents, _permission, callback) => callback(false));
    if (typeof session.defaultSession.setPermissionCheckHandler === 'function') {
      session.defaultSession.setPermissionCheckHandler(() => false);
    }
  }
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
          if (!cliOptions.demo) {
            let emptyFlickers = 0;
            for (let k = 0; k < 10; k++) {
              await new Promise((r) => setTimeout(r, 360));
              const settle = await win.webContents.executeJavaScript(`({
                text: document.querySelector('[data-testid="layout-empty-state"] p')?.textContent || ''
              })`);
              if (settle.text.includes('正在读取') || settle.text.includes('Loading optical')) emptyFlickers += 1;
            }
            probe.emptyFlickers = emptyFlickers;
            if (emptyFlickers > 0) {
              console.error('DESKTOP_SMOKE_STABILITY_FAILED', JSON.stringify(probe));
              stopBackend();
              app.exit(1);
              return;
            }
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
