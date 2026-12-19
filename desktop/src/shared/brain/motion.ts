/**
 * Motion planner: decides where SuJu goes on the desktop.
 *
 * Adapted from mobile/src/brain/motion.ts. The geometry helpers (floor,
 * peeks, body width) are the same; the planner adds the desktop rules from
 * Architecture.md §4.5:
 *   - switch on: glide in like a ghost from a RANDOM edge or corner
 *   - first 10 minutes: stay near where she appeared (idle life only)
 *   - after that: wander along the bottom of the screen now and then, peek from corners
 *   - pin mode: stay exactly where you put her
 *   - polite: don't start walking while you are busy, don't walk under the mouse
 *
 * Pure TypeScript: the renderer calls `planner.next(ctx)` whenever the previous
 * step has finished and animates SuJu's box to `step.to`.
 * Positions are always the TOP-LEFT corner of SuJu's square box, in stage
 * coordinates (0,0 = top-left of the display's work area).
 */
import { MINUTE_MS } from './time';
import {
  PET_BOX,
  type Edge,
  type MotionContext,
  type MotionPlanner,
  type MotionPlannerOptions,
  type MotionStep,
  type Point,
} from './types';

// ───────────────────────────── Tunables ─────────────────────────────

/** gap between SuJu's feet and the bottom of the work area, in CSS pixels */
const FLOOR_MARGIN_PX = 6;
/** a side peek shows only this share of the body */
const SIDE_PEEK_VISIBLE = 0.45;
/** a bottom peek shows only this share of the box (the head) */
const BOTTOM_PEEK_VISIBLE = 0.45;
/** a wander must move at least this share of the screen width */
const MIN_WANDER_SHARE = 0.12;
/** walking speed range, pixels per second */
const WALK_SPEED = { min: 55, max: 85 };
/** floating down to the floor after being dropped, pixels per second */
const FLOAT_SPEED = 140;
/** calm time before wandering starts (Architecture §4.5) */
export const DEFAULT_WANDER_AFTER_MS = 10 * MINUTE_MS;
/** the switch-on glide */
const ENTER_MS = 1600;

type PeekKind = 'left' | 'right' | 'bottom' | 'bottomLeft' | 'bottomRight';
type EnterFrom = 'left' | 'right' | 'bottom' | 'top' | 'bottomLeft' | 'bottomRight' | 'topLeft' | 'topRight';
const ENTER_FROM: readonly EnterFrom[] = [
  'left',
  'right',
  'bottom',
  'top',
  'bottomLeft',
  'bottomRight',
  'topLeft',
  'topRight',
];

// ───────────────────────────── Geometry helpers ─────────────────────────────

type Geo = Pick<MotionContext, 'screen' | 'pet'>;

export function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

/** width of SuJu's body (not the whole box) */
export function bodyWidth(ctx: Pick<MotionContext, 'pet'>): number {
  return ctx.pet.width * PET_BOX.bodyWidth;
}

/** gap between the box's left side and the body's left side */
export function bodyOffset(ctx: Pick<MotionContext, 'pet'>): number {
  return (ctx.pet.width - bodyWidth(ctx)) / 2;
}

/** y (box top) at which SuJu's feet stand on the bottom of the work area */
export function floorY(ctx: Geo): number {
  const y = ctx.screen.height - ctx.pet.height * PET_BOX.groundY - FLOOR_MARGIN_PX;
  // On a very short screen, at least keep the ears below the top edge.
  return Math.max(y, -ctx.pet.height * PET_BOX.earsTopY);
}

/** Allowed box-x range so the whole body stays on screen. */
export function floorXRange(ctx: Geo): { min: number; max: number } {
  const min = -bodyOffset(ctx);
  const max = ctx.screen.width - ctx.pet.width + bodyOffset(ctx);
  if (max < min) {
    const centred = (ctx.screen.width - ctx.pet.width) / 2;
    return { min: centred, max: centred };
  }
  return { min, max };
}

/** move any x into the valid floor range */
export function clampFloorX(x: number, ctx: Geo): number {
  const { min, max } = floorXRange(ctx);
  return clamp(x, min, max);
}

/**
 * Keep a box position on screen: the whole body inside the stage horizontally,
 * the ears below the top edge and the feet above the bottom edge.
 * Used for dragging and for restoring a pinned position.
 */
export function clampToStage(p: Point, ctx: Geo): Point {
  const { min, max } = floorXRange(ctx);
  const minY = -ctx.pet.height * PET_BOX.earsTopY;
  const maxY = floorY(ctx);
  return { x: clamp(p.x, min, max), y: clamp(p.y, minY, Math.max(minY, maxY)) };
}

/** true when the screen is too narrow for side peeks (less than 2 pets wide) */
export function isNarrow(ctx: Geo): boolean {
  return ctx.screen.width < ctx.pet.width * 2;
}

/** true when the box is standing on the floor with its body fully visible */
export function isOnFloor(p: Point, ctx: Geo): boolean {
  const { min, max } = floorXRange(ctx);
  const tolerance = 1; // pixels; animations may stop a hair off
  return p.x >= min - tolerance && p.x <= max + tolerance && Math.abs(p.y - floorY(ctx)) <= tolerance;
}

/**
 * Box position for a peek. Side peeks show ~45% of the body on the floor;
 * bottom peeks show only the head. `rx` (0..1) picks x for bottom peeks.
 */
export function peekPosition(kind: PeekKind, ctx: Geo, rx = 0.5): Point {
  const bw = bodyWidth(ctx);
  const off = bodyOffset(ctx);
  const headY = ctx.screen.height - ctx.pet.height * BOTTOM_PEEK_VISIBLE;
  const { min, max } = floorXRange(ctx);
  switch (kind) {
    case 'left':
      return { x: SIDE_PEEK_VISIBLE * bw - bw - off, y: floorY(ctx) };
    case 'right':
      return { x: ctx.screen.width - SIDE_PEEK_VISIBLE * bw - off, y: floorY(ctx) };
    case 'bottom':
      return { x: min + (max - min) * rx, y: headY };
    case 'bottomLeft':
      return { x: min - bw * 0.3, y: headY };
    case 'bottomRight':
      return { x: max + bw * 0.3, y: headY };
  }
}

/** A spot just outside the stage on the given side/corner (where the ghost glide starts). */
export function offStagePoint(from: EnterFrom, ctx: Geo, landingX: number): Point {
  const w = ctx.pet.width;
  const h = ctx.pet.height;
  const left = -w;
  const right = ctx.screen.width;
  const top = -h;
  const bottom = ctx.screen.height;
  switch (from) {
    case 'left':
      return { x: left, y: floorY(ctx) };
    case 'right':
      return { x: right, y: floorY(ctx) };
    case 'bottom':
      return { x: landingX, y: bottom };
    case 'top':
      return { x: landingX, y: top };
    case 'bottomLeft':
      return { x: left, y: bottom };
    case 'bottomRight':
      return { x: right, y: bottom };
    case 'topLeft':
      return { x: left, y: top };
    case 'topRight':
      return { x: right, y: top };
  }
}

function edgeOf(from: EnterFrom): Edge {
  if (from.startsWith('top')) return 'top';
  if (from.startsWith('bottom')) return 'bottom';
  return from === 'left' ? 'left' : 'right';
}

// ───────────────────────────── Planner ─────────────────────────────

export function createMotionPlanner(options: MotionPlannerOptions = {}): MotionPlanner {
  const random = options.random ?? Math.random;
  const wanderAfterMs = options.wanderAfterMs ?? DEFAULT_WANDER_AFTER_MS;

  let startedAt: number | null = null; // ctx.now of the first call
  let lastKind: MotionStep['kind'] | null = null;

  /** random number in [min, max) */
  const between = (min: number, max: number) => min + (max - min) * random();
  /** pick one item from a list */
  const pick = <T>(items: readonly T[]): T =>
    items[Math.min(items.length - 1, Math.floor(random() * items.length))];

  /** look toward the middle of the screen from box position `p` */
  function lookToCentre(p: Point, ctx: MotionContext): Point {
    const petCentreX = p.x + ctx.pet.width / 2;
    const dx = (ctx.screen.width / 2 - petCentreX) / Math.max(1, ctx.screen.width / 2);
    return { x: clamp(dx, -1, 1) * 0.7, y: 0 };
  }

  /** switch on: glide in from a random edge or corner to a spot on the floor near it */
  function enter(ctx: MotionContext): MotionStep {
    const from = pick(ENTER_FROM);
    const { min, max } = floorXRange(ctx);
    const near = ctx.screen.width * 0.12 * random(); // a little way in from the edge
    let x: number;
    if (from === 'left' || from === 'bottomLeft' || from === 'topLeft') x = min + near;
    else if (from === 'right' || from === 'bottomRight' || from === 'topRight') x = max - near;
    else x = between(min, max);
    const to = { x: clampFloorX(x, ctx), y: floorY(ctx) };
    const look = lookToCentre(to, ctx);
    return {
      kind: 'enter',
      from: offStagePoint(from, ctx, to.x),
      to,
      durationMs: ENTER_MS,
      holdMs: between(3000, 6000),
      walking: false,
      look,
      rotation: 0,
      facing: look.x < 0 ? -1 : 1,
      edge: edgeOf(from),
    };
  }

  function sit(ctx: MotionContext, holdMs: number, look: Point): MotionStep {
    return {
      kind: 'sit',
      to: { x: ctx.current.x, y: ctx.current.y },
      durationMs: 0,
      holdMs,
      walking: false,
      look,
      rotation: 0,
      facing: look.x < 0 ? -1 : 1,
    };
  }

  /** a short random glance while sitting */
  const glance = (): Point => ({ x: between(-0.4, 0.4), y: between(-0.2, 0.3) });

  /** walk along the floor from `current` to box-x `targetX` */
  function walkTo(targetX: number, ctx: MotionContext): MotionStep {
    const to = { x: clampFloorX(targetX, ctx), y: floorY(ctx) };
    const dx = to.x - ctx.current.x;
    const distance = Math.hypot(dx, to.y - ctx.current.y);
    const speed = between(WALK_SPEED.min, WALK_SPEED.max);
    const facing: 1 | -1 = dx < 0 ? -1 : 1;
    return {
      kind: 'wander',
      to,
      durationMs: Math.max(300, (distance / speed) * 1000),
      holdMs: between(8000, 20000),
      walking: Math.abs(dx) > 1,
      look: { x: 0.6 * facing, y: 0 },
      rotation: 0,
      facing,
    };
  }

  /** true when box-x `x` would put SuJu right under the mouse pointer */
  function underCursor(x: number, ctx: MotionContext): boolean {
    const cursor = ctx.cursor;
    if (!cursor) return false;
    const nearFloor = cursor.y > floorY(ctx) - ctx.pet.height; // pointer is down in SuJu's lane
    const centre = x + ctx.pet.width / 2;
    return nearFloor && Math.abs(cursor.x - centre) < ctx.pet.width * 1.5;
  }

  /** wander to a random floor x at least 12% of the screen width away (not under the mouse) */
  function wander(ctx: MotionContext): MotionStep | null {
    const { min, max } = floorXRange(ctx);
    const from = clampFloorX(ctx.current.x, ctx);
    const minDist = ctx.screen.width * MIN_WANDER_SHARE;
    const leftLen = Math.max(0, from - minDist - min);
    const rightLen = Math.max(0, max - (from + minDist));
    if (leftLen + rightLen <= 0) return null;
    for (let attempt = 0; attempt < 4; attempt += 1) {
      const r = random() * (leftLen + rightLen);
      const x = r < leftLen ? min + r : from + minDist + (r - leftLen);
      if (!underCursor(x, ctx)) return walkTo(x, ctx);
    }
    return null;
  }

  /** after a peek: walk back to a visible floor spot */
  function returnToFloor(ctx: MotionContext): MotionStep {
    const from = clampFloorX(ctx.current.x, ctx);
    const towardCentre = from + ctx.pet.width / 2 < ctx.screen.width / 2 ? 1 : -1;
    return walkTo(from + towardCentre * ctx.screen.width * between(0.04, 0.1), ctx);
  }

  /** dropped somewhere in the air: float gently straight down to the floor (ghost style) */
  function floatDown(ctx: MotionContext): MotionStep {
    const to = { x: clampFloorX(ctx.current.x, ctx), y: floorY(ctx) };
    const distance = Math.hypot(to.x - ctx.current.x, to.y - ctx.current.y);
    return {
      kind: 'wander',
      to,
      durationMs: Math.max(400, (distance / FLOAT_SPEED) * 1000),
      holdMs: between(6000, 15000),
      walking: false,
      look: { x: 0, y: 0.4 },
      rotation: 0,
      facing: 1,
    };
  }

  function peek(ctx: MotionContext): MotionStep {
    const kinds: PeekKind[] = isNarrow(ctx)
      ? ['bottom']
      : ['left', 'right', 'bottom', 'bottomLeft', 'bottomRight'];
    const kind = pick(kinds);
    const to = peekPosition(kind, ctx, random());
    const base = {
      kind: 'peek' as const,
      to,
      durationMs: between(900, 1400),
      holdMs: between(4000, 8000),
      walking: false,
    };
    switch (kind) {
      case 'left':
        return { ...base, rotation: 0.3, look: { x: 0.8, y: 0 }, facing: 1, edge: 'left' };
      case 'right':
        return { ...base, rotation: -0.3, look: { x: -0.8, y: 0 }, facing: -1, edge: 'right' };
      case 'bottom':
        return { ...base, rotation: 0, look: { x: 0, y: -0.5 }, facing: 1, edge: 'bottom' };
      case 'bottomLeft':
        return { ...base, rotation: 0.25, look: { x: 0.5, y: -0.5 }, facing: 1, edge: 'bottom' };
      case 'bottomRight':
        return { ...base, rotation: -0.25, look: { x: -0.5, y: -0.5 }, facing: -1, edge: 'bottom' };
    }
  }

  /** choose the next step (everything after the first `enter`) */
  function choose(ctx: MotionContext): MotionStep {
    // Pin mode: never move. Expressions and messages still happen.
    if (ctx.pinned) return sit(ctx, between(15000, 30000), glance());

    if (ctx.talking) return sit(ctx, between(2000, 3000), { x: 0, y: 0.15 });

    const calm = startedAt !== null && ctx.now - startedAt < wanderAfterMs;
    const mayMove = ctx.wanderEnabled && !calm && !ctx.userBusy && ctx.mood !== 'sleepy';

    // Coming back from a peek: walk back into view (even if busy; a peek is short).
    if (lastKind === 'peek') return returnToFloor(ctx);

    // Dropped somewhere off the floor: sit there for now; float down once moving is allowed.
    if (!isOnFloor(ctx.current, ctx)) {
      return mayMove ? floatDown(ctx) : sit(ctx, between(15000, 30000), glance());
    }

    if (ctx.mood === 'sleepy') return sit(ctx, between(30000, 60000), glance());
    if (!mayMove) return sit(ctx, between(12000, 30000), glance());

    // Weights: [sit, wander, peek]. Worried / broke SuJu moves less and doesn't play.
    const worried = ctx.mood === 'worried' || ctx.mood === 'broke';
    const [wSit, wWander, wPeek] = worried ? [75, 25, 0] : [60, 28, 12];
    const r = random() * (wSit + wWander + wPeek);
    if (r >= wSit + wWander) return peek(ctx);
    if (r >= wSit) {
      const step = wander(ctx);
      if (step) return step;
    }
    return sit(ctx, between(15000, 45000), glance());
  }

  return {
    next(ctx: MotionContext): MotionStep {
      let step: MotionStep;
      if (startedAt === null) {
        startedAt = ctx.now;
        // Pinned: appear right where she was pinned (no glide). Otherwise glide in.
        step = ctx.pinned ? { ...sit(ctx, between(15000, 30000), glance()), kind: 'enter' } : enter(ctx);
      } else {
        step = choose(ctx);
      }
      lastKind = step.kind;
      return step;
    },
    restart(): void {
      startedAt = null;
      lastKind = null;
    },
  };
}
