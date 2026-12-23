export function desktopApi() {
  const bridge = globalThis.window?.optiforgeDesktop;
  return bridge && bridge.isDesktop ? bridge : null;
}

export function isDesktopApp() {
  return Boolean(desktopApi());
}

export async function openNativeModelFile() {
  const api = desktopApi();
  if (!api?.openModelDialog) return null;
  return api.openModelDialog();
}

export async function revealPathInExplorer(targetPath) {
  const api = desktopApi();
  if (!api?.openInExplorer || !targetPath) return false;
  return api.openInExplorer(targetPath);
}

export async function setTitleBarTheme(theme) {
  const api = desktopApi();
  if (!api?.setTitleBarTheme) return false;
  return api.setTitleBarTheme(theme);
}

export async function getDesktopInfo() {
  const api = desktopApi();
  if (!api?.getInfo) return null;
  return api.getInfo();
}

export async function getDesktopSessionToken() {
  const fn = globalThis.window?.optiforgeDesktop?.getSessionToken;
  if (typeof fn !== 'function') return null;
  try {
    const token = await fn();
    return typeof token === 'string' && token.trim() ? token.trim() : null;
  } catch {
    return null;
  }
}
