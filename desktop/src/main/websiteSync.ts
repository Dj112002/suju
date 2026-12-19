/**
 * The cat follows the settings you pick on the website (Settings page of the backend).
 *
 * Every few seconds this asks the backend for GET /api/settings, using the same
 * read-only pet token as the spending data (it can read settings, never change them).
 * What the website decides: mode (normal / developer), coat + eye colours,
 * wandering, speech-bubble topics and quiet hours, and the Show/Hide switch. What stays desktop-only (tray menu): size, pin, data source.
 *
 * If the backend can't be reached, nothing changes; the cat keeps its last settings.
 */
import type { PetColors } from '../shared/coats';
import { COATS, EYES } from '../shared/coats';
import type { MessageCategory } from '../shared/brain/catalogue';
import type { DesktopSettings } from '../shared/settings';

export const WEBSITE_SYNC_EVERY_MS = 4000;

/** Website (snake_case) topic name → the desktop's name. Topics the desktop lacks are skipped. */
const CATEGORY_NAMES: Record<string, MessageCategory> = {
  greeting: 'greeting',
  time_of_day: 'timeOfDay',
  reminders: 'reminders',
  idle: 'idle',
  spend: 'spend',
  budget: 'budget',
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

const ARGB = /^[0-9A-Fa-f]{8}$/;

/** "23:00:00" → "23:00" */
function hhmm(value: unknown): string | undefined {
  return typeof value === 'string' && /^\d{2}:\d{2}/.test(value) ? value.slice(0, 5) : undefined;
}

/**
 * Turn the backend's GET /api/settings answer into a desktop settings patch.
 * Unknown or broken parts are left out (the desktop keeps what it has).
 */
export function fromWebsite(body: unknown): Partial<DesktopSettings> {
  if (!isRecord(body)) return {};
  const patch: Partial<DesktopSettings> = {};

  if (body.mode === 'normal' || body.mode === 'developer') patch.mode = body.mode;
  if (typeof body.coat === 'string' && COATS.some((c) => c.id === body.coat)) patch.coatId = body.coat;
  if (typeof body.eyes === 'string' && EYES.some((e) => e.id === body.eyes)) patch.eyesId = body.eyes;
  // The resolved colours also cover "Custom…" colours, which have no preset id.
  const c = body.colors;
  if (isRecord(c) && [c.furColor, c.furShade, c.eyeColor].every((v) => typeof v === 'string' && ARGB.test(v))) {
    patch.colors = { furColor: c.furColor, furShade: c.furShade, eyeColor: c.eyeColor } as PetColors;
  }

  if (typeof body.wander === 'boolean') patch.wander = body.wander;

  const q = body.quiet_hours;
  if (isRecord(q) && typeof q.enabled === 'boolean') {
    const start = hhmm(q.start);
    const end = hhmm(q.end);
    if (start && end) patch.quietHours = { enabled: q.enabled, start, end };
  }

  if (isRecord(body.message_categories)) {
    const cats: Partial<Record<MessageCategory, boolean>> = {};
    for (const [name, on] of Object.entries(body.message_categories)) {
      const ours = CATEGORY_NAMES[name];
      if (ours && typeof on === 'boolean') cats[ours] = on;
    }
    if (Object.keys(cats).length) patch.messageCategories = cats as Record<MessageCategory, boolean>;
  }
  return patch;
}

/** The website's "Show SuJu on the desktop" switch (undefined if the answer has none). */
export function websiteVisible(body: unknown): boolean | undefined {
  return isRecord(body) && typeof body.visible === 'boolean' ? body.visible : undefined;
}

export interface WebsiteSyncOptions {
  port: number;
  token: string;
  /** called each time the website's settings were read: a settings patch + the Show/Hide switch */
  apply: (patch: Partial<DesktopSettings>, visible: boolean | undefined) => void;
  everyMs?: number;
  fetchImpl?: typeof fetch;
}

/** Polls the backend for the website's pet settings. Only talks to 127.0.0.1. */
export class WebsiteSync {
  private timer: ReturnType<typeof setInterval> | null = null;
  private busy = false;
  private readonly url: string;
  private readonly fetchImpl: typeof fetch;

  constructor(private readonly options: WebsiteSyncOptions) {
    this.url = `http://127.0.0.1:${options.port}/api/settings`;
    this.fetchImpl = options.fetchImpl ?? fetch;
  }

  start(): void {
    if (this.timer) return;
    void this.check();
    this.timer = setInterval(() => void this.check(), this.options.everyMs ?? WEBSITE_SYNC_EVERY_MS);
  }

  stop(): void {
    if (this.timer) clearInterval(this.timer);
    this.timer = null;
  }

  /** One read. Errors are ignored: the spending data already shows "can't reach tracker". */
  async check(): Promise<void> {
    if (this.busy) return;
    this.busy = true;
    try {
      const response = await this.fetchImpl(this.url, {
        headers: { Authorization: `Bearer ${this.options.token}`, Accept: 'application/json' },
        signal: AbortSignal.timeout(3000),
      });
      if (response.ok) {
        const body: unknown = await response.json();
        this.options.apply(fromWebsite(body), websiteVisible(body));
      }
    } catch {
      // offline or bad answer: keep the current settings
    } finally {
      this.busy = false;
    }
  }
}
