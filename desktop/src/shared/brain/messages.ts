/**
 * The desktop message brain: decides SuJu's mood and what (if anything) she says.
 *
 * Pure (a closure keeps the memory), "candidates" sorted by importance, with
 * cooldowns. The triggers are time, idleness, and spending and budget events
 * (Architecture §4.3, §4.7).
 *
 * Usage:
 *   const brain = createDesktopBrain();
 *   const { mood, message } = brain.update(input); // about once per second
 *   const reaction = brain.onClick(input);         // when SuJu is clicked
 */
import { firstToRunOut, leftRatio, lowestProvider, providerName, type SpendState, type SpendSummary, type UsageEvent } from '../spend';
import { formatPercentNumber, formatRunway, formatTokens, formatUsd } from '../format';
import {
  CATALOGUE,
  CLICK_LINES,
  fillLine,
  getLine,
  type CatalogueLine,
  type LineValues,
  type MessageCategory,
} from './catalogue';
import { decideMood, isSurprisingCost, MOOD_RULES } from './mood';
import { MINUTE_MS, dayKey, hourOf, isInQuietHours, partOfDay } from './time';
import type { Mood, PetAction } from './types';

// ───────────── Tunable numbers (milliseconds unless noted) ─────────────
/** Polite rule (§4.5): ordinary lines at most every 3 minutes. */
export const COOLDOWN_MS = 3 * MINUTE_MS;
/** Even important reactions keep at least this gap between two bubbles. */
const REACTION_GAP_MS = 20_000;
/** "that one was $0.84" is dropped if it couldn't be said within this time. */
const EXPENSIVE_STALE_MS = 15_000;
/** at most one "you're spending fast" every 2 hours */
const FAST_GAP_MS = 2 * 60 * MINUTE_MS;
/** idle chatter: nobody clicked SuJu for 15 min, and she said nothing for 10 min… */
const IDLE_AFTER_MS = 15 * MINUTE_MS;
const IDLE_MESSAGE_GAP_MS = 10 * MINUTE_MS;
/** …and only while you are at the computer (input in the last 2 min) */
const PRESENT_IF_IDLE_UNDER_MS = 2 * MINUTE_MS;
/** away this long, then back: "welcome back!" */
const AWAY_MS = 10 * MINUTE_MS;
/** Every click: one hop, then one message (the talking nod plays with the bubble). */
export const CLICK_ACTIONS: readonly PetAction[] = ['hop', 'talk'];

/** How often a click answers with money instead of a fun line. */
const CLICK_MONEY_CHANCE = 0.65;

// ───────────────────────────── Types ─────────────────────────────

export interface BrainSettings {
  /** which kinds of lines SuJu may say */
  messageCategories: Record<MessageCategory, boolean>;
  /** "HH:MM" 24h local time; SuJu is sleepy and silent inside them */
  quietHours: { enabled: boolean; start: string; end: string };
  /** minutes between gentle reminders (only when 'reminders' is on) */
  reminderEveryMin: number;
}

export interface PetMessage {
  /** stable id of the catalogue line, e.g. "spend.expensive" */
  id: string;
  category: MessageCategory | 'drop';
  /** final text with values filled in */
  text: string;
  /** actions to fire on SuJu when the bubble appears ('talk' is always included) */
  actions: PetAction[];
  /** how long the bubble stays on screen */
  durationMs: number;
}

export interface DesktopBrainInput {
  now: number;
  settings: BrainSettings;
  /** latest spending state (null before the first update) */
  spend: SpendState | null;
  /** usage events (prompts) that arrived since the previous update */
  newEvents: readonly UsageEvent[];
  /** true when a "credits added" update arrived since the previous update */
  creditsAdded: boolean;
  /** how long nobody touched the keyboard or mouse (operating system idle time) */
  userIdleMs: number;
  /** ms timestamp of the last hover/click/drag on SuJu (0 = never) */
  lastInteractionAt: number;
  /** ms timestamp when SuJu appeared */
  sessionStartedAt: number;
}

export interface BrainOutput {
  mood: Mood;
  /** a new line to show now, or null if SuJu should stay quiet this tick */
  message: PetMessage | null;
}

export interface DesktopBrain {
  /** call about once per second */
  update(input: DesktopBrainInput): BrainOutput;
  /** SuJu was clicked: an immediate reaction line */
  onClick(input: DesktopBrainInput): PetMessage;
}

export interface DesktopBrainOptions {
  /** injectable randomness, returns [0,1); tests pass a seeded function */
  random?: () => number;
}

/** A line we could say this tick, plus what to remember if we say it. */
interface Candidate {
  line: CatalogueLine;
  text: string;
  /** important reactions skip the 3-minute cooldown (but not the 20 s gap) */
  isReaction: boolean;
  commit: () => void;
}

/** How bad the budget is; used to notice when it crosses a threshold. */
type Band = 'unknown' | 'ok' | 'under40' | 'under10' | 'empty';
const BAND_ORDER: Record<Band, number> = { unknown: -1, ok: 0, under40: 1, under10: 2, empty: 3 };

// ───────────────────────────── Helpers ─────────────────────────────

/** Bubble time grows with text length: 3 to 6 seconds. */
export function bubbleDuration(text: string): number {
  return Math.min(6000, Math.max(3000, 2500 + 60 * text.length));
}

export function toMessage(line: CatalogueLine, text: string, actions?: readonly PetAction[]): PetMessage {
  const finalActions = [...(actions ?? line.actions)];
  if (!finalActions.includes('talk')) finalActions.push('talk');
  return {
    id: line.id,
    category: line.category,
    text,
    actions: finalActions,
    durationMs: bubbleDuration(text),
  };
}

/** A bubble for the line SuJu says after being dropped (see carry.ts). */
export function dropMessage(text: string): PetMessage {
  return { id: 'drop', category: 'drop', text, actions: ['talk'], durationMs: bubbleDuration(text) };
}

/** The {placeholder} values we can fill from a summary. */
export function valuesFrom(summary: SpendSummary | null): LineValues {
  if (!summary) return {};
  const values: LineValues = {
    today: formatUsd(summary.spentTodayUsd),
    tokens: formatTokens(summary.tokensToday),
  };
  if (summary.leftUsd !== null) values.left = formatUsd(summary.leftUsd);
  const ratio = leftRatio(summary);
  if (ratio !== null) values.pct = formatPercentNumber(ratio);
  // Name the provider the line is about: credits are per provider, so "8% left" alone is vague.
  const lowest = lowestProvider(summary);
  values.provider = lowest ? providerName(lowest.provider) : 'your account';
  if (summary.runwayHours !== null) values.runway = formatRunway(summary.runwayHours);
  const soonest = firstToRunOut(summary);
  values.soonest = soonest ? providerName(soonest.provider) : 'your money';
  return values;
}

function bandOf(summary: SpendSummary | null): Band {
  if (!summary || summary.creditsUsd === null || summary.leftUsd === null) return 'unknown';
  // Empty when ANY provider is out (its calls fail even if another provider still has money).
  const lowest = lowestProvider(summary);
  if ((lowest?.leftUsd ?? summary.leftUsd) <= 0) return 'empty';
  const ratio = leftRatio(summary);
  if (ratio === null) return 'unknown';
  if (ratio < MOOD_RULES.brokeBelow) return 'under10';
  if (ratio <= MOOD_RULES.happyAbove) return 'under40';
  return 'ok';
}

// ───────────────────────────── The brain ─────────────────────────────

export function createDesktopBrain(options: DesktopBrainOptions = {}): DesktopBrain {
  const random = options.random ?? Math.random;

  /** pick a random item from a non-empty list */
  function pick<T>(items: readonly T[]): T {
    const index = Math.min(items.length - 1, Math.floor(random() * items.length));
    return items[index];
  }

  // ───────────── Memory kept between calls ─────────────
  let greeted = false;
  let lastMessageAt: number | null = null;
  let surprisedUntil = 0;
  let lastUsageAt = 0;
  /** running average cost, used when the backend doesn't send one */
  let ownAverage: { sum: number; count: number } = { sum: 0, count: 0 };
  let pendingExpensive: { costUsd: number; at: number } | null = null;
  let band: Band = 'unknown';
  let pendingBand: Band | null = null;
  let lastTenthStep: number | null = null; // floor(ratio * 10) last announced
  let pendingTopUp = false;
  let lastCreditsUsd: number | null = null;
  let lastFastAt: number | null = null;
  let wasAway = false;
  let pendingWelcome = false;
  let lunchDay: string | null = null;
  let lateNight: string | null = null;
  let lastReminderAt: number | null = null;
  let reminderIndex = 0;
  let lastIdleId: string | null = null;
  let lastClickText: string | null = null;
  let lastMood: Mood = 'happy';

  function averageCost(summary: SpendSummary | null): number | null {
    if (summary?.avgPromptCostUsd != null && summary.avgPromptCostUsd > 0) {
      return summary.avgPromptCostUsd;
    }
    return ownAverage.count > 0 ? ownAverage.sum / ownAverage.count : null;
  }

  /** Look at what changed since the last tick and remember things worth saying. */
  function observe(input: DesktopBrainInput): void {
    const summary = input.spend?.summary ?? null;

    // New prompts: surprised face for an expensive one.
    for (const event of input.newEvents) {
      lastUsageAt = Math.max(lastUsageAt, event.ts || input.now);
      if (isSurprisingCost(event.costUsd, averageCost(summary))) {
        surprisedUntil = input.now + MOOD_RULES.surprisedForMs;
        pendingExpensive = { costUsd: event.costUsd, at: input.now };
      }
      if (Number.isFinite(event.costUsd) && event.costUsd > 0) {
        ownAverage = { sum: ownAverage.sum + event.costUsd, count: ownAverage.count + 1 };
      }
    }

    // Credits added: either told directly, or the budget grew.
    const credits = summary?.creditsUsd ?? null;
    if (input.creditsAdded || (credits !== null && lastCreditsUsd !== null && credits > lastCreditsUsd + 0.005)) {
      pendingTopUp = true;
    }
    if (credits !== null) lastCreditsUsd = credits;

    // Budget thresholds: speak when it gets worse, reset when it gets better.
    const newBand = bandOf(summary);
    if (newBand !== 'unknown') {
      if (BAND_ORDER[newBand] > BAND_ORDER[band] && newBand !== 'ok') {
        pendingBand = newBand;
      } else if (BAND_ORDER[newBand] < BAND_ORDER[band]) {
        pendingBand = null;
        lastTenthStep = null;
      }
      band = newBand;
    }

    // Away and back: "welcome back!"
    if (input.userIdleMs >= AWAY_MS) wasAway = true;
    else if (wasAway && input.userIdleMs < 5_000) {
      wasAway = false;
      pendingWelcome = true;
    }
  }

  function candidate(
    line: CatalogueLine,
    values: LineValues,
    commit: () => void,
    isReaction = false,
  ): Candidate | null {
    const text = fillLine(line, values);
    if (text === null) return null;
    return { line, text, isReaction, commit };
  }

  /** Everything SuJu could say now, most important first. */
  function collectCandidates(input: DesktopBrainInput): Candidate[] {
    const { now, settings } = input;
    const summary = input.spend?.summary ?? null;
    const values = valuesFrom(summary);
    const list: (Candidate | null)[] = [];

    // ── Budget reactions ──
    if (pendingTopUp) {
      list.push(candidate(getLine('budget.topup'), values, () => (pendingTopUp = false), true));
    }
    if (pendingBand === 'empty') {
      list.push(candidate(getLine('budget.empty'), values, () => (pendingBand = null), true));
    } else if (pendingBand === 'under10') {
      list.push(candidate(getLine('budget.under10'), values, () => (pendingBand = null), true));
    }

    // ── An expensive prompt ──
    if (pendingExpensive && now - pendingExpensive.at > EXPENSIVE_STALE_MS) pendingExpensive = null;
    if (pendingExpensive) {
      const cost = formatUsd(pendingExpensive.costUsd);
      list.push(
        candidate(getLine('spend.expensive'), { ...values, cost }, () => (pendingExpensive = null), true),
      );
    }

    // ── Calmer budget news ──
    if (pendingBand === 'under40') {
      list.push(candidate(getLine('budget.under40'), values, () => (pendingBand = null)));
    }

    // ── Greeting (first update only) ──
    if (!greeted) {
      greeted = true;
      const timeLine = getLine(`greeting.${partOfDay(now)}`);
      const variety = [getLine('greeting.whatsup'), getLine('greeting.hello')];
      const line = random() < 0.6 ? timeLine : pick(variety);
      list.push(candidate(line, values, () => {}));
    }
    if (pendingWelcome) {
      list.push(candidate(getLine('greeting.back'), values, () => (pendingWelcome = false)));
    }

    // ── "$6.40 left" each time another 10 % of the budget is gone ──
    const ratio = leftRatio(summary);
    if (ratio !== null && (band === 'ok' || band === 'under40')) {
      const step = Math.floor(ratio * 10);
      if (lastTenthStep === null) lastTenthStep = step;
      else if (step < lastTenthStep && pendingBand === null) {
        list.push(candidate(getLine('spend.left'), values, () => (lastTenthStep = step)));
      } else if (step > lastTenthStep) lastTenthStep = step;
    }

    // ── Spending fast (money runs out within a day at this pace) ──
    const runway = summary?.runwayHours ?? null;
    if (runway !== null && runway < MOOD_RULES.worriedRunwayHours && band !== 'empty') {
      if (lastFastAt === null || now - lastFastAt >= FAST_GAP_MS) {
        list.push(candidate(getLine('spend.fast'), values, () => (lastFastAt = now)));
      }
    }

    // ── Time of day ──
    const hour = hourOf(now);
    if (hour === 12 && lunchDay !== dayKey(now)) {
      const key = dayKey(now);
      list.push(candidate(getLine('timeOfDay.lunch'), values, () => (lunchDay = key)));
    }
    if (hour >= 23 || hour < 5) {
      // a "night" belongs to the evening it started on
      const key = hour >= 23 ? dayKey(now) : dayKey(now - 24 * 60 * MINUTE_MS);
      if (lateNight !== key) {
        list.push(candidate(getLine('timeOfDay.late'), values, () => (lateNight = key)));
      }
    }

    // ── Gentle reminders (only while you are at the computer) ──
    if (lastReminderAt === null) lastReminderAt = input.sessionStartedAt;
    const present = input.userIdleMs < PRESENT_IF_IDLE_UNDER_MS;
    if (present && now - lastReminderAt >= settings.reminderEveryMin * MINUTE_MS) {
      const line = CATALOGUE.reminders[reminderIndex % CATALOGUE.reminders.length];
      list.push(
        candidate(line, values, () => {
          lastReminderAt = now;
          reminderIndex += 1;
        }),
      );
    }

    // ── Idle chatter ──
    const lastTouch = Math.max(input.lastInteractionAt, input.sessionStartedAt);
    const lastSaid = lastMessageAt ?? input.sessionStartedAt;
    if (present && now - lastTouch >= IDLE_AFTER_MS && now - lastSaid >= IDLE_MESSAGE_GAP_MS) {
      const options = CATALOGUE.idle.filter((l) => l.id !== lastIdleId);
      const line = pick(options);
      list.push(candidate(line, values, () => (lastIdleId = line.id)));
    }

    return list.filter((c): c is Candidate => c !== null);
  }

  function moodNow(input: DesktopBrainInput, quiet: boolean): Mood {
    return decideMood({
      now: input.now,
      summary: input.spend?.summary ?? null,
      quiet,
      surprisedUntil,
      userIdleMs: input.userIdleMs,
      lastInteractionAt: input.lastInteractionAt,
      lastUsageAt,
    });
  }

  return {
    update(input: DesktopBrainInput): BrainOutput {
      const { now, settings } = input;
      const quiet = isInQuietHours(now, settings.quietHours);

      observe(input);
      const candidates = collectCandidates(input);
      const mood = moodNow(input, quiet);
      lastMood = mood;

      // Quiet hours: say nothing, and don't save these lines for later.
      if (quiet) {
        candidates.forEach((c) => c.commit());
        return { mood, message: null };
      }

      const enabled = (category: MessageCategory) => settings.messageCategories[category];
      const sinceLast = lastMessageAt === null ? Infinity : now - lastMessageAt;
      const cooledDown = sinceLast >= COOLDOWN_MS;
      const reactionAllowed = sinceLast >= REACTION_GAP_MS;

      for (const c of candidates) {
        if (!enabled(c.line.category)) {
          c.commit(); // switched off: drop it so it doesn't pop up later
          continue;
        }
        if (c.isReaction ? !reactionAllowed : !cooledDown) continue; // try again later
        c.commit();
        lastMessageAt = now;
        return { mood, message: toMessage(c.line, c.text) };
      }
      return { mood, message: null };
    },

    onClick(input: DesktopBrainInput): PetMessage {
      const summary = input.spend?.summary ?? null;
      lastMessageAt = input.now; // a click bubble also counts for the cooldown

      // Clicked while asleep: a drowsy line (only the first click).
      if (lastMood === 'sleepy') {
        lastMood = 'happy';
        const options = CLICK_LINES.woken.filter((l) => l.text !== lastClickText);
        const line = pick(options);
        lastClickText = line.text;
        return toMessage(line, line.text, CLICK_ACTIONS);
      }

      // Backend can't be reached: say so (never made-up or stale numbers).
      if (input.spend?.kind === 'http' && input.spend.status === 'offline') {
        const line = CLICK_LINES.offline[0];
        lastClickText = line.text;
        return toMessage(line, line.text, CLICK_ACTIONS);
      }

      // Mostly talk about money (that's her job), sometimes just be cute.
      const values = valuesFrom(summary);
      const money = (CLICK_LINES.money as readonly CatalogueLine[])
        .map((line) => ({ line, text: fillLine(line, values) }))
        .filter((o): o is { line: CatalogueLine; text: string } => !!o.text && o.text !== lastClickText);

      let line: CatalogueLine;
      let text: string;
      if (money.length > 0 && random() < CLICK_MONEY_CHANCE) {
        const chosen = pick(money);
        line = chosen.line;
        text = chosen.text;
      } else {
        const fun = CLICK_LINES.fun.filter((l) => l.text !== lastClickText);
        line = pick(fun);
        text = line.text;
      }
      lastClickText = text;
      return toMessage(line, text, CLICK_ACTIONS);
    },
  };
}
