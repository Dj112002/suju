/** One thing at a time: messages go inside the hover panel while it is open. */
import { describe, expect, it } from 'vitest';
import { handOver, MIN_HANDOVER_MS, speechTarget } from '../src/shared/speech';

describe('where SuJu says things', () => {
  it('uses the bubble normally and the panel while the panel is open', () => {
    expect(speechTarget(false)).toBe('bubble');
    expect(speechTarget(true)).toBe('panel');
  });

  it('moves a message that is still showing into the panel for its remaining time', () => {
    expect(handOver({ text: '$177.03 left 🪙', until: 5000 }, 1000)).toEqual({
      text: '$177.03 left 🪙',
      durationMs: 4000,
    });
  });

  it('keeps a moved message readable for a moment, even if it was almost over', () => {
    expect(handOver({ text: 'hehe!', until: 1200 }, 1000)?.durationMs).toBe(MIN_HANDOVER_MS);
  });

  it('moves nothing when the bubble is empty or already gone', () => {
    expect(handOver(null, 1000)).toBeNull();
    expect(handOver({ text: 'old', until: 900 }, 1000)).toBeNull();
    expect(handOver({ text: '', until: 5000 }, 1000)).toBeNull();
  });
});
