/**
 * One thing at a time above SuJu's head: while the hover panel is open, her messages
 * are shown as a line INSIDE the panel instead of in the speech bubble (both sit above
 * her, so they would overlap). Pure logic, so it can be tested without a window.
 */

export type SpeechTarget = 'panel' | 'bubble';

/** Where a new message goes. */
export function speechTarget(panelOpen: boolean): SpeechTarget {
  return panelOpen ? 'panel' : 'bubble';
}

/** A message with an end time (ms timestamps). */
export interface Spoken {
  text: string;
  until: number;
}

/** The shortest time a handed-over message stays readable. */
export const MIN_HANDOVER_MS = 1500;

/**
 * The panel is opening while the bubble still shows a message: move that message into
 * the panel for the time it had left (at least MIN_HANDOVER_MS). null = nothing to move.
 */
export function handOver(bubble: Spoken | null, now: number): { text: string; durationMs: number } | null {
  if (!bubble || !bubble.text || bubble.until <= now) return null;
  return { text: bubble.text, durationMs: Math.max(MIN_HANDOVER_MS, bubble.until - now) };
}
