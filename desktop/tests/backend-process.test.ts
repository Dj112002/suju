// The app starts / reuses / stops the backend by itself (src/main/backendProcess.ts).
import type { ChildProcess } from 'node:child_process';
import { EventEmitter } from 'node:events';
import { describe, expect, it, vi } from 'vitest';
import { BackendProcess, backendIsUp, findBackend, type BackendCommand } from '../src/main/backendProcess';

const CMD: BackendCommand = { command: '/x/python', args: ['-m', 'app.server'], cwd: '/x' };

/** A pretend child process: `exit(code)` makes it stop by itself. */
function fakeChild() {
  const child = new EventEmitter() as EventEmitter & { pid: number; exitCode: number | null; kill: ReturnType<typeof vi.fn> };
  child.pid = 4242;
  child.exitCode = null;
  child.kill = vi.fn(() => {
    child.exitCode = 0;
    child.emit('exit', 0, 'SIGTERM');
    return true;
  });
  return child;
}

function setup(up = false, find: BackendCommand | null = CMD) {
  const children: ReturnType<typeof fakeChild>[] = [];
  const spawn = vi.fn(() => {
    const c = fakeChild();
    children.push(c);
    return c as unknown as ChildProcess;
  });
  const backend = new BackendProcess({
    port: 8765,
    find: () => find,
    spawn,
    isUp: async () => up,
    maxRestarts: 2,
    restartDelayMs: 10,
  });
  return { backend, spawn, children };
}

describe('findBackend', () => {
  const base = { resourcesPath: '/Apps/SuJu.app/Contents/Resources', appPath: '/repo/desktop' };

  it('development: the backend .venv next to the desktop folder', () => {
    const found = findBackend({ ...base, isPackaged: false, exists: () => true });
    expect(found).toEqual({
      command: '/repo/backend/.venv/bin/python',
      args: ['-m', 'app.server'],
      cwd: '/repo/backend',
    });
  });

  it('packaged app: the bundled program; null when missing', () => {
    const found = findBackend({ ...base, isPackaged: true, exists: () => true });
    expect(found?.command).toBe('/Apps/SuJu.app/Contents/Resources/suju-backend/suju-backend');
    expect(findBackend({ ...base, isPackaged: true, exists: () => false })).toBeNull();
  });
});

describe('BackendProcess', () => {
  it('uses a backend that is already running and leaves it alone', async () => {
    const { backend, spawn } = setup(true);
    expect(await backend.start()).toBe('external');
    backend.stop();
    expect(spawn).not.toHaveBeenCalled();
  });

  it('starts its own on the right port and stops it on quit', async () => {
    const { backend, spawn, children } = setup(false);
    expect(await backend.start()).toBe('running');
    const [command, args, options] = spawn.mock.calls[0] as unknown as [string, string[], { cwd: string; env: Record<string, string> }];
    expect([command, args, options.cwd]).toEqual([CMD.command, CMD.args, CMD.cwd]);
    expect(options.env.SUJU_PORT).toBe('8765');
    expect(options.env.SUJU_EXIT_WITH_PARENT).toBe('1'); // stops itself if the app dies
    backend.stop();
    expect(children[0].kill).toHaveBeenCalledWith('SIGTERM');
    expect(backend.state).toBe('stopped');
  });

  it('restarts after a crash a few times, then gives up', async () => {
    vi.useFakeTimers();
    try {
      const { backend, spawn, children } = setup(false);
      await backend.start();
      for (let i = 0; i < 3; i++) {
        children[i].exitCode = 1;
        children[i].emit('exit', 1, null);
        await vi.advanceTimersByTimeAsync(20);
      }
      expect(spawn).toHaveBeenCalledTimes(3); // first start + 2 restarts
      expect(backend.state).toBe('gave-up');
    } finally {
      vi.useRealTimers();
    }
  });

  it('says "missing" when the backend program is not there', async () => {
    const { backend, spawn } = setup(false, null);
    expect(await backend.start()).toBe('missing');
    expect(spawn).not.toHaveBeenCalled();
  });
});

describe('backendIsUp', () => {
  it('asks /api/health on 127.0.0.1', async () => {
    const ok = vi.fn(async () => new Response('{"ok":true}', { status: 200 }));
    expect(await backendIsUp(9000, ok as typeof fetch)).toBe(true);
    expect((ok.mock.calls[0] as unknown as [string])[0]).toBe('http://127.0.0.1:9000/api/health');
    const down = vi.fn(async () => {
      throw new TypeError('fetch failed');
    });
    expect(await backendIsUp(9000, down as typeof fetch)).toBe(false);
  });
});
