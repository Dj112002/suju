/**
 * The PRELOAD script: a tiny, careful bridge between the web page and the main process.
 *
 * With contextIsolation on, the page can't see Electron or Node.js at all.
 * This file hands it exactly the functions in `SujuBridge` (src/shared/ipc.ts)
 * as `window.suju`, and nothing else. Each function just forwards a message.
 */
import { contextBridge, ipcRenderer } from 'electron';
import { CH, type SujuBridge } from '../shared/ipc';

/** Wrap a listener so the page never receives Electron's raw `event` object. */
function listen(channel: string, listener: (...args: never[]) => void): void {
  ipcRenderer.on(channel, (_event, ...args: unknown[]) => (listener as (...a: unknown[]) => void)(...args));
}

const bridge: SujuBridge = {
  ready: () => ipcRenderer.invoke(CH.ready),
  setClickThrough: (through) => ipcRenderer.send(CH.setClickThrough, through),
  updateSettings: (patch) => ipcRenderer.send(CH.updateSettings, patch),
  petStatus: (status) => ipcRenderer.send(CH.petStatus, status),
  leaveDone: () => ipcRenderer.send(CH.leaveDone),
  dropOnScreen: (point) => ipcRenderer.send(CH.dropOnScreen, point),
  smokeReport: (report) => ipcRenderer.send(CH.smokeReport, report),

  onStage: (listener) => listen(CH.stage, listener),
  onSettings: (listener) => listen(CH.settings, listener),
  onSpend: (listener) => listen(CH.spend, listener),
  onIdle: (listener) => listen(CH.idle, listener),
  onCommand: (listener) => listen(CH.command, listener),
};

contextBridge.exposeInMainWorld('suju', bridge);
