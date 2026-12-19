/**
 * HttpSpendSource: talks to the real SuJu backend (FastAPI) on
 * http://127.0.0.1:<port> (default 8765, same as backend/app/web_settings.py).
 * Not the default yet: turn it on from the tray menu (Data → SuJu backend)
 * or with SUJU_DATA=http.
 *
 *   GET /api/summary  → the numbers for the cost panel (at start, every minute,
 *                       and shortly after each live update)
 *   GET /api/stream   → live updates as Server-Sent Events:
 *                       hello, usage, mood, refresh (and summary / credits if ever sent)
 *
 * Login: both routes need the backend's login cookie (`suju_session`). Until the
 * backend offers a token for the pet, pass the cookie value in SUJU_SESSION
 * (or a bearer token in SUJU_API_TOKEN). Neither is ever written to disk.
 *
 * It only ever talks to 127.0.0.1 (this computer), never the internet.
 * It runs in the main process, so the web page itself has no network access.
 */
import type { SourceStatus, SpendSource, SpendState, SpendSummary, SpendUpdate } from '../shared/spend';
import { SseParser, type SseMessage } from './sse';
import { parseCredits, parseSummary, parseUsageEvent } from './wire';

export interface HttpSourceOptions {
  port: number;
  /** optional bearer token (SUJU_API_TOKEN) */
  token?: string;
  /** optional value of the backend's `suju_session` login cookie (SUJU_SESSION) */
  sessionCookie?: string;
  /** replaceable in tests */
  fetchImpl?: typeof fetch;
  now?: () => number;
  /** how often to re-ask for the summary, in ms (default 60 s) */
  pollMs?: number;
  /** wait this long after a live update before re-reading the summary (default 800 ms) */
  refreshDelayMs?: number;
}

/** The backend's login cookie name (backend/app/auth/sessions.py). */
export const SESSION_COOKIE = 'suju_session';
const MIN_RETRY_MS = 2000;
const MAX_RETRY_MS = 30_000;

export class HttpSpendSource implements SpendSource {
  readonly kind = 'http' as const;
  readonly baseUrl: string;
  private readonly token?: string;
  private readonly sessionCookie?: string;
  private readonly fetchImpl: typeof fetch;
  private readonly now: () => number;
  private readonly pollMs: number;
  private readonly refreshDelayMs: number;
  private readonly listeners = new Set<(update: SpendUpdate) => void>();
  private status: SourceStatus = 'connecting';
  private latest: SpendSummary | null = null;
  /** counts summaries received, so a slow poll can't overwrite a newer one */
  private summaryCount = 0;
  private running = false;
  private poll: ReturnType<typeof setInterval> | null = null;
  private retryTimer: ReturnType<typeof setTimeout> | null = null;
  private refreshTimer: ReturnType<typeof setTimeout> | null = null;
  private retryMs = MIN_RETRY_MS;
  private streamAbort: AbortController | null = null;
  /** id of the last usage event seen, sent back on reconnect so nothing is missed */
  private lastEventId: string | null = null;

  constructor(options: HttpSourceOptions) {
    const port = Math.round(options.port);
    if (!(port >= 1 && port <= 65535)) throw new Error(`Bad backend port: ${options.port}`);
    // Always the loopback address: the backend listens on this computer only (§7).
    this.baseUrl = `http://127.0.0.1:${port}`;
    this.token = options.token;
    this.sessionCookie = options.sessionCookie;
    this.fetchImpl = options.fetchImpl ?? fetch;
    this.now = options.now ?? Date.now;
    this.pollMs = options.pollMs ?? 60_000;
    this.refreshDelayMs = options.refreshDelayMs ?? 800;
  }

  start(): void {
    if (this.running) return;
    this.running = true;
    this.setStatus('connecting');
    void this.refreshSummary();
    void this.connectStream();
    this.poll = setInterval(() => void this.refreshSummary(), this.pollMs);
  }

  stop(): void {
    this.running = false;
    for (const timer of [this.retryTimer, this.refreshTimer]) if (timer) clearTimeout(timer);
    if (this.poll) clearInterval(this.poll);
    this.poll = null;
    this.retryTimer = null;
    this.refreshTimer = null;
    this.streamAbort?.abort();
    this.streamAbort = null;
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

  private setStatus(status: SourceStatus, detail?: string): void {
    if (status === this.status && detail === undefined) return;
    this.status = status;
    this.emit({ type: 'status', status, ...(detail ? { detail } : {}) });
  }

  private headers(accept: string): Record<string, string> {
    const headers: Record<string, string> = { Accept: accept };
    if (this.token) headers.Authorization = `Bearer ${this.token}`;
    if (this.sessionCookie) headers.Cookie = `${SESSION_COOKIE}=${this.sessionCookie}`;
    return headers;
  }

  private publishSummary(summary: SpendSummary): void {
    this.summaryCount += 1;
    this.latest = summary;
    this.emit({ type: 'summary', summary });
  }

  /** GET /api/summary */
  async refreshSummary(): Promise<void> {
    const countAtStart = this.summaryCount;
    try {
      const response = await this.fetchImpl(`${this.baseUrl}/api/summary`, {
        headers: this.headers('application/json'),
        signal: AbortSignal.timeout(10_000),
      });
      if (response.status === 401) throw new Error('not logged in (set SUJU_SESSION)');
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const summary = parseSummary(await response.json(), this.now());
      if (!summary) throw new Error('summary was not a JSON object');
      // A newer summary arrived while we waited: keep that one.
      if (this.summaryCount === countAtStart) this.publishSummary(summary);
      if (this.status !== 'live') this.setStatus('live');
    } catch (error) {
      if (this.running) this.setStatus('offline', describe(error));
    }
  }

  /** Re-read the summary soon (several live updates in a row cause one request). */
  private refreshSoon(): void {
    if (this.refreshTimer) return;
    this.refreshTimer = setTimeout(() => {
      this.refreshTimer = null;
      if (this.running) void this.refreshSummary();
    }, this.refreshDelayMs);
  }

  /** GET /api/stream, reading Server-Sent Events until the connection ends */
  private async connectStream(): Promise<void> {
    if (!this.running) return;
    const abort = new AbortController();
    this.streamAbort = abort;
    try {
      const headers = this.headers('text/event-stream');
      if (this.lastEventId) headers['Last-Event-ID'] = this.lastEventId;
      const response = await this.fetchImpl(`${this.baseUrl}/api/stream`, { headers, signal: abort.signal });
      if (response.status === 401) throw new Error('not logged in (set SUJU_SESSION)');
      if (!response.ok || !response.body) throw new Error(`HTTP ${response.status}`);
      this.retryMs = MIN_RETRY_MS; // connected: reset the back-off
      this.setStatus('live');

      const parser = new SseParser();
      const decoder = new TextDecoder();
      const reader = response.body.getReader();
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        for (const message of parser.push(decoder.decode(value, { stream: true }))) {
          this.handleMessage(message);
        }
      }
      throw new Error('stream closed');
    } catch (error) {
      if (!this.running || abort.signal.aborted) return;
      this.setStatus('offline', describe(error));
      this.scheduleReconnect();
    }
  }

  /** try again later, waiting longer each time (2 s, 4 s, 8 s … up to 30 s) */
  private scheduleReconnect(): void {
    if (this.retryTimer) clearTimeout(this.retryTimer);
    this.retryTimer = setTimeout(() => {
      this.retryTimer = null;
      void this.refreshSummary();
      void this.connectStream();
    }, this.retryMs);
    this.retryMs = Math.min(MAX_RETRY_MS, this.retryMs * 2);
  }

  /** Turn one SSE message into app updates. Unknown events are ignored. */
  handleMessage(message: SseMessage): void {
    if (message.id) this.lastEventId = message.id;
    let payload: unknown;
    try {
      payload = JSON.parse(message.data);
    } catch {
      return; // not JSON: ignore (keep-alives etc.)
    }
    const now = this.now();
    switch (message.event) {
      case 'usage': {
        const event = parseUsageEvent(payload, now);
        if (event) this.emit({ type: 'usage', event });
        this.refreshSoon(); // $ left, today and the mood changed too
        break;
      }
      case 'hello': // just connected
      case 'mood': // the backend's mood changed
      case 'refresh': // many prompts at once (e.g. a big import)
        this.refreshSoon();
        break;
      case 'summary': {
        const summary = parseSummary(payload, now);
        if (summary) this.publishSummary(summary);
        break;
      }
      case 'credits': {
        const credits = parseCredits(payload);
        if (credits) this.emit({ type: 'credits', ...credits });
        this.refreshSoon();
        break;
      }
      default:
        break;
    }
  }
}

function describe(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}
