/**
 * Task: the pet talks to the real backend by default, with the token from
 * ~/.suju/pet_token, and never shows numbers it can't vouch for.
 */
import { describe, expect, it } from 'vitest';
import { chooseSource } from '../src/data/createSource';
import { readPetToken, type TokenFs } from '../src/main/petToken';
import { DEFAULT_SETTINGS, mergeSettings, sanitizeSettings } from '../src/shared/settings';
import { CANT_REACH, shownSummary, trustedState, type SpendState } from '../src/shared/spend';
import { summary } from './helpers';

const TOKEN = 'a'.repeat(20) + 'B-c_9'.repeat(5); // 45 url-safe characters

function fakeFs(files: Record<string, { mode: number; text: string; dir?: boolean }>): TokenFs {
  return {
    statSync(file) {
      const f = files[file];
      if (!f) throw Object.assign(new Error('ENOENT'), { code: 'ENOENT' });
      return { mode: f.mode, isFile: () => !f.dir };
    },
    readFileSync(file) {
      const f = files[file];
      if (!f) throw new Error('ENOENT');
      return f.text;
    },
  };
}

describe('reading ~/.suju/pet_token', () => {
  const posix = process.platform !== 'win32';

  it('reads a private token file', () => {
    const fs = fakeFs({ '/t': { mode: 0o100600, text: `${TOKEN}\n` } });
    expect(readPetToken('/t', fs)).toEqual({ ok: true, token: TOKEN });
  });

  it('says "missing" when the backend has not made it yet', () => {
    expect(readPetToken('/nope', fakeFs({}))).toEqual({ ok: false, reason: 'missing' });
  });

  it.runIf(posix)('refuses a file other users could read', () => {
    const fs = fakeFs({ '/t': { mode: 0o100644, text: TOKEN } });
    expect(readPetToken('/t', fs)).toEqual({ ok: false, reason: 'not-private' });
  });

  it('refuses folders and odd content', () => {
    expect(readPetToken('/d', fakeFs({ '/d': { mode: 0o40700, text: '', dir: true } }))).toEqual({
      ok: false,
      reason: 'not-a-file',
    });
    for (const text of ['', 'short', `${TOKEN} extra`, 'x'.repeat(300)]) {
      const fs = fakeFs({ '/t': { mode: 0o100600, text } });
      expect(readPetToken('/t', fs)).toEqual({ ok: false, reason: 'bad-content' });
    }
  });
});

describe('choosing the backend', () => {
  it('uses the pet token, and SUJU_API_TOKEN overrides it', () => {
    expect(chooseSource(DEFAULT_SETTINGS, {}, TOKEN)).toMatchObject({ kind: 'http', port: 8765, token: TOKEN });
    expect(chooseSource(DEFAULT_SETTINGS, { SUJU_API_TOKEN: 'override' }, TOKEN).token).toBe('override');
    expect('token' in chooseSource(DEFAULT_SETTINGS, {})).toBe(false);
  });

  it('no longer takes a hand-copied login cookie', () => {
    expect('sessionCookie' in chooseSource(DEFAULT_SETTINGS, { SUJU_SESSION: 'abc' }, TOKEN)).toBe(false);
  });

  it('moves an old (version 1) settings file from demo data to the backend once', () => {
    const old = sanitizeSettings({ version: 1, dataSource: { kind: 'mock', port: 8765 } });
    expect(old.version).toBe(2);
    expect(old.dataSource.kind).toBe('http');
    // After that, choosing demo data in the tray sticks (also after a restart).
    const demo = mergeSettings(old, { dataSource: { kind: 'mock' }, version: 1 });
    expect(demo.dataSource.kind).toBe('mock');
    expect(sanitizeSettings(JSON.parse(JSON.stringify(demo))).dataSource.kind).toBe('mock');
  });
});

describe('never show numbers we cannot vouch for', () => {
  const s = summary(8, 10);
  const state = (patch: Partial<SpendState>): SpendState => ({ kind: 'http', status: 'live', summary: s, ...patch });

  it('shows live backend numbers and demo numbers', () => {
    expect(shownSummary(state({}))).toBe(s);
    expect(shownSummary(state({ kind: 'mock', status: 'offline' }))).toBe(s);
  });

  it('hides the last numbers while offline or connecting', () => {
    expect(shownSummary(state({ status: 'offline' }))).toBeNull();
    expect(shownSummary(state({ status: 'connecting' }))).toBeNull();
    expect(trustedState(state({ status: 'offline' }))).toEqual({ kind: 'http', status: 'offline', summary: null });
    expect(shownSummary(null)).toBeNull();
  });

  it('has the agreed offline wording', () => {
    expect(CANT_REACH).toBe("can't reach tracker");
  });
});
