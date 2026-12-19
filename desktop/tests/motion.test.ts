import { describe, expect, it } from 'vitest';
import {
  clampToStage,
  createMotionPlanner,
  DEFAULT_WANDER_AFTER_MS,
  floorXRange,
  floorY,
  isOnFloor,
} from '../src/shared/brain/motion';
import type { MotionContext, MotionPlanner, MotionStep } from '../src/shared/brain/types';
import { MIN, seeded } from './helpers';

const SCREEN = { width: 1440, height: 870 };
const PET = { width: 150, height: 150 };
const T0 = 1_000_000;

function ctx(patch: Partial<MotionContext> = {}): MotionContext {
  return {
    now: T0,
    screen: SCREEN,
    pet: PET,
    current: { x: 600, y: floorY({ screen: SCREEN, pet: PET }) },
    mood: 'happy',
    talking: false,
    pinned: false,
    wanderEnabled: true,
    userBusy: false,
    cursor: null,
    ...patch,
  };
}

/** Run the planner for a while, feeding each step's target back in as the new position. */
function run(planner: MotionPlanner, start: MotionContext, steps: number, timeStep = 30_000): MotionStep[] {
  const out: MotionStep[] = [];
  let c = start;
  for (let i = 0; i < steps; i += 1) {
    const step = planner.next(c);
    out.push(step);
    c = { ...c, now: c.now + timeStep, current: step.to };
  }
  return out;
}

describe('switch on (Architecture §4.5)', () => {
  it('glides in from off-stage to a spot on the floor', () => {
    for (let seed = 1; seed <= 20; seed += 1) {
      const step = createMotionPlanner({ random: seeded(seed) }).next(ctx());
      expect(step.kind).toBe('enter');
      expect(step.from).toBeDefined();
      const f = step.from!;
      const offStage = f.x <= -PET.width || f.x >= SCREEN.width || f.y <= -PET.height || f.y >= SCREEN.height;
      expect(offStage).toBe(true);
      expect(isOnFloor(step.to, ctx())).toBe(true);
    }
  });

  it('uses many different edges and corners', () => {
    const edges = new Set<string>();
    for (let seed = 1; seed <= 40; seed += 1) {
      const step = createMotionPlanner({ random: seeded(seed) }).next(ctx());
      edges.add(`${Math.sign(step.from!.x)}:${Math.sign(step.from!.y - SCREEN.height / 2)}`);
    }
    expect(edges.size).toBeGreaterThanOrEqual(4);
  });

  it('when pinned, appears right where she was pinned', () => {
    const pinnedAt = { x: 300, y: 200 };
    const step = createMotionPlanner({ random: seeded(1) }).next(ctx({ pinned: true, current: pinnedAt }));
    expect(step.kind).toBe('enter');
    expect(step.from).toBeUndefined();
    expect(step.to).toEqual(pinnedAt);
  });
});

describe('the first 10 minutes', () => {
  it('only sits near where she appeared', () => {
    const planner = createMotionPlanner({ random: seeded(2) });
    const steps = run(planner, ctx(), 15, 30_000); // 7.5 minutes
    for (const step of steps.slice(1)) expect(step.kind).toBe('sit');
  });

  it('starts wandering and peeking after 10 minutes', () => {
    const planner = createMotionPlanner({ random: seeded(3) });
    planner.next(ctx());
    const later = run(planner, ctx({ now: T0 + DEFAULT_WANDER_AFTER_MS }), 80, 30_000);
    const kinds = new Set(later.map((s) => s.kind));
    expect(kinds.has('wander')).toBe(true);
    expect(kinds.has('peek')).toBe(true);
  });
});

describe('after the calm period', () => {
  function warm(seed: number): MotionPlanner {
    const planner = createMotionPlanner({ random: seeded(seed) });
    planner.next(ctx());
    return planner;
  }
  const afterCalm = (patch: Partial<MotionContext> = {}) => ctx({ now: T0 + DEFAULT_WANDER_AFTER_MS + MIN, ...patch });

  it('wanders stay on the floor, inside the screen', () => {
    const steps = run(warm(4), afterCalm(), 200);
    const { min, max } = floorXRange(ctx());
    for (const step of steps.filter((s) => s.kind === 'wander')) {
      expect(step.to.x).toBeGreaterThanOrEqual(min - 1e-6);
      expect(step.to.x).toBeLessThanOrEqual(max + 1e-6);
      expect(step.to.y).toBeCloseTo(floorY(ctx()));
    }
  });

  it('walks back into view after every peek', () => {
    const steps = run(warm(5), afterCalm(), 200);
    steps.forEach((step, i) => {
      if (step.kind === 'peek' && i + 1 < steps.length) {
        expect(steps[i + 1].kind).toBe('wander');
        expect(isOnFloor(steps[i + 1].to, ctx())).toBe(true);
      }
    });
  });

  it('pin mode never moves', () => {
    const steps = run(warm(6), afterCalm({ pinned: true }), 50);
    for (const step of steps) {
      expect(step.kind).toBe('sit');
      expect(step.to).toEqual(afterCalm().current);
    }
  });

  it('does not start walking while you are busy, or when wandering is off', () => {
    for (const patch of [{ userBusy: true }, { wanderEnabled: false }]) {
      const steps = run(warm(7), afterCalm(patch), 40);
      for (const step of steps) expect(step.kind).toBe('sit');
    }
  });

  it('a worried SuJu does not play peekaboo', () => {
    const steps = run(warm(8), afterCalm({ mood: 'worried' }), 150);
    expect(steps.some((s) => s.kind === 'peek')).toBe(false);
  });

  it('dropped in mid-air: floats straight down once moving is allowed', () => {
    const air = { x: 500, y: 200 };
    const planner = warm(9);
    // during the calm period she just sits up there
    expect(planner.next(ctx({ now: T0 + MIN, current: air })).kind).toBe('sit');
    const step = planner.next(afterCalm({ current: air }));
    expect(step.kind).toBe('wander');
    expect(step.walking).toBe(false);
    expect(step.to.x).toBeCloseTo(air.x);
    expect(isOnFloor(step.to, ctx())).toBe(true);
  });

  it("doesn't pick a wander spot right under the mouse pointer", () => {
    const cursor = { x: 300, y: SCREEN.height - 40 };
    const steps = run(warm(10), afterCalm({ cursor }), 300);
    // (the short walk back after a peek is allowed to pass the pointer)
    const wanders = steps.filter((s, i) => s.kind === 'wander' && s.walking && steps[i - 1]?.kind !== 'peek');
    expect(wanders.length).toBeGreaterThan(10);
    for (const step of wanders) {
      const centre = step.to.x + PET.width / 2;
      expect(Math.abs(centre - cursor.x)).toBeGreaterThanOrEqual(PET.width * 1.5);
    }
  });

  it('restart() makes the next step an entrance again', () => {
    const planner = warm(11);
    planner.restart();
    expect(planner.next(afterCalm()).kind).toBe('enter');
  });
});

describe('clampToStage', () => {
  it('keeps the body on screen', () => {
    const geo = { screen: SCREEN, pet: PET };
    const { min, max } = floorXRange(geo);
    expect(clampToStage({ x: -999, y: -999 }, geo).x).toBe(min);
    expect(clampToStage({ x: 99_999, y: 99_999 }, geo)).toEqual({ x: max, y: floorY(geo) });
    expect(clampToStage({ x: 500, y: 300 }, geo)).toEqual({ x: 500, y: 300 });
  });
});
