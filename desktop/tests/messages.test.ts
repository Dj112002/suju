import { describe, expect, it } from 'vitest';
import { CLICK_LINES } from '../src/shared/brain/catalogue';
import {
  bubbleDuration,
  COOLDOWN_MS,
  createDesktopBrain,
  type BrainSettings,
  type DesktopBrain,
  type DesktopBrainInput,
  valuesFrom,
} from '../src/shared/brain/messages';
import { trustedState, type ProviderSummary, type SpendSummary } from '../src/shared/spend';
import { at, liveState, MIN, SEC, seeded, summary, usage } from './helpers';

/** 09:00: a "plain" time (not lunch, not late night). */
const T0 = at(9, 0);

function settings(patch: Partial<BrainSettings> = {}): BrainSettings {
  return {
    messageCategories: { greeting: true, timeOfDay: true, reminders: false, idle: true, spend: true, budget: true },
    quietHours: { enabled: false, start: '22:00', end: '07:00' },
    reminderEveryMin: 45,
    ...patch,
  };
}

function input(now: number, s: SpendSummary | null = summary(8, 10), patch: Partial<DesktopBrainInput> = {}): DesktopBrainInput {
  return {
    now,
    settings: settings(),
    spend: liveState(s),
    newEvents: [],
    creditsAdded: false,
    userIdleMs: 0,
    // a click a minute ago, so idle chatter doesn't get mixed into these tests
    lastInteractionAt: now - MIN,
    sessionStartedAt: T0,
    ...patch,
  };
}

/** A brain that has already said its greeting at T0. */
function greeted(seed = 1, start: SpendSummary = summary(8, 10)): DesktopBrain {
  const brain = createDesktopBrain({ random: seeded(seed) });
  const first = brain.update(input(T0, start));
  expect(first.message?.category).toBe('greeting');
  return brain;
}

describe('greeting and cooldown', () => {
  it('greets on the first update, then stays quiet', () => {
    const brain = greeted();
    expect(brain.update(input(T0 + SEC)).message).toBeNull();
    expect(brain.update(input(T0 + 2 * MIN)).message).toBeNull();
  });

  it('ordinary lines wait for the 3-minute cooldown', () => {
    const brain = greeted();
    // Another 10 % of the budget is gone: "$6.90 left" (an ordinary line).
    expect(brain.update(input(T0 + MIN, summary(6.9, 10))).message).toBeNull();
    const later = brain.update(input(T0 + COOLDOWN_MS, summary(6.9, 10))).message;
    expect(later?.text).toBe('$6.90 left');
    expect(later?.actions).toContain('talk');
  });
});

describe('spending reactions', () => {
  it('an expensive prompt makes her surprised and say its price (skips the cooldown)', () => {
    const brain = greeted();
    const out = brain.update(input(T0 + 30 * SEC, summary(8, 10), { newEvents: [usage(0.84, T0 + 30 * SEC)] }));
    expect(out.mood).toBe('surprised');
    expect(out.message?.text).toBe('that one was $0.84 😮');
    // ~4 s later the face goes back to normal
    expect(brain.update(input(T0 + 35 * SEC)).mood).toBe('happy');
  });

  it('cheap prompts are not news', () => {
    const brain = greeted();
    const out = brain.update(input(T0 + 30 * SEC, summary(8, 10), { newEvents: [usage(0.04, T0)] }));
    expect(out.mood).toBe('happy');
    expect(out.message).toBeNull();
  });

  it('keeps 20 s between bubbles even for reactions, and forgets stale ones', () => {
    const brain = greeted();
    // 5 s after the greeting: too soon to speak
    const soon = brain.update(input(T0 + 5 * SEC, summary(8, 10), { newEvents: [usage(0.9, T0)] }));
    expect(soon.message).toBeNull();
    // 16 s after the prompt it is stale and dropped
    expect(brain.update(input(T0 + 21 * SEC)).message).toBeNull();
  });

  it('says "spending fast" when the money runs out within a day, at most every 2 h', () => {
    const brain = greeted();
    const fast = summary(8, 10, { runwayHours: 10 });
    expect(brain.update(input(T0 + COOLDOWN_MS, fast)).message?.text).toBe('spending fast: your money runs out in about 10 h');
    expect(brain.update(input(T0 + 2 * COOLDOWN_MS, fast)).message).toBeNull();
    expect(brain.update(input(T0 + 124 * MIN, fast)).message?.text).toBe('spending fast: your money runs out in about 10 h');
  });

  it('respects a switched-off category', () => {
    const brain = createDesktopBrain({ random: seeded(2) });
    const off = settings({ messageCategories: { ...settings().messageCategories, spend: false } });
    brain.update({ ...input(T0), settings: off });
    const out = brain.update({ ...input(T0 + MIN, summary(8, 10), { newEvents: [usage(0.9, T0)] }), settings: off });
    expect(out.mood).toBe('surprised'); // the face still reacts
    expect(out.message).toBeNull(); // but she doesn't talk about it
  });
});

/** One provider entry for a summary. */
function provider(id: string, left: number, credits: number, daysLeft: number | null): ProviderSummary {
  return { provider: id, creditsUsd: credits, leftUsd: left, spentTodayUsd: null, tokensToday: null, daysLeft };
}

/** Two providers like the backend sends them: % left = the lowest one, runway = the soonest one. */
function twoProviders(anthropic: ProviderSummary, openai: ProviderSummary): SpendSummary {
  const all = [anthropic, openai];
  return summary(anthropic.leftUsd! + openai.leftUsd!, anthropic.creditsUsd! + openai.creditsUsd!, {
    fractionLeft: Math.min(...all.map((p) => p.leftUsd! / p.creditsUsd!)),
    runwayHours: Math.min(...all.map((p) => p.daysLeft ?? Infinity)) * 24,
    providers: all,
  });
}

describe('per-provider budget', () => {
  const healthy = twoProviders(provider('anthropic', 9, 10, 30), provider('openai', 9, 10, 30));

  it('names the provider that is low, not just a %', () => {
    const s = twoProviders(provider('anthropic', 9, 10, 9), provider('openai', 0.5, 10, 2));
    expect(valuesFrom(s)).toMatchObject({ pct: '5', provider: 'OpenAI' });
    const brain = greeted(1, healthy);
    expect(brain.update(input(T0 + 4 * MIN, s)).message?.text).toBe('only 5% left on OpenAI…');
  });

  it('says a provider is out of credits even when another one still has money', () => {
    const s = twoProviders(provider('anthropic', 9, 10, 9), provider('openai', 0, 10, 0));
    const brain = greeted(1, healthy);
    expect(brain.update(input(T0 + 4 * MIN, s)).message?.text).toBe('OpenAI is out of credits 🌧️');
  });

  it('runway and "spending fast" are about the provider that runs out first', () => {
    // Anthropic has the lower %, but OpenAI runs out sooner at its own pace.
    const s = twoProviders(provider('anthropic', 5, 10, 3), provider('openai', 8, 10, 0.25));
    expect(valuesFrom(s)).toMatchObject({ provider: 'Anthropic', soonest: 'OpenAI', runway: 'about 6 h' });
    const brain = greeted(1, healthy);
    const said = [brain.update(input(T0 + 4 * MIN, s)).message?.text, brain.update(input(T0 + 9 * MIN, s)).message?.text];
    expect(said).toContain('spending fast: OpenAI runs out in about 6 h');
  });
});

describe('budget lines', () => {
  it('announces each threshold once as the budget drops', () => {
    const brain = greeted();
    const said: string[] = [];
    const steps: [number, number][] = [
      [T0 + 4 * MIN, 3.5], // under 40 %
      [T0 + 5 * MIN, 3.4],
      [T0 + 8 * MIN, 0.5], // under 10 %
      [T0 + 9 * MIN, 0.4],
      [T0 + 10 * MIN, 0], // empty
      [T0 + 20 * MIN, 0],
    ];
    for (const [now, left] of steps) {
      const out = brain.update(input(now, summary(left, 10)));
      if (out.message) said.push(out.message.text);
    }
    expect(said).toEqual([
      'your account has 35% left… slow down a bit? 👀',
      'only 5% left on your account…',
      'your account is out of credits 🌧️',
    ]);
  });

  it('cheers when credits are added', () => {
    const brain = greeted();
    const out = brain.update(input(T0 + 30 * SEC, summary(18, 20), { creditsAdded: true }));
    expect(out.message?.text).toBe('new credits! 🎉');
    expect(out.message?.actions[0]).toBe('hop');
  });

  it('also notices a top-up when the budget simply grows', () => {
    const brain = greeted();
    const out = brain.update(input(T0 + 30 * SEC, summary(18, 20)));
    expect(out.message?.text).toBe('new credits! 🎉');
  });
});

describe('quiet hours and being away', () => {
  it('is sleepy and silent in quiet hours, with no backlog afterwards', () => {
    const brain = createDesktopBrain({ random: seeded(3) });
    const quiet = settings({ quietHours: { enabled: true, start: '08:00', end: '10:00' } });
    const out = brain.update({ ...input(T0), settings: quiet });
    expect(out.mood).toBe('sleepy');
    expect(out.message).toBeNull();
    // Quiet hours over: the morning greeting was dropped, not saved up.
    expect(brain.update(input(at(10, 5))).message).toBeNull();
  });

  it('says "welcome back!" after you were away for a while', () => {
    const brain = greeted();
    brain.update(input(T0 + 15 * MIN, summary(8, 10), { userIdleMs: 12 * MIN }));
    const back = brain.update(input(T0 + 16 * MIN, summary(8, 10), { userIdleMs: 1 * SEC }));
    expect(back.message?.text).toBe('welcome back!');
  });

  it('gives opt-in reminders only while you are at the computer', () => {
    const brain = createDesktopBrain({ random: seeded(4) });
    const on = settings({ messageCategories: { ...settings().messageCategories, reminders: true, idle: false } });
    brain.update({ ...input(T0), settings: on });
    const away = brain.update({ ...input(T0 + 46 * MIN, summary(8, 10), { userIdleMs: 5 * MIN }), settings: on });
    expect(away.message).toBeNull();
    const present = brain.update({ ...input(T0 + 47 * MIN), settings: on });
    expect(present.message?.text).toBe('drink some water 💧');
  });
});

describe('idle chatter', () => {
  it('speaks up after 15 min without clicks, only while you are at the computer', () => {
    const brain = greeted(8);
    const noClicks = { lastInteractionAt: 0 };
    expect(brain.update(input(T0 + 14 * MIN, summary(8, 10), noClicks)).message).toBeNull();
    expect(brain.update(input(T0 + 16 * MIN, summary(8, 10), { ...noClicks, userIdleMs: 5 * MIN })).message).toBeNull();
    expect(brain.update(input(T0 + 17 * MIN, summary(8, 10), noClicks)).message?.category).toBe('idle');
  });
});

describe('onClick', () => {
  const allowed = new Set([...CLICK_LINES.money, ...CLICK_LINES.fun].map((l) => l.id));

  it('answers with money or a fun line, never the same text twice in a row', () => {
    const brain = greeted(5);
    let previous = '';
    for (let i = 0; i < 20; i += 1) {
      const msg = brain.onClick(input(T0 + i * SEC));
      expect(allowed.has(msg.id)).toBe(true);
      expect(msg.text).not.toBe(previous);
      expect(msg.text).not.toContain('{'); // every placeholder filled
      previous = msg.text;
    }
  });

  it('wakes up drowsily when clicked while sleepy', () => {
    const brain = createDesktopBrain({ random: seeded(6) });
    const quiet = settings({ quietHours: { enabled: true, start: '08:00', end: '10:00' } });
    expect(brain.update({ ...input(T0), settings: quiet }).mood).toBe('sleepy');
    const msg = brain.onClick({ ...input(T0 + SEC), settings: quiet });
    expect(CLICK_LINES.woken.map((l) => l.id)).toContain(msg.id);
  });

  it('every click is one hop plus one message', () => {
    const brain = greeted(8);
    for (let i = 0; i < 10; i += 1) {
      const msg = brain.onClick(input(T0 + i * SEC));
      expect(msg.actions).toEqual(['hop', 'talk']);
      expect(msg.text.length).toBeGreaterThan(0);
    }
  });

  it("says \"can't reach tracker\" when the backend is offline, never old numbers", () => {
    const brain = greeted(9);
    // The last summary is still in memory, but the backend stopped answering.
    const stale = trustedState({ kind: 'http', status: 'offline', summary: summary(8, 10) });
    expect(stale.summary).toBeNull();
    for (let i = 0; i < 5; i += 1) {
      const msg = brain.onClick(input(T0 + i * SEC, null, { spend: stale }));
      expect(msg.text).toContain("can't reach tracker");
      expect(msg.text).not.toContain('$');
      expect(msg.actions).toEqual(['hop', 'talk']);
    }
  });

  it('only uses fun lines when there is no data', () => {
    const brain = greeted(7);
    for (let i = 0; i < 10; i += 1) {
      const msg = brain.onClick(input(T0 + i * SEC, null));
      expect(CLICK_LINES.fun.map((l) => l.id)).toContain(msg.id);
    }
  });
});

describe('bubbleDuration', () => {
  it('stays between 3 and 6 seconds', () => {
    expect(bubbleDuration('hi')).toBe(3000);
    expect(bubbleDuration('x'.repeat(200))).toBe(6000);
  });
});
