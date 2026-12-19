/**
 * The SuJu app starts the backend (dashboard + API) by itself, so you only open one app.
 *
 *   - If a backend already answers on 127.0.0.1:<port> (you started it by hand), it is used
 *     as is and left alone on quit.
 *   - Otherwise the app starts it in the background and stops it when you quit SuJu.
 *     If it crashes, it is restarted a few times.
 *
 * Which backend program:
 *   packaged app: <SuJu.app>/Contents/Resources/suju-backend/suju-backend (PyInstaller bundle,
 *                 backend/packaging/suju-backend.spec; copied in by scripts/package.mjs)
 *   development:  ../backend/.venv/bin/python -m app.server   (next to the desktop/ folder)
 * SUJU_NO_BACKEND=1 turns this off (for testing).
 */
import type { ChildProcess, SpawnOptions } from 'node:child_process';
import path from 'node:path';

export interface BackendCommand {
  command: string;
  args: string[];
  cwd: string;
}

export interface FindOptions {
  isPackaged: boolean;
  /** Electron's process.resourcesPath (packaged app) */
  resourcesPath: string;
  /** Electron's app.getAppPath() (the desktop/ folder in development) */
  appPath: string;
  exists: (file: string) => boolean;
}

/** Where the backend program is, or null if it can't be found. */
export function findBackend(o: FindOptions): BackendCommand | null {
  if (o.isPackaged) {
    const dir = path.join(o.resourcesPath, 'suju-backend');
    const exe = path.join(dir, 'suju-backend');
    return o.exists(exe) ? { command: exe, args: [], cwd: dir } : null;
  }
  const backendDir = path.resolve(o.appPath, '..', 'backend');
  const python = path.join(backendDir, '.venv', 'bin', 'python');
  return o.exists(python) ? { command: python, args: ['-m', 'app.server'], cwd: backendDir } : null;
}

export interface BackendProcessOptions {
  port: number;
  find: () => BackendCommand | null;
  spawn: (command: string, args: string[], options: SpawnOptions) => ChildProcess;
  /** true if a SuJu backend answers GET /api/health on the port */
  isUp: (port: number) => Promise<boolean>;
  /** where the backend's output goes (a file descriptor), or 'ignore' */
  logTo?: number | 'ignore';
  log?: (message: string) => void;
  /** restarts allowed after crashes (then it gives up until the app restarts) */
  maxRestarts?: number;
  restartDelayMs?: number;
}

export type BackendState = 'idle' | 'external' | 'running' | 'missing' | 'gave-up' | 'stopped';

export class BackendProcess {
  private child: ChildProcess | null = null;
  private restarts = 0;
  private stopping = false;
  private retryTimer: ReturnType<typeof setTimeout> | null = null;
  state: BackendState = 'idle';

  constructor(private readonly o: BackendProcessOptions) {}

  /** Use a running backend, or start ours. */
  async start(): Promise<BackendState> {
    this.stopping = false;
    if (await this.o.isUp(this.o.port)) {
      this.state = 'external';
      this.o.log?.(`backend already running on port ${this.o.port}; using it`);
      return this.state;
    }
    const cmd = this.o.find();
    if (!cmd) {
      this.state = 'missing';
      this.o.log?.('backend program not found; start it by hand (see README)');
      return this.state;
    }
    this.launch(cmd);
    return this.state;
  }

  private launch(cmd: BackendCommand): void {
    const out = this.o.logTo ?? 'ignore';
    const child = this.o.spawn(cmd.command, cmd.args, {
      cwd: cmd.cwd,
      // SUJU_EXIT_WITH_PARENT: the backend stops by itself if SuJu is force-quit or crashes.
      env: { ...process.env, SUJU_PORT: String(this.o.port), PYTHONUNBUFFERED: '1', SUJU_EXIT_WITH_PARENT: '1' },
      stdio: ['ignore', out, out],
    });
    this.child = child;
    this.state = 'running';
    this.o.log?.(`backend started (pid ${child.pid ?? '?'})`);
    child.on('exit', (code, signal) => {
      if (this.child !== child) return;
      this.child = null;
      if (this.stopping) return;
      this.o.log?.(`backend stopped by itself (code ${code}, signal ${signal})`);
      if (this.restarts >= (this.o.maxRestarts ?? 3)) {
        this.state = 'gave-up';
        return;
      }
      this.restarts += 1;
      this.retryTimer = setTimeout(() => {
        this.retryTimer = null;
        if (!this.stopping) void this.start();
      }, this.o.restartDelayMs ?? 5000);
    });
    child.on('error', (err) => this.o.log?.(`backend could not start: ${err.message}`));
  }

  /** Stop the backend if we started it (a backend you started by hand is left running). */
  stop(): void {
    this.stopping = true;
    if (this.retryTimer) clearTimeout(this.retryTimer);
    this.retryTimer = null;
    if (this.child && this.child.exitCode === null) this.child.kill('SIGTERM');
    this.child = null;
    if (this.state === 'running') this.state = 'stopped';
  }
}

/** GET http://127.0.0.1:<port>/api/health → true if the SuJu backend answers. */
export async function backendIsUp(port: number, fetchImpl: typeof fetch = fetch): Promise<boolean> {
  try {
    const r = await fetchImpl(`http://127.0.0.1:${port}/api/health`, { signal: AbortSignal.timeout(1500) });
    return r.ok;
  } catch {
    return false;
  }
}
