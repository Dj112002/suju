/**
 * MockSpendSource: made-up but believable spending data, used until the real
 * backend (Phase 1–2) is ready. It behaves like a developer using Claude Code:
 *
 *   - a prompt every 30–120 seconds, mostly cheap ($0.01–$0.10),
 *     now and then an expensive one ($0.55–$1.20) so SuJu gets surprised
 *   - $35 of credits ($25 Anthropic + $10 OpenAI), about a third already spent
 *   - when a provider gets below 8 %, "you" add credits a few minutes later
 *     (so SuJu can say "new credits! 🎉")
 *
 * Set SUJU_MOCK_SPEED=20 (for example) to make everything happen 20× faster,
 * handy for watching all of SuJu's moods in a few minutes.
 *
 * The data contains no prompt text, only numbers (Architecture §7).
 */
import type {
  ProviderSummary,
  SourceStatus,
  SpendSource,
  SpendState,
  SpendSummary,
  SpendUpdate,
  UsageEvent,
} from '../shared/spend';

const HOUR_MS = 3_600_000;
const DAY_MS = 24 * HOUR_MS;

/** Prices per token (from the example table in Architecture §3.2; demo only). */
const MODELS = {
  'claude-haiku-5.5': { provider: 'anthropic', input: 0.1e-6, output: 0.5e-6, cacheRead: 0.01e-6 },
  'claude-sonnet-5.5': { provider: 'anthropic', input: 2e-6, output: 10e-6, cacheRead: 0.2e-6 },
  'claude-opus-5.5': { provider: 'anthropic', input: 4e-6, output: 20e-6, cacheRead: 0.2e-6 },
  'gpt-5-mini': { provider: 'openai', input: 0.25e-6, output: 2e-6, cacheRead: 0.025e-6 },
} as const;
type ModelName = keyof typeof MODELS;

/** One provider's money in the simulation. */
interface Wallet {
  provider: string;
  creditsUsd: number;
  /** spend that happened before the app started (older history) */
  spentBeforeUsd: number;
  /** part of spentBefore that happened in the last 24 h / today */
  spentLast24hBeforeUsd: number;
  spentTodayBeforeUsd: number;
  tokensTodayBefore: number;
  topUpUsd: number;
  /** everything spent since the app started (never trimmed) */
  spentInSessionUsd: number;
}

/**
 * The pure part of the mock: a little ledger of credits and prompts.
 * No timers in here, so tests can drive it step by step.
 */
export class MockLedger {
  private readonly wallets: Wallet[];
  private readonly events: UsageEvent[] = [];
  private counter = 0;

  constructor(private readonly random: () => number = Math.random) {
    this.wallets = [
      {
        provider: 'anthropic',
        creditsUsd: 25,
        spentBeforeUsd: 9.2,
        spentLast24hBeforeUsd: 3.1,
        spentTodayBeforeUsd: 0.85,
        tokensTodayBefore: 412_000,
        topUpUsd: 10,
        spentInSessionUsd: 0,
      },
      {
        provider: 'openai',
        creditsUsd: 10,
        spentBeforeUsd: 2.6,
        spentLast24hBeforeUsd: 0.7,
        spentTodayBeforeUsd: 0.2,
        tokensTodayBefore: 96_000,
        topUpUsd: 5,
        spentInSessionUsd: 0,
      },
    ];
  }

  private between(min: number, max: number): number {
    return min + (max - min) * this.random();
  }

  /** Make up one prompt at time `now` (and remember it). */
  makeEvent(now: number): UsageEvent {
    const r = this.random();
    const expensive = r < 0.06;
    let model: ModelName;
    if (expensive) model = 'claude-opus-5.5';
    else if (r < 0.2) model = 'gpt-5-mini';
    else if (r < 0.38) model = 'claude-haiku-5.5';
    else if (r < 0.85) model = 'claude-sonnet-5.5';
    else model = 'claude-opus-5.5';
    const price = MODELS[model];

    const inputTokens = Math.round(expensive ? this.between(110_000, 180_000) : this.between(500, 8000));
    const cacheReadTokens = Math.round(this.between(5000, 80_000));
    const outputTokens = Math.round(expensive ? this.between(8000, 16_000) : this.between(150, 3000));
    const thinkingTokens = model === 'claude-haiku-5.5' ? 0 : Math.round(this.between(0, 2000));
    const costUsd =
      inputTokens * price.input +
      (outputTokens + thinkingTokens) * price.output + // thinking is billed as output (§3.2)
      cacheReadTokens * price.cacheRead;

    this.counter += 1;
    const event: UsageEvent = {
      id: `mock-${now}-${this.counter}`,
      source: price.provider === 'anthropic' ? 'claude_code' : 'proxy',
      provider: price.provider,
      model,
      ts: now,
      costUsd: Math.round(costUsd * 10000) / 10000,
      inputTokens,
      outputTokens,
      thinkingTokens,
      cacheReadTokens,
      cacheWriteTokens: 0,
    };
    this.events.push(event);
    const wallet = this.wallets.find((w) => w.provider === event.provider);
    if (wallet) wallet.spentInSessionUsd += event.costUsd;
    // Keep only a week of prompts in memory.
    while (this.events.length > 0 && now - this.events[0].ts > 7 * DAY_MS) this.events.shift();
    return event;
  }

  /** Add credits ("I added $10"). */
  addCredits(provider: string, amountUsd: number): void {
    const wallet = this.wallets.find((w) => w.provider === provider);
    if (wallet) wallet.creditsUsd += amountUsd;
  }

  /** Providers that are below 8 % and should get a top-up, with the amount. */
  lowWallets(): { provider: string; amountUsd: number }[] {
    return this.wallets
      .filter((w) => this.leftOf(w) < w.creditsUsd * 0.08)
      .map((w) => ({ provider: w.provider, amountUsd: w.topUpUsd }));
  }

  private leftOf(w: Wallet): number {
    return w.creditsUsd - w.spentBeforeUsd - w.spentInSessionUsd;
  }

  /** The summary the real backend would send for GET /api/summary. */
  summary(now: number): SpendSummary {
    const midnight = new Date(now);
    midnight.setHours(0, 0, 0, 0);
    const startOfToday = midnight.getTime();

    const providers: ProviderSummary[] = this.wallets.map((w) => {
      const today = this.events.filter((e) => e.provider === w.provider && e.ts >= startOfToday);
      // Like the backend: each provider's own pace (last 24 h) → days until ITS credits run out.
      const perDay =
        w.spentLast24hBeforeUsd +
        this.events.filter((e) => e.provider === w.provider && e.ts >= now - DAY_MS).reduce((s, e) => s + e.costUsd, 0);
      const left = Math.max(0, this.leftOf(w));
      return {
        provider: w.provider,
        creditsUsd: round2(w.creditsUsd),
        leftUsd: round2(this.leftOf(w)),
        spentTodayUsd: round2(w.spentTodayBeforeUsd + today.reduce((s, e) => s + e.costUsd, 0)),
        tokensToday:
          w.tokensTodayBefore +
          today.reduce((s, e) => s + e.inputTokens + e.outputTokens + e.thinkingTokens + e.cacheReadTokens, 0),
        daysLeft: left <= 0 ? 0 : perDay > 0 ? left / perDay : null,
      };
    });

    const sum = (pick: (p: ProviderSummary) => number | null) => providers.reduce((s, p) => s + (pick(p) ?? 0), 0);
    const leftUsd = round2(sum((p) => p.leftUsd ?? 0));
    const creditsUsd = round2(sum((p) => p.creditsUsd ?? 0));
    const spentLastHour = this.events.filter((e) => e.ts >= now - HOUR_MS).reduce((s, e) => s + e.costUsd, 0);
    const soonestDays = providers.map((p) => p.daysLeft).filter((d): d is number => d !== null);
    const recent = this.events.slice(-50);

    // Like the backend: the % left is the LOWEST of all providers.
    const fractions = providers
      .filter((p) => p.creditsUsd !== null && p.creditsUsd > 0 && p.leftUsd !== null)
      .map((p) => Math.max(0, p.leftUsd! / p.creditsUsd!));

    return {
      leftUsd,
      creditsUsd,
      fractionLeft: fractions.length > 0 ? Math.min(...fractions) : null,
      spentTodayUsd: round2(sum((p) => p.spentTodayUsd)),
      spent7dUsd: round2(
        this.wallets.reduce((s, w) => s + w.spentBeforeUsd, 0) + this.events.reduce((s, e) => s + e.costUsd, 0),
      ),
      burnRatePerHourUsd: round2(spentLastHour),
      // Like the backend: the runway is the provider that runs out FIRST (money can't move between providers).
      runwayHours: soonestDays.length > 0 ? Math.min(...soonestDays) * 24 : null,
      tokensToday: sum((p) => p.tokensToday),
      avgPromptCostUsd:
        recent.length >= 5 ? recent.reduce((s, e) => s + e.costUsd, 0) / recent.length : 0.05,
      mood: null, // the app works the mood out itself
      providers,
      unpricedToday: 0, // the demo only uses models it has prices for
      unpricedModels: [],
      updatedAt: now,
    };
  }
}

function round2(n: number): number {
  return Math.round(n * 100) / 100;
}

export interface MockSourceOptions {
  random?: () => number;
  /** 1 = real time; 20 = everything 20× faster */
  speed?: number;
  /** clock, replaceable in tests */
  now?: () => number;
}

/** The mock wrapped as a SpendSource with timers, like the real one. */
export class MockSpendSource implements SpendSource {
  readonly kind = 'mock' as const;
  private readonly ledger: MockLedger;
  private readonly random: () => number;
  private readonly speed: number;
  private readonly now: () => number;
  private readonly listeners = new Set<(update: SpendUpdate) => void>();
  private timers: ReturnType<typeof setTimeout>[] = [];
  private refresh: ReturnType<typeof setInterval> | null = null;
  private status: SourceStatus = 'connecting';
  private latest: SpendSummary | null = null;
  private topUpPending = new Set<string>();
  private running = false;

  constructor(options: MockSourceOptions = {}) {
    this.random = options.random ?? Math.random;
    this.speed = Math.max(0.1, options.speed ?? 1);
    this.now = options.now ?? Date.now;
    this.ledger = new MockLedger(this.random);
  }

  start(): void {
    if (this.running) return;
    this.running = true;
    this.setStatus('connecting');
    this.later(400, () => {
      this.setStatus('live');
      this.publishSummary();
      this.scheduleNextPrompt();
    });
    // The burn rate drifts even without prompts, so refresh the summary now and then.
    this.refresh = setInterval(() => this.publishSummary(), 30_000 / this.speed);
  }

  stop(): void {
    this.running = false;
    this.timers.forEach(clearTimeout);
    this.timers = [];
    if (this.refresh) clearInterval(this.refresh);
    this.refresh = null;
  }

  subscribe(listener: (update: SpendUpdate) => void): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }

  state(): SpendState {
    return { kind: this.kind, status: this.status, summary: this.latest };
  }

  // ───────────── internals ─────────────

  private emit(update: SpendUpdate): void {
    for (const listener of this.listeners) listener(update);
  }

  private setStatus(status: SourceStatus): void {
    this.status = status;
    this.emit({ type: 'status', status, detail: 'demo data' });
  }

  private publishSummary(): void {
    this.latest = this.ledger.summary(this.now());
    this.emit({ type: 'summary', summary: this.latest });
  }

  /** run `fn` after `ms` real-time milliseconds, divided by the speed */
  private later(ms: number, fn: () => void): void {
    const timer = setTimeout(() => {
      this.timers = this.timers.filter((t) => t !== timer);
      if (this.running) fn();
    }, ms / this.speed);
    this.timers.push(timer);
  }

  private scheduleNextPrompt(): void {
    const waitMs = 30_000 + this.random() * 90_000;
    this.later(waitMs, () => {
      const event = this.ledger.makeEvent(this.now());
      this.emit({ type: 'usage', event });
      this.publishSummary();
      this.scheduleTopUps();
      this.scheduleNextPrompt();
    });
  }

  /** a few minutes after a wallet runs low, "you" add credits */
  private scheduleTopUps(): void {
    for (const low of this.ledger.lowWallets()) {
      if (this.topUpPending.has(low.provider)) continue;
      this.topUpPending.add(low.provider);
      this.later(3 * 60_000, () => {
        this.topUpPending.delete(low.provider);
        this.ledger.addCredits(low.provider, low.amountUsd);
        this.emit({ type: 'credits', provider: low.provider, amountUsd: low.amountUsd });
        this.publishSummary();
      });
    }
  }
}
