/**
 * Puente seguro entre la interfaz (React) y Electron.
 *
 * Expone UNICAMENTE tres capacidades declaradas, sin acceso a Node:
 *  - pickVideo(): selector nativo de archivos → devuelve la ruta real.
 *  - getBackendUrl(): URL del backend local para la UI.
 *  - platform: sistema operativo actual.
 */

const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("aniverse", {
  pickVideo: () => ipcRenderer.invoke("aniverse:pick-video"),
  getBackendUrl: () =>
    `http://127.0.0.1:${process.env.ANIVERSE_PORT || 8791}`,
  platform: process.platform,
});
