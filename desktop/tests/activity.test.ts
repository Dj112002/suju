import { describe, expect, it, vi } from 'vitest';
import { ACTIVE_IF_IDLE_UNDER_MS, createActivityReporter, REPORT_EVERY_MS } from '../src/shared/activity';
import { HttpSpendSource } from '../src/data/httpSource';

describe('activity reports for the dashboard mood', () => {
  it('reports while the user is active, at most once a minute, never while idle', () => {
    const report = vi.fn();
    const r = createActivityReporter(report);
    expect(r.tick(ACTIVE_IF_IDLE_UNDER_MS, 0)).toBe(false); // away from the keyboard
    expect(r.tick(500, 1_000)).toBe(true); // typing: report straight away
    expect(r.tick(500, 1_000 + REPORT_EVERY_MS - 1)).toBe(false); // throttled
    expect(r.tick(500, 1_000 + REPORT_EVERY_MS)).toBe(true);
    expect(report).toHaveBeenCalledTimes(2);
  });

  it('HttpSpendSource posts only a bare "active now" to /api/pet/activity with the pet token', async () => {
    const calls: { url: string; init: RequestInit }[] = [];
    const impl = (async (url: string, init: RequestInit) => {
      calls.push({ url, init });
      return new Response(null, { status: 204 });
    }) as unknown as typeof fetch;
    new HttpSpendSource({ port: 8765, token: 't0ken', fetchImpl: impl }).reportActivity();
    await vi.waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0].url).toBe('http://127.0.0.1:8765/api/pet/activity');
    expect(calls[0].init.method).toBe('POST');
    expect(calls[0].init.body).toBeUndefined(); // no keystrokes, no data: just "now"
    expect((calls[0].init.headers as Record<string, string>).Authorization).toBe('Bearer t0ken');
  });
});
