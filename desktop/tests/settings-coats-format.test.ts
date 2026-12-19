import { existsSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import { chooseSource } from '../src/data/createSource';
import { argbToNumber, COATS, EYES, resolveColors } from '../src/shared/coats';
import { formatPercentNumber, formatRunway, formatTokens, formatUsd } from '../src/shared/format';
import { DEFAULT_SETTINGS, mergeSettings, sanitizeSettings } from '../src/shared/settings';

describe('settings', () => {
  it('fills in defaults for an empty or broken file', () => {
    expect(sanitizeSettings(undefined)).toEqual(DEFAULT_SETTINGS);
    expect(sanitizeSettings('garbage')).toEqual(DEFAULT_SETTINGS);
    expect(sanitizeSettings([1, 2, 3])).toEqual(DEFAULT_SETTINGS);
  });

  it('defaults: the real backend, wander on, reminders opt-in', () => {
    expect(DEFAULT_SETTINGS.dataSource.kind).toBe('http');
    expect(DEFAULT_SETTINGS.wander).toBe(true);
    expect(DEFAULT_SETTINGS.messageCategories.reminders).toBe(false);
  });

  it('rejects bad values but keeps good ones', () => {
    const s = sanitizeSettings({
      coatId: 'rainbow', // unknown preset
      eyesId: 'emerald',
      petSize: 10_000, // too big: clamped
      quietHours: { enabled: false, start: '25:99', end: '06:30' },
      dataSource: { kind: 'ftp', port: 99_999 },
      pinnedAt: { displayId: 1, x: 'left', y: 2 },
      surprise: 'dropped',
    });
    expect(s.coatId).toBe(DEFAULT_SETTINGS.coatId);
    expect(s.eyesId).toBe('emerald');
    expect(s.petSize).toBe(260);
    expect(s.quietHours).toEqual({ enabled: false, start: DEFAULT_SETTINGS.quietHours.start, end: '06:30' });
    expect(s.dataSource).toEqual({ kind: 'http', port: 65535 });
    expect(s.pinnedAt).toBeNull();
    expect('surprise' in s).toBe(false);
  });

  it('merges nested changes instead of replacing them', () => {
    const next = mergeSettings(DEFAULT_SETTINGS, { messageCategories: { idle: false }, dataSource: { kind: 'http' } });
    expect(next.messageCategories.idle).toBe(false);
    expect(next.messageCategories.spend).toBe(true);
    expect(next.dataSource).toEqual({ kind: 'http', port: DEFAULT_SETTINGS.dataSource.port });
    expect(mergeSettings(DEFAULT_SETTINGS, { pinnedAt: { displayId: 7, x: 10, y: 20 } }).pinnedAt).toEqual({
      displayId: 7,
      x: 10,
      y: 20,
    });
  });
});

describe('choosing the data source', () => {
  it('uses the settings unless an environment variable overrides them', () => {
    expect(chooseSource(DEFAULT_SETTINGS, {}).kind).toBe('http');
    expect(chooseSource(DEFAULT_SETTINGS, { SUJU_DATA: 'mock', SUJU_PORT: '9000' })).toMatchObject({
      kind: 'mock',
      port: 9000,
    });
    expect(chooseSource(DEFAULT_SETTINGS, { SUJU_PORT: 'abc' }).port).toBe(DEFAULT_SETTINGS.dataSource.port);
    expect(chooseSource(DEFAULT_SETTINGS, { SUJU_MOCK_SPEED: '20' }).mockSpeed).toBe(20);
  });
});

describe('coats and colours', () => {
  it('converts AARRGGBB text to the number Rive wants', () => {
    expect(argbToNumber('FFA7B4CB')).toBe(0xffa7b4cb);
    expect(argbToNumber('#b85d6b8c')).toBe(0xb85d6b8c);
    expect(argbToNumber('5C8FD6')).toBe(0xff5c8fd6); // 6 digits = opaque
    expect(argbToNumber('nope')).toBe(0xff000000);
  });

  it('falls back to the default coat and eyes for unknown ids', () => {
    expect(resolveColors('nope', 'nope')).toEqual({ furColor: 'FFA7B4CB', furShade: 'B85D6B8C', eyeColor: 'FF5C8FD6' });
  });

  // backend/config/coats.yaml is the single source of truth (Architecture §4.4).
  const yamlPath = path.resolve(__dirname, '../../backend/config/coats.yaml');
  it.skipIf(!existsSync(yamlPath))('matches backend/config/coats.yaml', () => {
    const yaml = readFileSync(yamlPath, 'utf8');
    const values = (key: string) => [...yaml.matchAll(new RegExp(`${key}:\\s*"([0-9A-Fa-f]{8})"`, 'g'))].map((m) => m[1]);
    expect(values('furColor')).toEqual(COATS.map((c) => c.furColor));
    expect(values('furShade')).toEqual(COATS.map((c) => c.furShade));
    expect(values('eyeColor')).toEqual(EYES.map((e) => e.eyeColor));
  });
});

describe('format', () => {
  it('money', () => {
    expect(formatUsd(6.4)).toBe('$6.40');
    expect(formatUsd(0.004)).toBe('$0.004');
    expect(formatUsd(-1.5)).toBe('-$1.50');
    expect(formatUsd(4629.63)).toBe('$4,630');
    expect(formatUsd(null)).toBe('--');
  });
  it('tokens', () => {
    expect(formatTokens(950)).toBe('950');
    expect(formatTokens(12_300)).toBe('12.3k');
    expect(formatTokens(12_000)).toBe('12k');
    expect(formatTokens(2_500_000)).toBe('2.5M');
  });
  it('percent and runway', () => {
    expect(formatPercentNumber(0.384)).toBe('38');
    expect(formatRunway(0.5)).toBe('about 30 min');
    expect(formatRunway(9.4)).toBe('about 9 h');
    expect(formatRunway(80)).toBe('about 3 days');
    expect(formatRunway(null)).toBe('--');
  });
});
