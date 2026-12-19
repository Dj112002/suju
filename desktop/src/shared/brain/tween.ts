/**
 * Moving SuJu smoothly from A to B over time ("tweening").
 * Pure maths so it can be tested; the renderer calls `tweenAt` every frame.
 */
import type { Point } from './types';

/** Slow at the start and end, faster in the middle (t and the result are 0..1). */
export function easeInOut(t: number): number {
  const x = Math.max(0, Math.min(1, t));
  return x < 0.5 ? 2 * x * x : 1 - (-2 * x + 2) ** 2 / 2;
}

/** Walking: steady speed, only a short ease at both ends. */
export function walkEase(t: number): number {
  const x = Math.max(0, Math.min(1, t));
  const edge = 0.12;
  if (x < edge) return (x * x) / (2 * edge * (1 - edge));
  if (x > 1 - edge) return 1 - ((1 - x) * (1 - x)) / (2 * edge * (1 - edge));
  return (x - edge / 2) / (1 - edge);
}

export interface Tween {
  from: Point;
  to: Point;
  fromRotation: number;
  toRotation: number;
  startAt: number;
  durationMs: number;
  /** true = walking ease, false = soft ease in/out */
  steady: boolean;
}

/** Where SuJu is at time `now`, and whether she has arrived. */
export function tweenAt(tween: Tween, now: number): { pos: Point; rotation: number; done: boolean } {
  if (tween.durationMs <= 0) {
    return { pos: { ...tween.to }, rotation: tween.toRotation, done: true };
  }
  const t = (now - tween.startAt) / tween.durationMs;
  const k = tween.steady ? walkEase(t) : easeInOut(t);
  return {
    pos: {
      x: tween.from.x + (tween.to.x - tween.from.x) * k,
      y: tween.from.y + (tween.to.y - tween.from.y) * k,
    },
    rotation: tween.fromRotation + (tween.toRotation - tween.fromRotation) * k,
    done: t >= 1,
  };
}
