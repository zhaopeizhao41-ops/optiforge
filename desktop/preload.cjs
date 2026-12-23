const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('optiforgeDesktop', {
  isDesktop: true,
  getSessionToken: () => ipcRenderer.invoke('optiforge:get-session-token'),
  openModelDialog: () => ipcRenderer.invoke('optiforge:open-model-dialog'),
  openInExplorer: (targetPath) => ipcRenderer.invoke('optiforge:open-in-explorer', targetPath),
  setTitleBarTheme: (theme) => ipcRenderer.invoke('optiforge:set-titlebar-theme', theme),
  getInfo: () => ipcRenderer.invoke('optiforge:get-info'),
});
