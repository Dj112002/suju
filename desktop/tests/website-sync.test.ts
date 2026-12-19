// The cat follows the website's pet settings (src/main/websiteSync.ts).
import { describe, expect, it, vi } from 'vitest';
import { fromWebsite, websiteVisible, WebsiteSync } from '../src/main/websiteSync';
import { DEFAULT_SETTINGS, mergeSettings, petColors } from '../src/shared/settings';

/** Shaped like the backend's GET /api/settings answer. */
const WEBSITE = {
  mode: 'developer',
  coat: 'peach',
  eyes: 'emerald',
  custom_fur_color: null,
  custom_fur_shade: null,
  custom_eye_color: null,
  quiet_hours: { enabled: false, start: '23:00:00', end: '07:30:00' },
  message_categories: { greeting: false, charging: true, time_of_day: false, spend: true },
  pin: { pinned: false, x: null, y: null },
  wander: false,
  colors: { furColor: 'FFF8D6BE', furShade: '99C28F6E', eyeColor: 'FF3FAE7A' },
};

describe('fromWebsite', () => {
  it('maps the website settings to desktop settings', () => {
    const next = mergeSettings(DEFAULT_SETTINGS, fromWebsite(WEBSITE));
    expect(next.coatId).toBe('peach');
    expect(next.eyesId).toBe('emerald');
    expect(petColors(next)).toEqual(WEBSITE.colors);
    expect(next.wander).toBe(false);
    expect(next.quietHours).toEqual({ enabled: false, start: '23:00', end: '07:30' });
    expect(next.messageCategories.greeting).toBe(false);
    expect(next.messageCategories.timeOfDay).toBe(false);
    expect(next.messageCategories.idle).toBe(DEFAULT_SETTINGS.messageCategories.idle); // not sent: kept
    // desktop-only settings are never touched
    expect(next.petSize).toBe(DEFAULT_SETTINGS.petSize);
    expect(next.dataSource).toEqual(DEFAULT_SETTINGS.dataSource);
  });

  it('follows the website mode (normal = just a companion)', () => {
    expect(DEFAULT_SETTINGS.mode).toBe('developer');
    const normal = mergeSettings(DEFAULT_SETTINGS, fromWebsite({ ...WEBSITE, mode: 'normal' }));
    expect(normal.mode).toBe('normal');
    expect(mergeSettings(normal, fromWebsite(WEBSITE)).mode).toBe('developer');
    expect(fromWebsite({ mode: 'party' })).toEqual({});
    expect(mergeSettings(normal, { mode: 'party' }).mode).toBe('normal'); // junk is ignored
  });

  it('uses "Custom…" colours even though they have no preset id', () => {
    const custom = { ...WEBSITE, coat: 'custom', colors: { ...WEBSITE.colors, furColor: 'FF112233' } };
    const next = mergeSettings(DEFAULT_SETTINGS, fromWebsite(custom));
    expect(next.coatId).toBe(DEFAULT_SETTINGS.coatId);
    expect(petColors(next).furColor).toBe('FF112233');
  });

  it('ignores junk', () => {
    expect(fromWebsite(null)).toEqual({});
    expect(fromWebsite('nope')).toEqual({});
    const bad = { coat: 'rainbow', colors: { furColor: 'red' }, wander: 'yes', quiet_hours: { enabled: true } };
    expect(fromWebsite(bad)).toEqual({});
  });

  it('presets are used when no website colours are set', () => {
    const s = mergeSettings(DEFAULT_SETTINGS, { coatId: 'charcoal', colors: null });
    expect(petColors(s).furColor).toBe('FF5E6372');
    expect(mergeSettings(DEFAULT_SETTINGS, { colors: { furColor: 'zz' } }).colors).toBeNull();
  });
});

describe('WebsiteSync', () => {
  it('reads the settings from 127.0.0.1 with the pet token and applies them', async () => {
    const fetchImpl = vi.fn(async () => new Response(JSON.stringify(WEBSITE), { status: 200 }));
    const apply = vi.fn();
    const sync = new WebsiteSync({ port: 8765, token: 'tok', apply, fetchImpl: fetchImpl as typeof fetch });
    await sync.check();
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe('http://127.0.0.1:8765/api/settings');
    expect((init.headers as Record<string, string>).Authorization).toBe('Bearer tok');
    expect(apply).toHaveBeenCalledWith(fromWebsite(WEBSITE), undefined);
  });

  it('passes on the website Show/Hide switch', async () => {
    expect(websiteVisible({ visible: false })).toBe(false);
    expect(websiteVisible({ visible: 'no' })).toBeUndefined();
    const body = JSON.stringify({ ...WEBSITE, visible: false });
    const fetchImpl = vi.fn(async () => new Response(body, { status: 200 }));
    const apply = vi.fn();
    await new WebsiteSync({ port: 8765, token: 'tok', apply, fetchImpl: fetchImpl as typeof fetch }).check();
    expect(apply).toHaveBeenCalledWith(fromWebsite(WEBSITE), false);
  });

  it('keeps the current settings when the backend is down or says no', async () => {
    const apply = vi.fn();
    const down = vi.fn(async () => {
      throw new TypeError('fetch failed');
    });
    await new WebsiteSync({ port: 1, token: 't', apply, fetchImpl: down as typeof fetch }).check();
    const refused = vi.fn(async () => new Response('{}', { status: 401 }));
    await new WebsiteSync({ port: 1, token: 't', apply, fetchImpl: refused as typeof fetch }).check();
    expect(apply).not.toHaveBeenCalled();
  });
});
