/**
 * SuJu desktop: the MAIN process (Node.js side of Electron).
 *
 * Its jobs, in plain words:
 *   1. open the transparent "stage" window and keep it on the right display
 *   2. put the menu-bar / tray icon up (with Quit)
 *   3. load and save the settings file
 *   4. get the spending data (the real backend by default, demo data from the tray) and
 *      pass every update to the web page
 *   5. tell the page how long the computer has been idle (for the sleepy mood)
 *
 * The web page (src/renderer) is where SuJu actually lives and thinks.
 */
import { app, BrowserWindow, ipcMain, powerMonitor, screen, shell, type IpcMainEvent, type Tray } from 'electron';
import { spawn } from 'node:child_process';
import { existsSync, mkdirSync, openSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { chooseSource, createSource } from '../data/createSource';
import { createActivityReporter } from '../shared/activity';
import { CH, type InitPayload, type PetCommand, type PetStatus, type SmokeReport, type StageInfo } from '../shared/ipc';
import { mergeSettings, type DesktopSettings } from '../shared/settings';
import type { SpendSource, SpendUpdate } from '../shared/spend';
import { APP_ORIGIN, registerSchemePrivileges, serveAppFiles } from './protocol';
import { PET_TOKEN_FILE, readPetToken } from './petToken';
import { SettingsStore } from './settingsStore';
import { createStageWindow, displayById, fitToDisplay } from './stageWindow';
import { createTray, updateTray } from './tray';
import { BackendProcess, backendIsUp, findBackend } from './backendProcess';
import { WebsiteSync } from './websiteSync';

/** `--smoke-test`: load SuJu in a hidden window, check Rive, print a report, quit. */
const smokeTest = process.argv.includes('--smoke-test');
/** Bundled files sit next to this script: dist/main.js, dist/preload.js, dist/renderer/, dist/tray/ */
const DIST = __dirname;

let win: BrowserWindow | null = null;
let tray: Tray | null = null;
let store: SettingsStore;
let source: SpendSource;
let stage: StageInfo | null = null;
let rendererReady = false;
let petVisible = true;
let mood = 'happy';
/** what to do after SuJu finishes waving bye: just hide, or quit the app */
let afterLeave: 'hide' | 'quit' | null = null;
let leaveFallback: ReturnType<typeof setTimeout> | null = null;

// Only one SuJu at a time.
if (!smokeTest && !app.requestSingleInstanceLock()) {
  app.quit();
} else {
  registerSchemePrivileges(); // must happen before "ready"
  void app.whenReady().then(start);
}

async function start(): Promise<void> {
  // A menu-bar app: no Dock icon on macOS.
  if (process.platform === 'darwin') app.dock?.hide();

  serveAppFiles(path.join(DIST, 'renderer'));
  store = new SettingsStore(app.getPath('userData'));
  startSource();

  win = createStageWindow({
    preloadPath: path.join(DIST, 'preload.js'),
    smokeTest,
    devTools: !app.isPackaged && !smokeTest,
  });
  const settings = store.get();
  stage = fitToDisplay(win, displayById(settings.pinned ? settings.pinnedAt?.displayId : undefined));
  registerIpc();

  if (smokeTest) {
    startSmokeTimeout();
  } else {
    tray = createTray(path.join(DIST, 'tray'));
    refreshTray();
    win.once('ready-to-show', () => win?.showInactive()); // show without stealing focus
    watchDisplays();
    // How long since the last key press / mouse move anywhere (for "sleepy" and "busy"). While the
    // user is active, the backend hears about it too, so the dashboard's mood matches the pet's.
    const activity = createActivityReporter(() => source.reportActivity?.());
    setInterval(() => {
      const idleMs = powerMonitor.getSystemIdleTime() * 1000;
      send(CH.idle, idleMs);
      activity.tick(idleMs, Date.now());
    }, 3000);
  }

  await win.loadURL(`${APP_ORIGIN}/index.html${smokeTest ? '?smoke=1' : ''}`);
}

// ───────────────────────────── Spending data ─────────────────────────────

/** The pet token in use (from ~/.suju/pet_token), to notice when the backend makes a new one. */
let petToken: string | undefined;

function loadPetToken(): string | undefined {
  const result = readPetToken();
  if (!result.ok && result.reason !== 'missing') console.warn(`[suju] ignoring ${PET_TOKEN_FILE}: ${result.reason}`);
  return result.ok ? result.token : undefined;
}

/** Copies the website's pet settings (colours, topics, ...) in; real data only. */
let websiteSync: WebsiteSync | null = null;
/** Port of the backend in use (for the tray's "open the website" item). */
let backendPort = 8765;

/** The backend the app started (or found running); one per app run. */
let backend: BackendProcess | null = null;

/** Real data needs the backend: use a running one or start ours (backendProcess.ts). */
function ensureBackend(port: number): void {
  if (backend || smokeTest || process.env.SUJU_NO_BACKEND === '1') return;
  let logTo: number | 'ignore' = 'ignore';
  try {
    mkdirSync(app.getPath('logs'), { recursive: true });
    logTo = openSync(path.join(app.getPath('logs'), 'backend.log'), 'a');
  } catch {
    // no log file: still start the backend
  }
  backend = new BackendProcess({
    port,
    find: () =>
      findBackend({
        isPackaged: app.isPackaged,
        resourcesPath: process.resourcesPath,
        appPath: app.getAppPath(),
        exists: existsSync,
      }),
    spawn,
    isUp: (p) => backendIsUp(p),
    logTo,
    log: (message) => console.log(`[suju] ${message}`),
  });
  void backend.start();
}

function startSource(): void {
  petToken = loadPetToken();
  const choice = chooseSource(store.get(), process.env, petToken);
  backendPort = choice.port;
  if (choice.kind === 'http') ensureBackend(choice.port);
  source = createSource(choice);
  if (choice.kind === 'http' && choice.token) {
    websiteSync = new WebsiteSync({ port: choice.port, token: choice.token, apply: applyFromWebsite });
    websiteSync.start();
  }
  source.subscribe((update: SpendUpdate) => {
    send(CH.spend, update, source.state());
    if (update.type === 'summary' || update.type === 'status') refreshTray();
    // Can't reach the tracker: maybe the backend started after us (no token yet) or
    // made a new token. If the file now holds a different token, reconnect with it.
    if (update.type === 'status' && update.status === 'offline' && source.kind === 'http') {
      const latest = loadPetToken();
      if (latest && latest !== petToken) setTimeout(restartSource, 0);
    }
  });
  source.start();
}

function stopSource(): void {
  source.stop();
  websiteSync?.stop();
  websiteSync = null;
}

function restartSource(): void {
  stopSource();
  startSource();
  send(CH.spend, { type: 'status', status: source.state().status }, source.state());
}

// ───────────────────────────── Messages from the page ─────────────────────────────

/** Only accept messages from our own page (not from anything else that might load). */
function fromOurPage(event: { senderFrame: { url: string } | null; sender: unknown }): boolean {
  return event.sender === win?.webContents && !!event.senderFrame?.url.startsWith(`${APP_ORIGIN}/`);
}

function registerIpc(): void {
  ipcMain.handle(CH.ready, (event): InitPayload | null => {
    if (!fromOurPage(event) || !stage) return null;
    rendererReady = true;
    return {
      settings: store.get(),
      stage,
      spend: source.state(),
      platform: process.platform,
      smokeTest,
    };
  });

  ipcMain.on(CH.setClickThrough, (event: IpcMainEvent, through: unknown) => {
    if (!fromOurPage(event) || typeof through !== 'boolean' || !win) return;
    if (through) win.setIgnoreMouseEvents(true, { forward: true });
    else win.setIgnoreMouseEvents(false);
  });

  ipcMain.on(CH.updateSettings, (event: IpcMainEvent, patch: unknown) => {
    if (!fromOurPage(event)) return;
    applySettings(patch);
  });

  ipcMain.on(CH.petStatus, (event: IpcMainEvent, status: unknown) => {
    if (!fromOurPage(event) || typeof status !== 'object' || status === null) return;
    const s = status as Partial<PetStatus>;
    if (typeof s.mood === 'string' && s.mood.length < 20 && s.mood !== mood) {
      mood = s.mood;
      refreshTray();
    }
  });

  ipcMain.on(CH.leaveDone, (event: IpcMainEvent) => {
    if (!fromOurPage(event)) return;
    finishLeaving();
  });

  ipcMain.on(CH.dropOnScreen, (event: IpcMainEvent, point: unknown) => {
    if (!fromOurPage(event) || !win || !isPoint(point)) return;
    // Dropped outside the stage: move the stage to whichever display that is.
    const display = screen.getDisplayNearestPoint({ x: Math.round(point.x), y: Math.round(point.y) });
    if (display.id === stage?.displayId) return;
    stage = fitToDisplay(win, display);
    send(CH.stage, { ...stage, placeAt: { x: point.x - stage.screenX, y: point.y - stage.screenY } });
  });

  ipcMain.on(CH.smokeReport, async (event: IpcMainEvent, report: unknown) => {
    if (!fromOurPage(event) || !smokeTest) return;
    const r = report as SmokeReport;
    // Optional: save a picture of the hidden window (SUJU_SMOKE_PNG=/tmp/suju.png).
    const png = process.env.SUJU_SMOKE_PNG;
    if (png && win) {
      try {
        const delay = Number(process.env.SUJU_SMOKE_SHOT_DELAY_MS ?? 0);
        if (delay > 0) await new Promise((resolve) => setTimeout(resolve, Math.min(delay, 15_000)));
        const image = await win.webContents.capturePage({ x: 0, y: 0, width: 200, height: 200 });
        writeFileSync(png, image.toPNG());
      } catch (error) {
        r.errors.push(`screenshot failed: ${String(error)}`);
      }
    }
    process.stdout.write(`SUJU_SMOKE_REPORT ${JSON.stringify(r)}\n`);
    app.exit(r && r.ok ? 0 : 1);
  });
}

function isPoint(value: unknown): value is { x: number; y: number } {
  if (typeof value !== 'object' || value === null) return false;
  const p = value as Record<string, unknown>;
  return typeof p.x === 'number' && Number.isFinite(p.x) && typeof p.y === 'number' && Number.isFinite(p.y);
}

/** The website's Show/Hide switch as last seen (undefined = not read yet). */
let websiteShow: boolean | undefined;

/** Settings read from the website: apply them only if they change something. */
function applyFromWebsite(patch: Partial<DesktopSettings>, visible: boolean | undefined): void {
  const before = store.get();
  if (JSON.stringify(mergeSettings(before, patch)) !== JSON.stringify(before)) applySettings(patch);
  // Follow the switch only when it changes (or on the first read), so the tray's
  // Hide/Show still works in between.
  if (visible === undefined || visible === websiteShow) return;
  websiteShow = visible;
  if (visible !== petVisible) toggleVisible();
}

/** Validate, save and broadcast a settings change (from the page or the tray). */
function applySettings(patch: unknown): void {
  const before = store.get();
  const next = mergeSettings(before, patch);
  store.set(next);
  send(CH.settings, next);
  if (next.dataSource.kind !== before.dataSource.kind || next.dataSource.port !== before.dataSource.port) {
    restartSource();
  }
  refreshTray();
}

// ───────────────────────────── Showing, hiding, quitting ─────────────────────────────

function send(channel: string, ...args: unknown[]): void {
  if (win && !win.isDestroyed() && rendererReady) win.webContents.send(channel, ...args);
}

function command(cmd: PetCommand): void {
  send(CH.command, cmd);
}

function toggleVisible(): void {
  if (!win) return;
  if (petVisible) {
    petVisible = false;
    leave('hide');
  } else {
    petVisible = true;
    afterLeave = null;
    win.showInactive();
    command('show');
  }
  refreshTray();
}

/** Ask SuJu to wave bye and poof; then hide the window or quit. */
function leave(then: 'hide' | 'quit'): void {
  afterLeave = then;
  if (!rendererReady || !win?.isVisible()) {
    finishLeaving();
    return;
  }
  command(then === 'quit' ? 'quit' : 'hide');
  // If the page never answers, don't hang.
  if (leaveFallback) clearTimeout(leaveFallback);
  leaveFallback = setTimeout(finishLeaving, 3000);
}

function finishLeaving(): void {
  if (leaveFallback) clearTimeout(leaveFallback);
  leaveFallback = null;
  if (afterLeave === 'quit') {
    store.flush();
    stopSource();
    backend?.stop();
    app.exit(0);
  } else if (afterLeave === 'hide') {
    win?.hide(); // nothing to draw: save the GPU
  }
  afterLeave = null;
}

function refreshTray(): void {
  if (!tray) return;
  updateTray(
    tray,
    {
      settings: store.get(),
      spend: source.state(),
      mood,
      petVisible,
      // only a packaged SuJu.app can be a login item (in development it would be Electron itself)
      openAtLogin: app.isPackaged ? app.getLoginItemSettings().openAtLogin : null,
    },
    {
      toggleVisible,
      updateSettings: applySettings,
      openWebsiteSettings: () => void shell.openExternal(`http://127.0.0.1:${backendPort}/settings`),
      openDashboard: () => void shell.openExternal(`http://127.0.0.1:${backendPort}/`),
      setOpenAtLogin: (on: boolean) => {
        app.setLoginItemSettings({ openAtLogin: on });
        refreshTray();
      },
      sayHi: () => command('wave'),
      quit: () => leave('quit'),
    },
  );
}

// ───────────────────────────── Displays ─────────────────────────────

/** Re-fit the stage when monitors are added/removed or the Dock moves. */
function watchDisplays(): void {
  const refit = () => {
    if (!win || !stage) return;
    stage = fitToDisplay(win, displayById(stage.displayId));
    send(CH.stage, stage);
  };
  screen.on('display-metrics-changed', refit);
  screen.on('display-removed', refit);
  screen.on('display-added', refit);
}

// ───────────────────────────── Smoke test ─────────────────────────────

function startSmokeTimeout(): void {
  setTimeout(() => {
    process.stdout.write('SUJU_SMOKE_REPORT {"ok":false,"errors":["timed out after 30 s"]}\n');
    app.exit(1);
  }, 30_000);
}

// Opening SuJu again while she is running: bring her back if she was hidden.
app.on('second-instance', () => {
  if (!petVisible) toggleVisible();
});
app.on('window-all-closed', () => app.quit());
app.on('before-quit', () => {
  store?.flush();
  source?.stop();
  backend?.stop();
});
// Closed from Terminal (pkill / kill) or by logging out: stop the backend we started too.
// (Force Quit and crashes can't be caught here; the backend notices those itself:
// backend/app/server.py exits when the app that started it is gone.)
for (const signal of ['SIGTERM', 'SIGINT', 'SIGHUP'] as const) {
  process.on(signal, () => {
    store?.flush();
    backend?.stop();
    app.exit(0);
  });
}

