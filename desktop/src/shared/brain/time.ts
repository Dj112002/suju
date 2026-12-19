/**
 * COPIED UNCHANGED from mobile/src/brain/time.ts (the phone app), 2026-12-12.
 * If you fix a bug here, fix it there too.
 */
/**
 * Small, pure time helpers for the message brain.
 * Everything works in the phone's LOCAL time and takes the time as an
 * argument (ms timestamp), so tests can use fixed dates.
 */

export type PartOfDay = 'morning' | 'afternoon' | 'evening' | 'night';

export const MINUTE_MS = 60_000;

/**
 * Parse "HH:MM" (24h) into minutes after midnight, e.g. "07:30" -> 450.
 * Returns null when the text is not a valid time.
 */
export function parseHHMM(text: string): number | null {
  const match = /^(\d{1,2}):(\d{2})$/.exec(text.trim());
  if (!match) return null;
  const hours = Number(match[1]);
  const minutes = Number(match[2]);
  if (hours > 23 || minutes > 59) return null;
  return hours * 60 + minutes;
}

/** Minutes after local midnight for a timestamp, e.g. 13:05 -> 785. */
export function minutesOfDay(now: number): number {
  const d = new Date(now);
  return d.getHours() * 60 + d.getMinutes();
}

/** Local hour 0..23 for a timestamp. */
export function hourOf(now: number): number {
  return new Date(now).getHours();
}

/**
 * True when `now` is inside the quiet-hours window.
 * Handles windows that cross midnight (e.g. 22:00 -> 07:00).
 * The start minute is inside, the end minute is outside.
 */
export function isInQuietHours(
  now: number,
  quietHours: { enabled: boolean; start: string; end: string },
): boolean {
  if (!quietHours.enabled) return false;
  const start = parseHHMM(quietHours.start);
  const end = parseHHMM(quietHours.end);
  if (start === null || end === null || start === end) return false;

  const m = minutesOfDay(now);
  if (start < end) {
    // Same-day window, e.g. 13:00 -> 15:00
    return m >= start && m < end;
  }
  // Window crosses midnight, e.g. 22:00 -> 07:00
  return m >= start || m < end;
}

/** morning 5–11, afternoon 12–17, evening 18–22, night otherwise. */
export function partOfDay(now: number): PartOfDay {
  const h = hourOf(now);
  if (h >= 5 && h <= 11) return 'morning';
  if (h >= 12 && h <= 17) return 'afternoon';
  if (h >= 18 && h <= 22) return 'evening';
  return 'night';
}

/** Local calendar day as "YYYY-MM-DD" (used for "once per day" lines). */
export function dayKey(now: number): string {
  const d = new Date(now);
  const mm = String(d.getMonth() + 1).padStart(2, '0');
  const dd = String(d.getDate()).padStart(2, '0');
  return `${d.getFullYear()}-${mm}-${dd}`;
}
