/**
 * The desktop app's settings: what they are, their defaults, and how to
 * clean up a settings file that may be old, hand-edited or broken.
 *
 * The main process saves them as JSON in the app's user-data folder
 * (on a Mac: ~/Library/Application Support/SuJu/settings.json).
 * With real data on, the website's choices (colours, wander, topics, quiet hours)
 * are copied in from the backend (src/main/websiteSync.ts).
 *
 * No secrets live here: the backend's pet token is read from ~/.suju/pet_token
 * (see src/main/petToken.ts), never stored in this file.
 *
 * Version 2 (2026-12-18): the real backend became the default data source. A
 * version-1 file switches to it once; picking "demo data" in the tray after that sticks.
 */
import { MESSAGE_CATEGORIES, type MessageCategory } from './brain/catalogue';
import { parseHHMM } from './brain/time';
import { COATS, DEFAULT_COAT_ID, DEFAULT_EYES_ID, EYES, resolveColors, type PetColors } from './coats';
import type { SpendSourceKind } from './spend';

export interface PinnedSpot {
  /** Electron's id of the display SuJu was pinned on */
  displayId: number;
  /** top-left of SuJu's box inside that display's work area, in CSS pixels */
  x: number;
  y: number;
}

export interface DesktopSettings {
  /** bump when the shape changes, so old files can be upgraded */
  version: 2;
  /** normal = just a companion (no money talk); developer = also cost tracking (Architecture §1) */
  mode: PetMode;
  coatId: string;
  eyesId: string;
  /** exact colours from the website (also "Custom…" ones); null = use coatId/eyesId */
  colors: PetColors | null;
  /** width = height of SuJu's box on screen, in CSS pixels */
  petSize: number;
  /** pin mode: SuJu stays where you put her */
  pinned: boolean;
  /** where she was pinned (null = not pinned yet) */
  pinnedAt: PinnedSpot | null;
  /** walk around and peek after the first 10 minutes */
  wander: boolean;
  /** which kinds of lines SuJu may say */
  messageCategories: Record<MessageCategory, boolean>;
  /** quiet hours: sleepy and silent */
  quietHours: { enabled: boolean; start: string; end: string };
  /** minutes between water/stretch reminders (when that category is on) */
  reminderEveryMin: number;
  /** where spending data comes from: made-up demo data, or the real backend */
  dataSource: { kind: SpendSourceKind; port: number };
}

export type PetMode = 'normal' | 'developer';

export const PET_SIZE = { min: 90, max: 260, default: 150 } as const;
export const DEFAULT_BACKEND_PORT = 8765;

export const DEFAULT_SETTINGS: DesktopSettings = {
  version: 2,
  mode: 'developer',
  coatId: DEFAULT_COAT_ID,
  eyesId: DEFAULT_EYES_ID,
  colors: null,
  petSize: PET_SIZE.default,
  pinned: false,
  pinnedAt: null,
  wander: true,
  messageCategories: {
    greeting: true,
    timeOfDay: true,
    reminders: false, // opt-in (Architecture §4.7)
    idle: true,
    spend: true,
    budget: true,
  },
  quietHours: { enabled: true, start: '22:00', end: '07:00' },
  reminderEveryMin: 45,
  dataSource: { kind: 'http', port: DEFAULT_BACKEND_PORT },
};

// ───────────── small "is this the right kind of value?" helpers ─────────────

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}
function bool(value: unknown, fallback: boolean): boolean {
  return typeof value === 'boolean' ? value : fallback;
}
function num(value: unknown, fallback: number, min: number, max: number): number {
  if (typeof value !== 'number' || !Number.isFinite(value)) return fallback;
  return Math.min(max, Math.max(min, value));
}
function colors(value: unknown, fallback: PetColors | null): PetColors | null {
  if (value === null) return null;
  if (!isRecord(value)) return fallback;
  const ok = (v: unknown): v is string => typeof v === 'string' && /^[0-9A-Fa-f]{8}$/.test(v);
  const { furColor, furShade, eyeColor } = value;
  return ok(furColor) && ok(furShade) && ok(eyeColor) ? { furColor, furShade, eyeColor } : fallback;
}
function time(value: unknown, fallback: string): string {
  return typeof value === 'string' && parseHHMM(value) !== null ? value.trim() : fallback;
}

/**
 * Turn anything (parsed JSON, a partial update, garbage) into complete,
 * valid settings. Unknown keys are dropped; bad values fall back to `base`.
 */
export function sanitizeSettings(raw: unknown, base: DesktopSettings = DEFAULT_SETTINGS): DesktopSettings {
  const r = isRecord(raw) ? raw : {};

  const coatId = typeof r.coatId === 'string' && COATS.some((c) => c.id === r.coatId) ? r.coatId : base.coatId;
  const eyesId = typeof r.eyesId === 'string' && EYES.some((e) => e.id === r.eyesId) ? r.eyesId : base.eyesId;

  const rawCats = isRecord(r.messageCategories) ? r.messageCategories : {};
  const messageCategories = { ...base.messageCategories };
  for (const category of MESSAGE_CATEGORIES) {
    messageCategories[category] = bool(rawCats[category], base.messageCategories[category]);
  }

  const rawQuiet = isRecord(r.quietHours) ? r.quietHours : {};
  const quietHours = {
    enabled: bool(rawQuiet.enabled, base.quietHours.enabled),
    start: time(rawQuiet.start, base.quietHours.start),
    end: time(rawQuiet.end, base.quietHours.end),
  };

  let pinnedAt = base.pinnedAt;
  if (r.pinnedAt === null) pinnedAt = null;
  else if (isRecord(r.pinnedAt)) {
    const p = r.pinnedAt;
    if (typeof p.displayId === 'number' && Number.isFinite(p.x) && Number.isFinite(p.y)) {
      pinnedAt = { displayId: p.displayId, x: Number(p.x), y: Number(p.y) };
    }
  }

  const rawSource = isRecord(r.dataSource) ? r.dataSource : {};
  // Files older than version 2 had demo data as the default, so they move to the backend once.
  const kind: SpendSourceKind =
    r.version === 2 && (rawSource.kind === 'mock' || rawSource.kind === 'http')
      ? rawSource.kind
      : base.dataSource.kind;
  const port = Math.round(num(rawSource.port, base.dataSource.port, 1, 65535));

  return {
    version: 2,
    mode: r.mode === 'normal' || r.mode === 'developer' ? r.mode : base.mode,
    coatId,
    eyesId,
    colors: colors(r.colors, base.colors),
    petSize: Math.round(num(r.petSize, base.petSize, PET_SIZE.min, PET_SIZE.max)),
    pinned: bool(r.pinned, base.pinned),
    pinnedAt,
    wander: bool(r.wander, base.wander),
    messageCategories,
    quietHours,
    reminderEveryMin: Math.round(num(r.reminderEveryMin, base.reminderEveryMin, 5, 24 * 60)),
    dataSource: { kind, port },
  };
}

/**
 * Apply a partial change on top of the current settings.
 * Nested objects (categories, quiet hours, data source) are merged, not replaced.
 */
export function mergeSettings(current: DesktopSettings, patch: unknown): DesktopSettings {
  if (!isRecord(patch)) return current;
  const merged: Record<string, unknown> = { ...current, ...patch };
  for (const key of ['messageCategories', 'quietHours', 'dataSource'] as const) {
    if (isRecord(patch[key])) merged[key] = { ...current[key], ...patch[key] };
  }
  merged.version = current.version; // a patch can't turn on the old-file migration
  return sanitizeSettings(merged, current);
}

/** The colours to put on SuJu: the website's exact ones, else the coat/eye presets. */
export function petColors(s: DesktopSettings): PetColors {
  return s.colors ?? resolveColors(s.coatId, s.eyesId);
}
