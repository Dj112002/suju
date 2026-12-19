/**
 * SuJu's mood on the desktop, from Architecture.md §4.3.
 *
 *   happy      more than 40 % of the credits left
 *   surprised  one prompt cost more than 3× your average (or more than $0.50); lasts ~4 s
 *   worried    10–40 % left, or the burn rate says less than 1 day left
 *   broke      less than 10 % left
 *   sleepy     no activity for 20 min, or quiet hours (night)
 *
 * The phone decides its mood from the battery instead; the desktop uses money.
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
 * When the backend already decided a budget mood, use it, so the pet, the
 * dashboard and the phone always agree. Otherwise (demo data) apply §4.3 here.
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
 * Put it all together. Order of importance:
 * surprised (short) → sleepy → the budget mood.
 */
export function decideMood(input: MoodInput): Mood {
  const { now } = input;
  if (now < input.surprisedUntil) return 'surprised';

  const justTouched =
    input.lastInteractionAt > 0 && now - input.lastInteractionAt < MOOD_RULES.wokenForMs;
  const noUsageLately = input.lastUsageAt === 0 || now - input.lastUsageAt >= MOOD_RULES.sleepyAfterMs;
  const noTouchLately =
    input.lastInteractionAt === 0 || now - input.lastInteractionAt >= MOOD_RULES.sleepyAfterMs;
  const userAway = input.userIdleMs >= MOOD_RULES.sleepyAfterMs;

  if (!justTouched && (input.quiet || (userAway && noUsageLately && noTouchLately))) {
    return 'sleepy';
  }
  return budgetMood(input.summary);
}
