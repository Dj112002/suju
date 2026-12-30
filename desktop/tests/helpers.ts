/**
 * Shared test helpers: fixed local times, repeatable randomness, fake data.
 */
import type { SpendState, SpendSummary, UsageEvent } from '../src/shared/spend';

export const SEC = 1000;
export const MIN = 60 * SEC;

/** Fixed LOCAL time on 12 Dec 2026 (so time-of-day rules are predictable). */
export const at = (h: number, m = 0, s = 0) => new Date(2026, 11, 12, h, m, s).getTime();

/** Small seeded random generator (mulberry32) so runs are repeatable. */
export function seeded(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** A summary with $left of $credits (other numbers sensible). */
export function summary(left: number | null, credits: number | null = 10, patch: Partial<SpendSummary> = {}): SpendSummary {
  return {
    leftUsd: left,
    creditsUsd: credits,
    fractionLeft: null,
    spentTodayUsd: 1.2,
    spent7dUsd: 4,
    burnRatePerHourUsd: 0.3,
    runwayHours: 200,
    tokensToday: 12_300,
    avgPromptCostUsd: 0.05,
    mood: null,
    providers: [],
    unpricedToday: 0,
    unpricedModels: [],
    updatedAt: 0,
    ...patch,
  };
}

export function liveState(s: SpendSummary | null): SpendState {
  return { kind: 'mock', status: 'live', summary: s };
}

export function usage(costUsd: number, ts = 0, id = `e-${costUsd}-${ts}`): UsageEvent {
  return {
    id,
    source: 'claude_code',
    provider: 'anthropic',
    model: 'claude-sonnet-5.5',
    ts,
    costUsd,
    inputTokens: 1000,
    outputTokens: 500,
    thinkingTokens: 0,
    cacheReadTokens: 0,
    cacheWriteTokens: 0,
  };
}
