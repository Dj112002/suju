/**
 * Spending data as the desktop app sees it.
 *
 * These shapes follow Architecture.md §3.5 (GET /api/summary, GET /api/stream)
 * and §6 (usage_events). They are written in camelCase for TypeScript; the
 * backend speaks snake_case JSON, and src/data/wire.ts translates between them.
 *
 * PRIVACY (Architecture §7): there is deliberately NO field for prompt or
 * response text anywhere in here. Only counts, model names, times and money.
 */
import type { Mood } from './brain/types';

/** Totals for one provider (Anthropic, OpenAI, …). */
export interface ProviderSummary {
  provider: string;
  /** credits you added for this provider (the budget) */
  creditsUsd: number | null;
  /** credits minus spend */
  leftUsd: number | null;
  /** spent today (null when the backend doesn't split "today" per provider) */
  spentTodayUsd: number | null;
  /** tokens today (null when unknown per provider) */
  tokensToday: number | null;
  /** days until this provider's credits run out at the current pace (null = unknown) */
  daysLeft: number | null;
}

/** The answer of GET /api/summary: "how am I doing?" */
export interface SpendSummary {
  /** $ left over all providers; null when no credits were entered yet */
  leftUsd: number | null;
  /** the budget the % left is measured against; null when no credits were entered */
  creditsUsd: number | null;
  /**
   * Share of credits left, 0..1, as the backend sees it: the LOWEST of all providers
   * (so one empty wallet counts even if another is full). null = work it out from left/credits.
   */
  fractionLeft: number | null;
  spentTodayUsd: number;
  spent7dUsd: number;
  /** spend per hour, measured over the last hour */
  burnRatePerHourUsd: number;
  /** "at this pace your credits last ~N hours"; null when unknown or not spending */
  runwayHours: number | null;
  tokensToday: number;
  /** average cost of your recent prompts (used for "that one was expensive!") */
  avgPromptCostUsd: number | null;
  /** the backend's own mood suggestion (the app still applies its own rules) */
  mood: Mood | null;
  providers: ProviderSummary[];
  /** ms timestamp of when the backend made this summary */
  updatedAt: number;
}

/** One priced API call (one "prompt"). */
export interface UsageEvent {
  id: string;
  /** where it was seen: 'claude_code' | 'proxy' | … */
  source: string;
  provider: string;
  model: string;
  /** ms timestamp */
  ts: number;
  costUsd: number;
  inputTokens: number;
  outputTokens: number;
  thinkingTokens: number;
  cacheReadTokens: number;
  cacheWriteTokens: number;
}

/** Is the data flowing? */
export type SourceStatus = 'connecting' | 'live' | 'offline';

/** What a SpendSource pushes to the app. */
export type SpendUpdate =
  | { type: 'summary'; summary: SpendSummary }
  | { type: 'usage'; event: UsageEvent }
  | { type: 'credits'; provider: string; amountUsd: number }
  | { type: 'status'; status: SourceStatus; detail?: string };

export type SpendSourceKind = 'mock' | 'http';

/** Everything the renderer needs to show the cost panel. */
export interface SpendState {
  kind: SpendSourceKind;
  status: SourceStatus;
  summary: SpendSummary | null;
}

/**
 * Where spending data comes from. Two implementations live in src/data/:
 *   - HttpSpendSource: the real backend on http://127.0.0.1:<port> (the default)
 *   - MockSpendSource: made-up but believable data (tray → Data source → demo data)
 */
export interface SpendSource {
  readonly kind: SpendSourceKind;
  /** begin producing updates (timers, network) */
  start(): void;
  /** stop all timers and connections */
  stop(): void;
  /** listen for updates; returns a function that stops listening */
  subscribe(listener: (update: SpendUpdate) => void): () => void;
  /** the latest known state, for a window that opens later */
  state(): SpendState;
}

/** What the panel says when the backend can't be reached. */
export const CANT_REACH = "can't reach tracker";

/**
 * The summary that may be SHOWN: demo data always, real data only while the backend
 * answers. When it is offline or still connecting, the last numbers may be stale, so
 * they are hidden (never show numbers we can't vouch for).
 */
export function shownSummary(spend: SpendState | null): SpendSummary | null {
  if (!spend) return null;
  if (spend.kind === 'mock' || spend.status === 'live') return spend.summary;
  return null;
}

/** The same state with any unshowable summary removed (what the pet's brain sees). */
export function trustedState(spend: SpendState): SpendState {
  const summary = shownSummary(spend);
  return summary === spend.summary ? spend : { ...spend, summary };
}

/** Share of the budget that is left, 0..1, or null when unknown. */
export function leftRatio(summary: SpendSummary | null): number | null {
  if (!summary) return null;
  if (summary.fractionLeft !== null && Number.isFinite(summary.fractionLeft)) {
    return Math.max(0, Math.min(1, summary.fractionLeft));
  }
  if (summary.leftUsd === null || summary.creditsUsd === null) return null;
  if (summary.creditsUsd <= 0) return null;
  return Math.max(0, Math.min(1, summary.leftUsd / summary.creditsUsd));
}
