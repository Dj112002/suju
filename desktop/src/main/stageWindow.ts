/**
 * The "stage": one transparent, frameless, always-on-top window that covers
 * the work area of one display (the screen minus the menu bar and Dock).
 *
 * SuJu walks around INSIDE this window. The window lets every click pass
 * through to the apps underneath, except when the mouse is over SuJu or her
 * panel (the web page switches that on and off with setClickThrough).
 *
 * Why one big window instead of a small one that moves? Moving a small window
 * 60 times a second is jerky, and a window that hangs off the edge of the
 * screen for a peek can show up on a neighbouring monitor. Inside one big
 * window SuJu moves smoothly and the screen edge clips her naturally.
 */
import { BrowserWindow, screen, session, type Display } from 'electron';
import type { StageInfo } from '../shared/ipc';
import { APP_ORIGIN } from './protocol';

export interface StageWindowOptions {
  preloadPath: string;
  /** hidden, off-screen rendering: used only by `npm run smoke` */
  smokeTest: boolean;
  devTools: boolean;
}

export function createStageWindow(options: StageWindowOptions): BrowserWindow {
  const win = new BrowserWindow({
    show: false,
    title: 'SuJu',
    frame: false,
    transparent: true,
    backgroundColor: '#00000000',
    hasShadow: false,
    resizable: false,
    movable: false,
    minimizable: false,
    maximizable: false,
    fullscreenable: false,
    skipTaskbar: true,
    // Polite: SuJu never takes the keyboard away from the app you are typing in.
    focusable: false,
    // A click on SuJu works even though her window is never "active" (macOS).
    acceptFirstMouse: true,
    alwaysOnTop: true,
    hiddenInMissionControl: true,
    roundedCorners: false,
    webPreferences: {
      preload: options.preloadPath,
      // Security defaults (Architecture §7): the page cannot touch Node.js.
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      webSecurity: true,
      spellcheck: false,
      navigateOnDragDrop: false,
      devTools: options.devTools,
      // Keep animating even though the window is never focused.
      backgroundThrottling: false,
      offscreen: options.smokeTest,
    },
  });

  // 'floating' sits below the menu bar and the Dock, so a bottom peek hides behind the Dock.
  win.setAlwaysOnTop(true, 'floating');
  if (process.platform === 'darwin') {
    // Follow you to every desktop (Space), but NOT onto full-screen apps (polite rule §4.5).
    win.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: false, skipTransformProcessType: true });
  }
  // Start fully click-through; the page turns the mouse on only over SuJu.
  win.setIgnoreMouseEvents(true, { forward: true });

  lockDown(win);
  return win;
}

/** Extra safety: no pop-up windows, no navigating away, no permissions. */
function lockDown(win: BrowserWindow): void {
  win.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
  win.webContents.on('will-navigate', (event, url) => {
    if (!url.startsWith(`${APP_ORIGIN}/`)) event.preventDefault();
  });
  session.defaultSession.setPermissionRequestHandler((_wc, _permission, callback) => callback(false));
  session.defaultSession.setPermissionCheckHandler(() => false);
}

/** Cover the work area of `display` and describe it for the page. */
export function fitToDisplay(win: BrowserWindow, display: Display): StageInfo {
  const area = display.workArea;
  win.setBounds({ x: area.x, y: area.y, width: area.width, height: area.height });
  return {
    displayId: display.id,
    width: area.width,
    height: area.height,
    screenX: area.x,
    screenY: area.y,
  };
}

/** The display with this id, or the main display if it is gone (unplugged monitor). */
export function displayById(id: number | undefined): Display {
  return screen.getAllDisplays().find((d) => d.id === id) ?? screen.getPrimaryDisplay();
}
