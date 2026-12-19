/**
 * A tiny parser for Server-Sent Events (SSE), the format of GET /api/stream.
 *
 * SSE is plain text: the server sends blocks separated by a blank line, e.g.
 *
 *   event: usage
 *   data: {"cost_usd": 0.84, ...}
 *
 * Bytes arrive in random-sized chunks, so we keep the unfinished part in a
 * buffer until its blank line arrives. Spec: https://html.spec.whatwg.org/multipage/server-sent-events.html
 */

export interface SseMessage {
  /** the `event:` name, or "message" when there was none */
  event: string;
  /** all `data:` lines joined with "\n" */
  data: string;
  /** the `id:` field, if any */
  id?: string;
}

export class SseParser {
  private buffer = '';

  /** Feed the next chunk of text; returns the messages that are now complete. */
  push(chunk: string): SseMessage[] {
    this.buffer += chunk;
    const messages: SseMessage[] = [];
    // Normalise line endings, then split off every complete block.
    this.buffer = this.buffer.replace(/\r\n?/g, '\n');
    let end = this.buffer.indexOf('\n\n');
    while (end !== -1) {
      const block = this.buffer.slice(0, end);
      this.buffer = this.buffer.slice(end + 2);
      const message = parseBlock(block);
      if (message) messages.push(message);
      end = this.buffer.indexOf('\n\n');
    }
    // Guard against a server that never sends a blank line.
    if (this.buffer.length > 1_000_000) this.buffer = '';
    return messages;
  }
}

function parseBlock(block: string): SseMessage | null {
  let event = 'message';
  let id: string | undefined;
  const data: string[] = [];
  for (const line of block.split('\n')) {
    if (line === '' || line.startsWith(':')) continue; // ":" lines are comments / keep-alives
    const colon = line.indexOf(':');
    const field = colon === -1 ? line : line.slice(0, colon);
    let value = colon === -1 ? '' : line.slice(colon + 1);
    if (value.startsWith(' ')) value = value.slice(1);
    if (field === 'event') event = value;
    else if (field === 'data') data.push(value);
    else if (field === 'id') id = value;
  }
  if (data.length === 0) return null;
  return { event, data: data.join('\n'), ...(id !== undefined ? { id } : {}) };
}
