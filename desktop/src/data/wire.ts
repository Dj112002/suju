/**
 * Translate the backend's JSON (snake_case, Python/FastAPI) into the app's
 * types (camelCase, src/shared/spend.ts).
 *
 * Matches backend/app/api/schemas.py as of 2026-12-12:
 *   GET /api/summary → SummaryOut {generated_at, mood: {mood, reason}, usd_left_total,
 *                      providers: [ProviderBudgetOut], burn: BurnRateOut, today: DaySummaryOut,
 *                      spent_7d_usd, daily}
 *   GET /api/stream  → `usage` events: {event: UsageEventOut, cost_usd, mood, usd_left_total}
 * Older "flat" names (left_usd, spent_today_usd, …) are still accepted as a fallback.
 * If the backend changes its JSON, adjust it HERE only.
 *
 * Every parser copies only the fields it knows. Anything else in the JSON,
 * including any prompt or response text, is dropped on the floor (§7).
 */
import { MOODS, type Mood } from '../shared/brain/types';
import type { ProviderSummary, SpendSummary, UsageEvent } from '../shared/spend';

// ───────────── Small converters ─────────────

type Json = Record<string, unknown>;

function isRecord(value: unknown): value is Json {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

/** the object at `key`, or an empty one */
function obj(value: unknown): Json {
  return isRecord(value) ? value : {};
}

/** a finite number, or null (missing / null / garbage) */
function numOrNull(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

/** the first of several candidates that is a finite number, or null */
function firstNum(...values: unknown[]): number | null {
  for (const v of values) {
    const n = numOrNull(v);
    if (n !== null) return n;
  }
  return null;
}

function text(value: unknown, fallback: string): string {
  return typeof value === 'string' && value.length > 0 ? value.slice(0, 200) : fallback;
}

/** ISO text or a number (seconds or ms) → ms timestamp */
export function parseTime(value: unknown, fallback: number): number {
  if (typeof value === 'number' && Number.isFinite(value)) {
    return value < 1e12 ? value * 1000 : value; // seconds → ms
  }
  if (typeof value === 'string') {
    const ms = Date.parse(value);
    if (Number.isFinite(ms)) return ms;
  }
  return fallback;
}

/** "worried" or {mood: "worried", reason: "..."} → 'worried' (unknown words → null) */
export function parseMood(value: unknown): Mood | null {
  const word = isRecord(value) ? value.mood : value;
  return typeof word === 'string' && (MOODS as readonly string[]).includes(word) ? (word as Mood) : null;
}

// ───────────── Parsers ─────────────

/** One entry of `providers` (ProviderBudgetOut). */
export function parseProvider(raw: unknown): ProviderSummary | null {
  if (!isRecord(raw)) return null;
  return {
    provider: text(raw.provider, 'unknown'),
    creditsUsd: numOrNull(raw.credits_usd),
    leftUsd: firstNum(raw.usd_left, raw.left_usd),
    spentTodayUsd: numOrNull(raw.spent_today_usd), // not split per provider by the backend (yet)
    tokensToday: numOrNull(raw.tokens_today),
    daysLeft: numOrNull(raw.days_left),
  };
}

/** GET /api/summary JSON → SpendSummary (null if it isn't an object at all) */
export function parseSummary(raw: unknown, now: number): SpendSummary | null {
  if (!isRecord(raw)) return null;
  const rawProviders = Array.isArray(raw.providers) ? raw.providers : [];
  const providers = rawProviders.map(parseProvider).filter((p): p is ProviderSummary => p !== null);
  const burn = obj(raw.burn);
  const today = obj(raw.today);

  // $ left: the backend's total, or the sum over providers.
  const withCredits = providers.filter((p) => p.leftUsd !== null);
  const leftUsd =
    firstNum(raw.usd_left_total, raw.left_usd) ??
    (withCredits.length > 0 ? withCredits.reduce((s, p) => s + (p.leftUsd ?? 0), 0) : null);

  // The budget the % is measured against: credits of the providers that have any.
  const creditsUsd =
    numOrNull(raw.credits_usd) ??
    (withCredits.length > 0 ? withCredits.reduce((s, p) => s + (p.creditsUsd ?? 0), 0) : null);

  // % left like the backend's mood rule: the lowest provider.
  const fractions = rawProviders
    .map((p) => numOrNull(obj(p).fraction_left))
    .filter((f): f is number => f !== null);
  const fractionLeft = fractions.length > 0 ? Math.min(...fractions) : null;

  // Runway: the provider that runs out FIRST (like the backend's mood rule). Money left with
  // one provider can't pay for another, so "total $ ÷ total pace" would be too hopeful.
  // Only when no provider has its own estimate: total $ left ÷ pace per day.
  const perDay = numOrNull(burn.per_day_usd);
  const daysLeft = providers.map((p) => p.daysLeft).filter((d): d is number => d !== null);
  let runwayHours = numOrNull(raw.runway_hours);
  if (runwayHours === null && daysLeft.length > 0) runwayHours = Math.min(...daysLeft) * 24;
  if (runwayHours === null && leftUsd !== null && perDay !== null && perDay > 0) {
    runwayHours = (Math.max(0, leftUsd) / perDay) * 24;
  }

  // Average prompt cost: from the backend's "prompts left" estimates, else today's average.
  const averages = rawProviders
    .map((p) => numOrNull(obj(obj(p).prompts_left).average_cost_usd))
    .filter((a): a is number => a !== null && a > 0);
  const todayCost = firstNum(today.total_cost_usd, raw.spent_today_usd) ?? 0;
  const todayMessages = numOrNull(today.messages);
  const avgPromptCostUsd =
    numOrNull(raw.avg_prompt_cost_usd) ??
    (averages.length > 0
      ? averages.reduce((s, a) => s + a, 0) / averages.length
      : todayMessages && todayMessages > 0
        ? todayCost / todayMessages
        : null);

  return {
    leftUsd,
    creditsUsd,
    fractionLeft,
    spentTodayUsd: todayCost,
    spent7dUsd: firstNum(raw.spent_7d_usd) ?? 0,
    burnRatePerHourUsd: firstNum(burn.last_1h_usd, raw.burn_rate_1h_usd) ?? 0,
    runwayHours,
    tokensToday: firstNum(obj(today.tokens).total, raw.tokens_today) ?? 0,
    avgPromptCostUsd,
    mood: parseMood(raw.mood),
    providers,
    unpricedToday: numOrNull(today.unpriced_messages) ?? 0,
    unpricedModels: Array.isArray(today.unpriced_models)
      ? today.unpriced_models.filter((m): m is string => typeof m === 'string')
      : [],
    updatedAt: parseTime(raw.generated_at ?? raw.updated_at, now),
  };
}

/**
 * One usage event → UsageEvent. Accepts the stream's wrapper
 * {event: UsageEventOut, cost_usd, ...} or a bare UsageEventOut row.
 * Returns null when there is no cost (for example a model the price file doesn't know yet).
 */
export function parseUsageEvent(raw: unknown, now: number): UsageEvent | null {
  if (!isRecord(raw)) return null;
  const row = isRecord(raw.event) ? raw.event : raw;
  const cost = firstNum(raw.cost_usd, row.cost_usd, raw.cost);
  if (cost === null) return null;
  const id = row.id ?? row.message_id;
  const ts = parseTime(row.ts, now);
  const num = (v: unknown) => numOrNull(v) ?? 0;
  return {
    id: typeof id === 'string' || typeof id === 'number' ? String(id) : `event-${ts}`,
    source: text(row.source, 'unknown'),
    provider: text(row.provider, 'unknown'),
    model: text(row.model, 'unknown'),
    ts,
    costUsd: cost,
    inputTokens: num(row.input_tokens),
    outputTokens: num(row.output_tokens),
    thinkingTokens: num(row.thinking_tokens),
    cacheReadTokens: num(row.cache_read),
    cacheWriteTokens: num(row.cache_write_5m) + num(row.cache_write_1h),
  };
}

/** A `credits` event: {provider, amount_usd} */
export function parseCredits(raw: unknown): { provider: string; amountUsd: number } | null {
  if (!isRecord(raw)) return null;
  const amount = numOrNull(raw.amount_usd);
  if (amount === null) return null;
  return { provider: text(raw.provider, 'unknown'), amountUsd: amount };
}
