import { afterEach, describe, expect, it, vi } from 'vitest';
import { HttpSpendSource } from '../src/data/httpSource';
import { MockLedger, MockSpendSource } from '../src/data/mockSource';
import { SseParser } from '../src/data/sse';
import { parseCredits, parseSummary, parseTime, parseUsageEvent } from '../src/data/wire';
import { budgetMood } from '../src/shared/brain/mood';
import { leftRatio, unpricedNote, type SpendUpdate } from '../src/shared/spend';
import { at, MIN, seeded } from './helpers';

// vi.mock is hoisted: the 'electron' module is replaced before protocol.ts loads it.
vi.mock('electron', () => ({ protocol: {} }));
const { resolveAppFile } = await import('../src/main/protocol');

const NOW = at(10, 0);

describe('wire format (backend JSON → app types)', () => {
  it('maps the real backend SummaryOut (backend/app/api/schemas.py)', () => {
    const s = parseSummary(
      {
        generated_at: '2026-12-12T10:00:00Z',
        mood: { mood: 'worried', reason: 'anthropic: 35% left' },
        usd_left_total: 13.5,
        providers: [
          {
            provider: 'anthropic', credits_usd: 20, first_credit_on: '2026-12-01',
            spent_usd: 13, unpriced_messages: 0, usd_left: 7, fraction_left: 0.35,
            burn: { last_1h_usd: 0.3, last_24h_usd: 4.8, last_7d_usd: 13, per_day_usd: 4.8, basis: '24h' },
            days_left: 1.46, prompts_left: { low: 60, likely: 100, high: 140, average_cost_usd: 0.07, sample_size: 120 }, by_model: [],
          },
          {
            provider: 'openai', credits_usd: 10, first_credit_on: null,
            spent_usd: 3.5, unpriced_messages: 0, usd_left: 6.5, fraction_left: 0.65,
            burn: { last_1h_usd: 0, last_24h_usd: 0.2, last_7d_usd: 3.5, per_day_usd: 0.5, basis: '7d' },
            days_left: 13, prompts_left: null, by_model: [],
          },
        ],
        burn: { last_1h_usd: 0.3, last_24h_usd: 5, last_7d_usd: 16.5, per_day_usd: 5, basis: '24h' },
        today: {
          day: '2026-12-12',
          total_cost_usd: 1.25,
          messages: 25,
          tokens: { total: 480_000 },
          unpriced_messages: 3,
          unpriced_models: ['gpt-9-preview'],
        },
        spent_7d_usd: 16.5,
        daily: [],
      },
      NOW,
    );
    expect(s).toMatchObject({
      leftUsd: 13.5,
      creditsUsd: 30,
      fractionLeft: 0.35, // the lowest provider, like the backend's mood rule
      spentTodayUsd: 1.25,
      spent7dUsd: 16.5,
      burnRatePerHourUsd: 0.3,
      tokensToday: 480_000,
      avgPromptCostUsd: 0.07,
      mood: 'worried',
      unpricedToday: 3,
      unpricedModels: ['gpt-9-preview'],
      updatedAt: Date.parse('2026-12-12T10:00:00Z'),
    });
    // usage with no known price is shown, not silently left out of the totals
    expect(unpricedNote(s)).toBe('3 calls today with no price (gpt-9-preview) · not counted, real spend is higher');
    // the provider that runs out first (days_left 1.46), not total $ ÷ total pace (13.5 / 5 days)
    expect(s?.runwayHours).toBeCloseTo(1.46 * 24);
    expect(s?.providers[0]).toEqual({ provider: 'anthropic', creditsUsd: 20, leftUsd: 7, spentTodayUsd: null, tokensToday: null, daysLeft: 1.46 });
    expect(leftRatio(s)).toBe(0.35);
    expect(budgetMood(s)).toBe('worried'); // the backend's mood wins
  });

  it('treats a user with no credits entered as "unknown budget"', () => {
    const s = parseSummary({ usd_left_total: null, mood: { mood: 'happy', reason: 'no credits' }, providers: [] }, NOW);
    expect(s).toMatchObject({ leftUsd: null, creditsUsd: null, fractionLeft: null, mood: 'happy' });
  });

  it('still accepts the older flat field names', () => {
    const s = parseSummary(
      {
        left_usd: 6.4,
        credits_usd: 10,
        spent_today_usd: 1.2,
        spent_7d_usd: 3.6,
        burn_rate_1h_usd: 0.4,
        runway_hours: 16,
        tokens_today: 12_300,
        avg_prompt_cost_usd: 0.05,
        mood: 'worried',
        providers: [{ provider: 'anthropic', credits_usd: 10, left_usd: 6.4, spent_today_usd: 1.2, tokens_today: 12_300 }],
        updated_at: '2026-12-12T10:00:00Z',
      },
      NOW,
    );
    expect(s).toMatchObject({ leftUsd: 6.4, creditsUsd: 10, runwayHours: 16, mood: 'worried', tokensToday: 12_300 });
    expect(s?.providers[0]).toEqual({ provider: 'anthropic', creditsUsd: 10, leftUsd: 6.4, spentTodayUsd: 1.2, tokensToday: 12_300, daysLeft: null });
    expect(s?.updatedAt).toBe(Date.parse('2026-12-12T10:00:00Z'));
  });

  it('tolerates missing and wrong fields', () => {
    const s = parseSummary({ left_usd: 'lots', mood: 'ecstatic', providers: 'none' }, NOW);
    expect(s).toMatchObject({ leftUsd: null, creditsUsd: null, spentTodayUsd: 0, mood: null, providers: [], updatedAt: NOW });
    expect(parseSummary(null, NOW)).toBeNull();
  });

  it('shows no unpriced warning when every call was priced (or the field is missing)', () => {
    const s = parseSummary({ today: { unpriced_messages: 'x', unpriced_models: [4, 'claude-x'] } }, NOW);
    expect(s).toMatchObject({ unpricedToday: 0, unpricedModels: ['claude-x'] });
    expect(unpricedNote(s)).toBeNull();
    const one = parseSummary({ today: { unpriced_messages: 1, unpriced_models: [] } }, NOW);
    expect(unpricedNote(one)).toBe('1 call today with no price · not counted, real spend is higher');
  });

  it('NEVER keeps prompt or response text (Architecture §7)', () => {
    const event = parseUsageEvent(
      { id: 'm1', cost_usd: 0.84, model: 'claude-opus-5.5', prompt: 'my secret prompt', response: 'secret answer', text: 'x' },
      NOW,
    );
    const asText = JSON.stringify(event);
    expect(asText).not.toContain('secret');
    expect(Object.keys(event!)).not.toContain('prompt');
    const summary = parseSummary({ left_usd: 1, prompt: 'my secret prompt' }, NOW);
    expect(JSON.stringify(summary)).not.toContain('secret');
  });

  it('maps a real `usage` stream event ({event: UsageEventOut, cost_usd, ...})', () => {
    const e = parseUsageEvent(
      {
        event: {
          id: 42, ts: '2026-12-12T09:59:00Z', source: 'claude_code', provider: 'anthropic', model: 'claude-opus-5.5',
          session_id: 's1', project: 'p', is_subagent: false, input_tokens: 1200, output_tokens: 800, thinking_tokens: 300,
          cache_write_5m: 0, cache_write_1h: 0, cache_read: 50_000, web_search_requests: 0, speed: null,
          inference_geo: null, cost_usd: 0.84, cost_status: 'priced', price_version: 'v1',
        },
        cost_usd: 0.84,
        mood: { mood: 'surprised', reason: 'big prompt' },
        usd_left_total: 6.39,
      },
      NOW,
    );
    expect(e).toEqual({
      id: '42', source: 'claude_code', provider: 'anthropic', model: 'claude-opus-5.5', ts: Date.parse('2026-12-12T09:59:00Z'),
      costUsd: 0.84, inputTokens: 1200, outputTokens: 800, thinkingTokens: 300, cacheReadTokens: 50_000, cacheWriteTokens: 0,
    });
    // an unpriced prompt (cost_usd null) is not counted
    expect(parseUsageEvent({ event: { id: 1, cost_usd: null }, cost_usd: null }, NOW)).toBeNull();
  });

  it('maps usage events, including the short {cost} form from §5', () => {
    const e = parseUsageEvent(
      { message_id: 'abc', provider: 'anthropic', ts: 1_765_000_000, cost_usd: 0.1, input_tokens: 10, cache_write_5m: 2, cache_write_1h: 3 },
      NOW,
    );
    expect(e).toMatchObject({ id: 'abc', ts: 1_765_000_000_000, costUsd: 0.1, inputTokens: 10, cacheWriteTokens: 5 });
    expect(parseUsageEvent({ cost: 0.84, mood: 'surprised' }, NOW)?.costUsd).toBe(0.84);
    expect(parseUsageEvent({ model: 'x' }, NOW)).toBeNull(); // no cost: not a usage event
  });

  it('parses times and credits', () => {
    expect(parseTime('nonsense', 5)).toBe(5);
    expect(parseTime(1_765_000_000_123, 5)).toBe(1_765_000_000_123); // already ms
    expect(parseCredits({ provider: 'openai', amount_usd: 10 })).toEqual({ provider: 'openai', amountUsd: 10 });
    expect(parseCredits({ provider: 'openai' })).toBeNull();
  });
});

describe('SSE parser', () => {
  it('handles chunks split anywhere, comments, CRLF and multi-line data', () => {
    const parser = new SseParser();
    expect(parser.push('event: usage\ndata: {"cost')).toEqual([]);
    expect(parser.push('_usd": 0.5}\n\n: keep-alive\n\r\n')).toEqual([{ event: 'usage', data: '{"cost_usd": 0.5}' }]);
    expect(parser.push('id: 7\ndata: line1\r\ndata: line2\r\n\r\n')).toEqual([{ event: 'message', data: 'line1\nline2', id: '7' }]);
  });
});

describe('mock data', () => {
  it('starts believable: some credits spent, happy, long runway', () => {
    const ledger = new MockLedger(seeded(1));
    const s = ledger.summary(NOW);
    const ratio = leftRatio(s)!;
    expect(ratio).toBeGreaterThan(0.5);
    expect(ratio).toBeLessThan(0.8);
    expect(s.runwayHours!).toBeGreaterThan(24);
    expect(budgetMood(s)).toBe('happy');
    expect(s.providers.map((p) => p.provider)).toEqual(['anthropic', 'openai']);
  });

  it('makes mostly cheap prompts with the odd expensive one', () => {
    const ledger = new MockLedger(seeded(2));
    const costs = Array.from({ length: 500 }, (_, i) => ledger.makeEvent(NOW + i * MIN).costUsd);
    const expensive = costs.filter((c) => c > 0.5).length;
    expect(costs.every((c) => c > 0)).toBe(true);
    expect(expensive).toBeGreaterThan(5);
    expect(expensive).toBeLessThan(80);
    const median = [...costs].sort((a, b) => a - b)[250];
    expect(median).toBeLessThan(0.1);
  });

  it('spending lowers money left, adding credits raises it', () => {
    const ledger = new MockLedger(seeded(3));
    const before = ledger.summary(NOW).leftUsd!;
    for (let i = 0; i < 50; i += 1) ledger.makeEvent(NOW + i * 1000);
    const after = ledger.summary(NOW + MIN).leftUsd!;
    expect(after).toBeLessThan(before);
    ledger.addCredits('anthropic', 10);
    expect(ledger.summary(NOW + MIN).leftUsd!).toBeCloseTo(after + 10, 1);
  });

  it('eventually runs low and gets topped up (all moods reachable)', () => {
    const ledger = new MockLedger(seeded(4));
    const moods = new Set<string>();
    let t = NOW;
    for (let i = 0; i < 6000 && moods.size < 3; i += 1) {
      t += 30_000;
      ledger.makeEvent(t);
      moods.add(budgetMood(ledger.summary(t)));
      for (const low of ledger.lowWallets()) ledger.addCredits(low.provider, low.amountUsd);
    }
    expect([...moods].sort()).toEqual(['broke', 'happy', 'worried']);
  });

  describe('MockSpendSource with timers', () => {
    afterEach(() => vi.useRealTimers());

    it('goes live, then streams prompts and summaries; stop() stops everything', () => {
      vi.useFakeTimers();
      const source = new MockSpendSource({ random: seeded(5), speed: 1, now: () => Date.now() });
      const updates: SpendUpdate[] = [];
      source.subscribe((u) => updates.push(u));
      source.start();
      expect(source.state().status).toBe('connecting');
      vi.advanceTimersByTime(500);
      expect(source.state().status).toBe('live');
      expect(source.state().summary).not.toBeNull();
      vi.advanceTimersByTime(10 * MIN);
      const usage = updates.filter((u) => u.type === 'usage');
      expect(usage.length).toBeGreaterThanOrEqual(4);
      source.stop();
      const count = updates.length;
      vi.advanceTimersByTime(10 * MIN);
      expect(updates.length).toBe(count);
    });
  });
});

/** A fake fetch that answers /api/summary with JSON and /api/stream with SSE text. */
function fakeFetch(options: { summary?: unknown; stream?: string; fail?: boolean }) {
  const calls: { url: string; headers: Record<string, string> }[] = [];
  const impl = (async (url: string, init?: RequestInit) => {
    calls.push({ url, headers: (init?.headers ?? {}) as Record<string, string> });
    if (options.fail) throw new Error('connect ECONNREFUSED 127.0.0.1');
    if (url.endsWith('/api/summary')) return new Response(JSON.stringify(options.summary ?? {}), { status: 200 });
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(new TextEncoder().encode(options.stream ?? ''));
        controller.close();
      },
    });
    return new Response(body, { status: 200, headers: { 'content-type': 'text/event-stream' } });
  }) as typeof fetch;
  return { impl, calls };
}

describe('HttpSpendSource (stub for the real backend)', () => {
  it('only ever talks to 127.0.0.1 and rejects bad ports', () => {
    expect(new HttpSpendSource({ port: 8765 }).baseUrl).toBe('http://127.0.0.1:8765');
    expect(() => new HttpSpendSource({ port: 0 })).toThrow();
    expect(() => new HttpSpendSource({ port: 70_000 })).toThrow();
  });

  it('reads the summary and the live stream, and re-reads the summary after a prompt', async () => {
    const { impl, calls } = fakeFetch({
      summary: { usd_left_total: 6.4, providers: [{ provider: 'anthropic', credits_usd: 10, usd_left: 6.4, fraction_left: 0.64 }] },
      stream:
        'retry: 3000\nevent: hello\ndata: {"mood": {"mood": "happy", "reason": ""}, "usd_left_total": 6.4}\n\n' +
        'event: usage\nid: 7\ndata: {"event": {"id": 7, "cost_usd": 0.84}, "cost_usd": 0.84, "usd_left_total": 5.56}\n\n' +
        'event: mood\ndata: {"mood": "surprised", "reason": "big prompt"}\n\n',
    });
    const source = new HttpSpendSource({ port: 8765, token: 't0ken', fetchImpl: impl, pollMs: 1e9, refreshDelayMs: 5 });
    const updates: SpendUpdate[] = [];
    source.subscribe((u) => updates.push(u));
    source.start();
    await vi.waitFor(() => expect(calls.filter((c) => c.url.endsWith('/api/summary')).length).toBeGreaterThanOrEqual(2));
    source.stop();

    expect(calls.map((c) => c.url)).toContain('http://127.0.0.1:8765/api/stream');
    expect(calls[0].headers.Cookie).toBeUndefined(); // no login cookie: the pet uses its token
    expect(calls[0].headers.Authorization).toBe('Bearer t0ken');
    expect(updates.find((u) => u.type === 'usage')).toMatchObject({ event: { id: '7', costUsd: 0.84 } });
    expect(source.state().summary?.leftUsd).toBe(6.4);
  });

  it('sends Last-Event-ID when it reconnects, so no prompt is missed', async () => {
    const { impl, calls } = fakeFetch({ stream: 'event: usage\nid: 41\ndata: {"event": {"id": 41}, "cost_usd": 0.1}\n\n' });
    const source = new HttpSpendSource({ port: 8765, fetchImpl: impl, pollMs: 1e9 });
    source.start();
    try {
      // our fake stream ends at once; the client waits 2 s, then reconnects
      await vi.waitFor(() => expect(calls.filter((c) => c.url.endsWith('/api/stream')).length).toBeGreaterThanOrEqual(2), {
        timeout: 5000,
      });
      const streams = calls.filter((c) => c.url.endsWith('/api/stream'));
      expect(streams[0].headers['Last-Event-ID']).toBeUndefined();
      expect(streams[1].headers['Last-Event-ID']).toBe('41');
    } finally {
      source.stop();
    }
  });

  it('reports "offline" when the backend is not running', async () => {
    const { impl } = fakeFetch({ fail: true });
    const source = new HttpSpendSource({ port: 8765, fetchImpl: impl, pollMs: 1e9 });
    source.start();
    await vi.waitFor(() => expect(source.state().status).toBe('offline'));
    source.stop();
  });
});

describe('suju://app file guard', () => {
  const root = '/app/dist/renderer';
  it('serves files inside the renderer folder only', () => {
    expect(resolveAppFile('suju://app/index.html', root)).toBe('/app/dist/renderer/index.html');
    expect(resolveAppFile('suju://app/', root)).toBe('/app/dist/renderer/index.html');
    expect(resolveAppFile('suju://app/assets/suju_rive.riv', root)).toBe('/app/dist/renderer/assets/suju_rive.riv');
    expect(resolveAppFile('suju://app/../../etc/passwd', root)?.startsWith(root)).toBe(true);
    // encoded dots are normalised by the URL parser and still land inside the folder
    expect(resolveAppFile('suju://app/%2e%2e/%2e%2e/secret', root)).toBe('/app/dist/renderer/secret');
    expect(resolveAppFile('suju://other/index.html', root)).toBeNull();
    expect(resolveAppFile('https://app/index.html', root)).toBeNull();
  });
});

describe('HttpSpendSource sign-in errors', () => {
  it('a 401 explains how to fix it, without the old SUJU_SESSION hint', async () => {
    const impl = (async () => new Response('{}', { status: 401 })) as unknown as typeof fetch;
    const source = new HttpSpendSource({ port: 8765, token: 'x', fetchImpl: impl, pollMs: 1e9, refreshDelayMs: 5 });
    const updates: SpendUpdate[] = [];
    source.subscribe((u) => updates.push(u));
    source.start();
    await vi.waitFor(() => expect(updates.some((u) => u.type === 'status' && u.detail)).toBe(true));
    source.stop();
    const details = updates.filter((u) => u.type === 'status').map((u) => (u as { detail?: string }).detail ?? '');
    expect(details.join(' ')).toContain('pet_token');
    expect(details.join(' ')).not.toContain('SUJU_SESSION');
  });
});
