/**
 * Everything SuJu says on the desktop (Architecture.md §4.7).
 *
 * Adapted from mobile/src/brain/catalogue.ts: the greeting, time-of-day,
 * reminder and idle lines are the same as on the phone; the battery lines are
 * replaced by the developer-mode "spend" and "budget" lines.
 *
 * Placeholders inside `text` (filled by fillLine):
 *   {cost}   → price of one prompt, e.g. "$0.84"
 *   {left}   → money left, e.g. "$6.40"
 *   {pct}    → percent of credits left, e.g. 38
 *   {today}  → spent today, e.g. "$1.20"
 *   {tokens} → tokens today, e.g. "12.3k"
 *   {runway} → how long the money lasts at this pace, e.g. "about 9 h"
 *
 * The lines never contain prompt text; only numbers (Architecture §7).
 */
import type { PetAction } from './types';

export type MessageCategory =
  | 'greeting'
  | 'timeOfDay'
  | 'reminders'
  | 'idle'
  | 'spend'
  | 'budget';

export const MESSAGE_CATEGORIES: readonly MessageCategory[] = [
  'greeting',
  'timeOfDay',
  'reminders',
  'idle',
  'spend',
  'budget',
];

/** Friendly names for the tray menu. */
export const CATEGORY_LABELS: Record<MessageCategory, string> = {
  greeting: 'Greetings',
  timeOfDay: 'Time of day',
  reminders: 'Water & stretch reminders',
  idle: 'Idle chatter',
  spend: 'Spending',
  budget: 'Budget alerts',
};

export interface CatalogueLine {
  /** stable id, e.g. "spend.expensive" */
  id: string;
  category: MessageCategory;
  text: string;
  /** default actions fired with the bubble (always includes 'talk') */
  actions: PetAction[];
}

const WAVE: PetAction[] = ['wave', 'talk'];
const HOP: PetAction[] = ['hop', 'talk'];
const TALK: PetAction[] = ['talk'];

export const CATALOGUE: Record<MessageCategory, CatalogueLine[]> = {
  greeting: [
    { id: 'greeting.morning', category: 'greeting', text: 'good morning ☀️', actions: WAVE },
    { id: 'greeting.afternoon', category: 'greeting', text: 'hi! 👋', actions: WAVE },
    { id: 'greeting.evening', category: 'greeting', text: 'good evening 🌙', actions: WAVE },
    { id: 'greeting.night', category: 'greeting', text: 'still awake? 🌙', actions: WAVE },
    { id: 'greeting.whatsup', category: 'greeting', text: 'hi? what you doin?', actions: WAVE },
    { id: 'greeting.hello', category: 'greeting', text: 'hello hello! 🐾', actions: WAVE },
    { id: 'greeting.back', category: 'greeting', text: 'welcome back!', actions: WAVE },
  ],
  timeOfDay: [
    { id: 'timeOfDay.lunch', category: 'timeOfDay', text: 'lunch time! 🍙', actions: HOP },
    { id: 'timeOfDay.late', category: 'timeOfDay', text: "it's late… sleep soon? 🌙", actions: TALK },
  ],
  reminders: [
    { id: 'reminders.water', category: 'reminders', text: 'drink some water 💧', actions: TALK },
    { id: 'reminders.stretch', category: 'reminders', text: 'stretch break? 🙆', actions: TALK },
  ],
  idle: [
    { id: 'idle.click', category: 'idle', text: 'click me!', actions: WAVE },
    { id: 'idle.yawn', category: 'idle', text: '*yawn*', actions: TALK },
    { id: 'idle.dots', category: 'idle', text: '…', actions: TALK },
    { id: 'idle.here', category: 'idle', text: "I'm here 🐾", actions: WAVE },
  ],
  spend: [
    { id: 'spend.expensive', category: 'spend', text: 'that one was {cost} 😮', actions: TALK },
    { id: 'spend.left', category: 'spend', text: '{left} left', actions: TALK },
    { id: 'spend.fast', category: 'spend', text: "you're spending fast today", actions: TALK },
  ],
  budget: [
    { id: 'budget.under40', category: 'budget', text: '{pct}% left… slow down a bit? 👀', actions: TALK },
    { id: 'budget.under10', category: 'budget', text: 'only {pct}% left…', actions: TALK },
    { id: 'budget.empty', category: 'budget', text: 'out of credits 🌧️', actions: TALK },
    { id: 'budget.topup', category: 'budget', text: 'new credits! 🎉', actions: HOP },
  ],
};

/**
 * Lines used when the user clicks SuJu. Like on the phone, there is no "click"
 * category: money lines borrow 'spend', the fun lines borrow 'greeting'.
 */
export const CLICK_LINES = {
  money: [
    { id: 'click.left', category: 'spend', text: '{left} left 🪙', actions: HOP },
    { id: 'click.today', category: 'spend', text: 'today: {today} so far', actions: HOP },
    { id: 'click.tokens', category: 'spend', text: '{tokens} tokens today ✨', actions: HOP },
    { id: 'click.runway', category: 'spend', text: '{left} left, {runway} at this pace', actions: HOP },
  ],
  /** shown when the backend can't be reached */
  offline: [
    { id: 'click.offline', category: 'spend', text: "can't reach tracker 🙈", actions: TALK },
  ],
  /** clicked while she was asleep: she wakes up for a bit */
  woken: [
    { id: 'click.woken.yawn', category: 'greeting', text: '*yawn*… hi 😪', actions: TALK },
    { id: 'click.woken.up', category: 'greeting', text: 'mm? I’m up, I’m up 👀', actions: TALK },
    { id: 'click.woken.five', category: 'greeting', text: '5 more minutes… 💤', actions: TALK },
  ],
  fun: [
    { id: 'click.hehe', category: 'greeting', text: 'hehe!', actions: HOP },
    { id: 'click.hi', category: 'greeting', text: 'hi there!', actions: WAVE },
    { id: 'click.tickles', category: 'greeting', text: 'that tickles! 😺', actions: HOP },
    { id: 'click.purr', category: 'greeting', text: 'purr… 🐾', actions: TALK },
  ],
} satisfies Record<string, CatalogueLine[]>;

/** Find a catalogue line by id (throws if the id is a typo). */
export function getLine(id: string): CatalogueLine {
  for (const lines of Object.values(CATALOGUE)) {
    const found = lines.find((line) => line.id === id);
    if (found) return found;
  }
  throw new Error(`Unknown catalogue line: ${id}`);
}

export type LineValues = Partial<Record<'cost' | 'left' | 'pct' | 'today' | 'tokens' | 'runway', string>>;

/**
 * Fill in the {placeholders}. Returns null when the line needs a value we
 * don't have (for example "{left} left" while the budget is unknown).
 */
export function fillLine(line: CatalogueLine, values: LineValues): string | null {
  let missing = false;
  const text = line.text.replace(/\{(\w+)\}/g, (_match, key: string) => {
    const value = values[key as keyof LineValues];
    if (value === undefined) {
      missing = true;
      return '';
    }
    return value;
  });
  return missing ? null : text;
}
