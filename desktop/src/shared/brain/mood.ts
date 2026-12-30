/**
 * SuJu's mood on the desktop, from Architecture.md §4.3.
 *
 *   happy      more than 40 % of the credits left
 *   surprised  one prompt cost more than 3× your average (or more than $0.50); lasts ~4 s
 *   worried    10–40 % left, or the burn rate says less than 1 day left
 *   broke      less than 10 % left
 *   sleepy     no activity for 20 min, or quiet hours (night)
 *
 * Everything here is pure (no timers), so it is easy to test.
 */
import { leftRatio, type SpendSummary } from '../spend';
import { MINUTE_MS } from './time';
import type { Mood } from './types';

/** All the numbers behind the rules, in one place so they are easy to tune. */
export const MOOD_RULES = {
  /** above this share left: happy */
  happyAbove: 0.4,
  /** below this share left: broke */
  brokeBelow: 0.1,
  /** worried when the money runs out sooner than this at the current pace */
  worriedRunwayHours: 24,
  /** a prompt is "surprising" when it costs this many times your average… */
  surpriseMultiple: 3,
  /** …or more than this many dollars */
  surpriseAboveUsd: 0.5,
  /** how long the surprised face stays */
  surprisedForMs: 4000,
  /** no keyboard/mouse and no clicks on SuJu for this long: sleepy */
  sleepyAfterMs: 20 * MINUTE_MS,
  /** a click/hover wakes her up for this long, even at night */
  wokenForMs: 12_000,
} as const;

/**
 * Mood from the budget alone (happy / worried / broke).
 * When the backend already decided a budget mood, use it, so the pet and the
 * dashboard always agree. Otherwise (demo data) apply §4.3 here.
 */
export function budgetMood(summary: SpendSummary | null): Mood {
  if (!summary) return 'happy';
  if (summary.mood === 'happy' || summary.mood === 'worried' || summary.mood === 'broke') {
    return summary.mood;
  }
  if (summary.leftUsd !== null && summary.leftUsd <= 0 && summary.creditsUsd !== null) {
    return 'broke';
  }
  const ratio = leftRatio(summary);
  if (ratio !== null && ratio < MOOD_RULES.brokeBelow) return 'broke';
  if (ratio !== null && ratio <= MOOD_RULES.happyAbove) return 'worried';
  const runway = summary.runwayHours;
  if (runway !== null && runway < MOOD_RULES.worriedRunwayHours) return 'worried';
  return 'happy';
}

/** True when one prompt's cost should make SuJu go "!" */
export function isSurprisingCost(costUsd: number, averageUsd: number | null): boolean {
  if (!Number.isFinite(costUsd) || costUsd <= 0) return false;
  if (costUsd > MOOD_RULES.surpriseAboveUsd) return true;
  if (averageUsd !== null && averageUsd > 0) {
    return costUsd > MOOD_RULES.surpriseMultiple * averageUsd;
  }
  return false;
}

export interface MoodInput {
  now: number;
  summary: SpendSummary | null;
  /** inside quiet hours right now */
  quiet: boolean;
  /** surprised face until this ms timestamp (0 = not surprised) */
  surprisedUntil: number;
  /** how long nobody touched the keyboard or mouse (from the operating system) */
  userIdleMs: number;
  /** ms timestamp of the last hover/click/drag on SuJu (0 = never) */
  lastInteractionAt: number;
  /** ms timestamp of the last usage event (a prompt) (0 = none yet) */
  lastUsageAt: number;
}

/**
 * Put it all together. ONE rule for the pet and the dashboard, in the backend's order
 * (backend/app/budget/mood.py): surprised → broke → sleepy → worried → happy.
 *
 * With the real backend, the pet shows the backend's mood. The backend counts your typing as
 * activity because the pet reports it (POST /api/pet/activity), so both agree even while you
 * type without sending prompts. With demo data, the same rule runs here.
 *
 * Two short pet-only reactions sit on top: the ~4 s surprised face (instant, before the
 * backend's next update) and waking up for 12 s when you touch SuJu.
 */
export function decideMood(input: MoodInput): Mood {
  const { now } = input;
  if (now < input.surprisedUntil) return 'surprised';

  const justTouched =
    input.lastInteractionAt > 0 && now - input.lastInteractionAt < MOOD_RULES.wokenForMs;
  const backend = input.summary?.mood ?? null;
  if (backend) {
    // Touched while the backend says sleepy: awake for a moment, showing the budget mood.
    if (backend === 'sleepy' && justTouched) return budgetMood({ ...input.summary!, mood: null });
    return backend;
  }

  const budget = budgetMood(input.summary);
  if (budget === 'broke') return 'broke'; // broke beats sleepy, as on the dashboard

  const lastActivity = Math.max(input.lastUsageAt, input.lastInteractionAt, now - input.userIdleMs);
  const inactive = now - lastActivity >= MOOD_RULES.sleepyAfterMs;
  if (!justTouched && (input.quiet || inactive)) return 'sleepy';
  return budget;
}
