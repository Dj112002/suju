/**
 * Clicking and dragging SuJu with the mouse: the maths, kept pure so it is easy to test.
 *
 * Adapted from mobile/src/brain/carry.ts (finger → mouse). Kept: tap-or-drag,
 * swing while carried, eyes follow, landing lines. Dropped: springs and the
 * battery landing lines (the desktop has no battery talk).
 *
 * Speeds are in CSS pixels per millisecond.
 */
import type { Point } from './types';

/** A press that moved less than this (pixels) and was short is a click, not a drag. */
export const CLICK_SLOP = 6;
export const CLICK_MAX_MS = 350;

export function isClick(dx: number, dy: number, durationMs: number): boolean {
  return Math.hypot(dx, dy) < CLICK_SLOP && durationMs < CLICK_MAX_MS;
}

const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));

/**
 * Tilt (radians) while carried. Moving right makes her body trail behind
 * (tilt left), like a kitten held by the scruff. Gentle on the desktop.
 */
export function swingAngle(vx: number): number {
  if (!Number.isFinite(vx)) return 0;
  return clamp(-vx * 0.25, -0.35, 0.35);
}

/**
 * Eyes look from SuJu's centre toward the mouse, -1..1 on each axis (down is +y).
 * `reach` is how far (in pet sizes) the mouse can be for a full look.
 */
export function lookAt(pointer: Point, petTopLeft: Point, petSize: number, reach = 1.5): Point {
  const cx = petTopLeft.x + petSize / 2;
  const cy = petTopLeft.y + petSize * 0.45; // roughly eye height
  const r = Math.max(1, petSize * reach);
  return {
    x: clamp((pointer.x - cx) / r, -1, 1),
    y: clamp((pointer.y - cy) / r, -1, 1),
  };
}

/** True when the mouse is close enough to SuJu that her eyes should follow it. */
export function isNearPet(pointer: Point, petTopLeft: Point, petSize: number, radius = 3): boolean {
  const cx = petTopLeft.x + petSize / 2;
  const cy = petTopLeft.y + petSize / 2;
  return Math.hypot(pointer.x - cx, pointer.y - cy) < petSize * radius;
}

/** Faster than this (pixels/ms) at any moment while carried counts as being shaken. */
export const SHAKE_SPEED = 3;

export const DROP_LINES = {
  normal: ['wheee! 😸', 'again! again!', 'that was fun!', 'boop, landed 🐾', 'hehe, put me down 😺'],
  shaken: ['I’m dizzy… 😵‍💫', 'too fast! 🙀', 'whoa whoa whoa!'],
} as const;

/** Pick a landing line, never repeating the previous one. */
export function pickDropLine(random: () => number, shaken: boolean, previous: string | null): string {
  const pool: readonly string[] = shaken ? DROP_LINES.shaken : DROP_LINES.normal;
  const options = pool.filter((line) => line !== previous);
  const list = options.length > 0 ? options : pool;
  return list[Math.min(list.length - 1, Math.floor(random() * list.length))];
}
