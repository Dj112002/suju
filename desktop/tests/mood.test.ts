import { describe, expect, it } from 'vitest';
import { budgetMood, decideMood, isSurprisingCost, MOOD_RULES, type MoodInput } from '../src/shared/brain/mood';
import { MIN, summary } from './helpers';

describe('budgetMood (Architecture §4.3)', () => {
  it('is happy above 40 % left', () => {
    expect(budgetMood(summary(4.01, 10))).toBe('happy');
    expect(budgetMood(summary(9, 10))).toBe('happy');
  });

  it('is worried between 10 % and 40 %', () => {
    expect(budgetMood(summary(4, 10))).toBe('worried');
    expect(budgetMood(summary(1, 10))).toBe('worried');
  });

  it('is broke below 10 %, and at zero or less', () => {
    expect(budgetMood(summary(0.99, 10))).toBe('broke');
    expect(budgetMood(summary(0, 10))).toBe('broke');
    expect(budgetMood(summary(-1, 10))).toBe('broke');
  });

  it('is worried when the money runs out within a day, even with lots left', () => {
    expect(budgetMood(summary(8, 10, { runwayHours: 10 }))).toBe('worried');
  });

  it('is happy when nothing is known (no data, no credits entered)', () => {
    expect(budgetMood(null)).toBe('happy');
    expect(budgetMood(summary(null, null))).toBe('happy');
  });
});

describe('isSurprisingCost', () => {
  it('fires above 3x the average', () => {
    expect(isSurprisingCost(0.16, 0.05)).toBe(true);
    expect(isSurprisingCost(0.14, 0.05)).toBe(false);
  });
  it('fires above $0.50 whatever the average', () => {
    expect(isSurprisingCost(0.51, 0.4)).toBe(true);
    expect(isSurprisingCost(0.51, null)).toBe(true);
  });
  it('ignores zero, negative and broken costs', () => {
    expect(isSurprisingCost(0, 0.05)).toBe(false);
    expect(isSurprisingCost(Number.NaN, 0.05)).toBe(false);
  });
});

describe('decideMood', () => {
  const base: MoodInput = {
    now: 100 * MIN,
    summary: summary(8, 10),
    quiet: false,
    surprisedUntil: 0,
    userIdleMs: 0,
    lastInteractionAt: 0,
    lastUsageAt: 0,
  };

  it('uses the budget mood normally', () => {
    expect(decideMood(base)).toBe('happy');
    expect(decideMood({ ...base, summary: summary(0.5, 10) })).toBe('broke');
  });

  it('surprised wins for a few seconds', () => {
    expect(decideMood({ ...base, surprisedUntil: base.now + 1000, quiet: true })).toBe('surprised');
  });

  it('is sleepy in quiet hours', () => {
    expect(decideMood({ ...base, quiet: true })).toBe('sleepy');
  });

  it('is sleepy after 20 min with no keyboard/mouse, no prompts, no clicks', () => {
    const idle = MOOD_RULES.sleepyAfterMs;
    expect(decideMood({ ...base, userIdleMs: idle })).toBe('sleepy');
    expect(decideMood({ ...base, userIdleMs: idle - 1 })).toBe('happy');
    // a recent prompt keeps her awake
    expect(decideMood({ ...base, userIdleMs: idle, lastUsageAt: base.now - MIN })).toBe('happy');
  });

  it('a click wakes her up for a while, even at night', () => {
    expect(decideMood({ ...base, quiet: true, lastInteractionAt: base.now - 1000 })).toBe('happy');
    expect(decideMood({ ...base, quiet: true, lastInteractionAt: base.now - MOOD_RULES.wokenForMs })).toBe('sleepy');
  });
  it('broke beats sleepy, like the dashboard (backend order: surprised, broke, sleepy, worried, happy)', () => {
    const broke = summary(0.5, 10);
    expect(decideMood({ ...base, summary: broke, quiet: true })).toBe('broke');
    expect(decideMood({ ...base, summary: broke, userIdleMs: MOOD_RULES.sleepyAfterMs })).toBe('broke');
    // worried does NOT beat sleepy
    expect(decideMood({ ...base, summary: summary(3, 10), quiet: true })).toBe('sleepy');
  });

  it("with the real backend, shows the backend's mood, so the pet and dashboard match", () => {
    for (const mood of ['happy', 'worried', 'broke', 'sleepy', 'surprised'] as const) {
      // even while typing: the backend already counted the typing (the pet reports it)
      expect(decideMood({ ...base, summary: summary(8, 10, { mood }), userIdleMs: 0 })).toBe(mood);
    }
  });

  it('touching SuJu while the backend says sleepy wakes her briefly with the budget mood', () => {
    const backendSleepy = summary(3, 10, { mood: 'sleepy' });
    expect(decideMood({ ...base, summary: backendSleepy, lastInteractionAt: base.now - 1000 })).toBe('worried');
    expect(decideMood({ ...base, summary: backendSleepy, lastInteractionAt: base.now - MOOD_RULES.wokenForMs })).toBe('sleepy');
  });
});
