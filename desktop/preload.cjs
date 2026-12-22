/**
 * Puente seguro entre la interfaz (React) y Electron.
 *
 * Expone ÚNICAMENTE estas capacidades declaradas, sin acceso a Node:
 *  - pickVideo(): selector nativo de archivos → devuelve la ruta real.
 *  - pickAudio(): lo mismo para la música de fondo.
 *  - getBackendUrl(): URL del backend local para la UI.
 *  - setMobileAccess(): activa el acceso desde el móvil y reinicia el motor.
 *  - platform: sistema operativo actual.
 */

const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("aniverse", {
  pickVideo: () => ipcRenderer.invoke("aniverse:pick-video"),
  pickAudio: () => ipcRenderer.invoke("aniverse:pick-audio"),
  setMobileAccess: (enabled) =>
    ipcRenderer.invoke("aniverse:set-mobile-access", Boolean(enabled)),
  getBackendUrl: () =>
    `http://127.0.0.1:${process.env.ANIVERSE_PORT || 8791}`,
  platform: process.platform,
});
