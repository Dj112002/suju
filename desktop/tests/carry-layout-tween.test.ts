import { describe, expect, it } from 'vitest';
import { DROP_LINES, isClick, isNearPet, lookAt, pickDropLine, swingAngle } from '../src/shared/brain/carry';
import { easeInOut, tweenAt, walkEase } from '../src/shared/brain/tween';
import { contains, petHitRect, placeNearPet } from '../src/shared/layout';
import { seeded } from './helpers';

describe('carry (click and drag maths)', () => {
  it('tells a click from a drag', () => {
    expect(isClick(2, 2, 100)).toBe(true);
    expect(isClick(10, 0, 100)).toBe(false); // moved too far
    expect(isClick(0, 0, 900)).toBe(false); // held too long
  });

  it('swing tilts against the motion and is capped', () => {
    expect(swingAngle(1)).toBeLessThan(0);
    expect(swingAngle(-1)).toBeGreaterThan(0);
    expect(Math.abs(swingAngle(100))).toBeLessThanOrEqual(0.35);
    expect(swingAngle(Number.NaN)).toBe(0);
  });

  it('eyes look toward the mouse, within -1..1', () => {
    const look = lookAt({ x: 10_000, y: -10_000 }, { x: 0, y: 0 }, 150);
    expect(look).toEqual({ x: 1, y: -1 });
    const centre = lookAt({ x: 75, y: 150 * 0.45 }, { x: 0, y: 0 }, 150);
    expect(centre.x).toBeCloseTo(0);
    expect(centre.y).toBeCloseTo(0);
  });

  it('only follows a mouse that is near', () => {
    expect(isNearPet({ x: 100, y: 100 }, { x: 0, y: 0 }, 150)).toBe(true);
    expect(isNearPet({ x: 2000, y: 100 }, { x: 0, y: 0 }, 150)).toBe(false);
  });

  it('never repeats the previous landing line, dizzy after a shake', () => {
    const random = seeded(1);
    let previous: string | null = null;
    for (let i = 0; i < 30; i += 1) {
      const line = pickDropLine(random, false, previous);
      expect(line).not.toBe(previous);
      expect(DROP_LINES.normal).toContain(line);
      previous = line;
    }
    expect(DROP_LINES.shaken).toContain(pickDropLine(random, true, null));
  });
});

describe('layout', () => {
  const stage = { width: 1000, height: 700 };

  it('hit area is the body, not the empty corners of the box', () => {
    const hit = petHitRect({ x: 100, y: 100 }, 150);
    expect(contains(hit, { x: 175, y: 175 })).toBe(true);
    expect(contains(hit, { x: 101, y: 101 })).toBe(false);
    expect(contains(null, { x: 0, y: 0 })).toBe(false);
  });

  it('puts the panel above SuJu when there is room', () => {
    const p = placeNearPet({ x: 400, y: 500 }, 150, { width: 250, height: 160 }, stage);
    expect(p.y + 160).toBeLessThanOrEqual(500 + 150 * 0.18);
  });

  it('puts it below when she is near the top', () => {
    const p = placeNearPet({ x: 400, y: -10 }, 150, { width: 250, height: 160 }, stage);
    expect(p.y).toBeGreaterThan(-10 + 150 * 0.5);
  });

  it('always stays inside the stage', () => {
    for (const box of [{ x: -60, y: 560 }, { x: 900, y: 560 }, { x: 900, y: -20 }]) {
      const p = placeNearPet(box, 150, { width: 250, height: 160 }, stage);
      expect(p.x).toBeGreaterThanOrEqual(0);
      expect(p.x + 250).toBeLessThanOrEqual(stage.width);
      expect(p.y).toBeGreaterThanOrEqual(0);
      expect(p.y + 160).toBeLessThanOrEqual(stage.height);
    }
  });
});

describe('tween', () => {
  it('easing starts at 0 and ends at 1', () => {
    for (const ease of [easeInOut, walkEase]) {
      expect(ease(0)).toBeCloseTo(0);
      expect(ease(1)).toBeCloseTo(1);
      expect(ease(0.5)).toBeCloseTo(0.5);
      expect(ease(2)).toBeCloseTo(1); // clamped
    }
  });

  it('moves from A to B over the duration', () => {
    const tween = { from: { x: 0, y: 0 }, to: { x: 100, y: 50 }, fromRotation: 0, toRotation: 1, startAt: 1000, durationMs: 1000, steady: false };
    expect(tweenAt(tween, 1000)).toEqual({ pos: { x: 0, y: 0 }, rotation: 0, done: false });
    const end = tweenAt(tween, 2000);
    expect(end.done).toBe(true);
    expect(end.pos).toEqual({ x: 100, y: 50 });
    expect(tweenAt({ ...tween, durationMs: 0 }, 0).done).toBe(true);
  });
});
