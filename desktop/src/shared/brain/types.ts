/**
 * SHARED CONTRACT for the SuJu desktop pet.
 *
 * Adapted from mobile/src/brain/types.ts (the phone app). The Rive names and the
 * artboard geometry are copied unchanged; the parts about the phone battery are
 * replaced by desktop ideas (spending, pin mode, the mouse).
 *
 * Every module in src/shared/brain is PURE: no Electron, no DOM, no timers.
 * Time and randomness are passed in, so everything is easy to unit-test.
 */

// ───────────────────────── Rive view-model contract ─────────────────────────
// Must match art/suju_rive/suju.rml (checked with `rive inspect`):
//   artboard "SuJu", state machine "SuJu Brain", view model "SuJu", instance "Default".

export type Mood = 'happy' | 'surprised' | 'worried' | 'sleepy' | 'broke';
export const MOODS: readonly Mood[] = ['happy', 'surprised', 'worried', 'sleepy', 'broke'];

/** One-off actions (Rive triggers). */
export type PetAction = 'hop' | 'wave' | 'talk';

/** Names of things inside the .riv file. */
export const RIVE = {
  artboard: 'SuJu',
  stateMachine: 'SuJu Brain',
  viewModel: 'SuJu',
  instance: 'Default',
  props: {
    mood: 'mood', // enum: Mood
    lookX: 'lookX', // number -1..1
    lookY: 'lookY', // number -1..1
    walking: 'walking', // boolean
    dragged: 'dragged', // boolean
    visible: 'visible', // boolean (false → wave bye + poof)
    furColor: 'furColor', // colour
    furShade: 'furShade', // colour
    eyeColor: 'eyeColor', // colour
    hop: 'hop', // trigger
    wave: 'wave', // trigger
    talk: 'talk', // trigger
  },
} as const;

/** How long the Rive "appear" and "disappear" animations take (56 and 64 frames at 60 fps). */
export const RIVE_TIMING = {
  appearMs: 940,
  disappearMs: 1070,
  /**
   * The .riv exported on Rive's FREE plan starts with an opaque black "RIVE"
   * splash (watermark) for about 2–2.5 s after loading (measured with
   * `npm run smoke`). The app keeps SuJu invisible for this long, so you never
   * see a black square. Set to 0 after exporting with a paid plan.
   */
  splashMs: 3000,
} as const;

/**
 * Geometry of the 400×400 Rive artboard, as fractions of the box, so the app
 * can line SuJu up with screen edges. Feet touch y = 0.93; the body is about
 * 0.68 of the box wide; the top of the ears is at about y = 0.18.
 * (Copied from the phone app.)
 */
export const PET_BOX = {
  groundY: 0.93,
  bodyWidth: 0.68,
  earsTopY: 0.18,
} as const;

// ───────────────────────────── Geometry ─────────────────────────────

export interface Size {
  width: number;
  height: number;
}
export interface Point {
  x: number;
  y: number;
}
export interface Rect {
  x: number;
  y: number;
  width: number;
  height: number;
}

// ─────────────────────────── Motion planner ───────────────────────────

export type MotionKind =
  | 'enter' // appear (ghost-style) from a random edge or corner
  | 'peek' // partly hidden behind a screen edge, tilted, looking in
  | 'wander' // walk along the "floor" (or float down to it)
  | 'sit' // stay in place
  | 'exit'; // leave the screen

export type Edge = 'left' | 'right' | 'top' | 'bottom';

/**
 * Everything the planner needs to know to pick SuJu's next move.
 * On the desktop the "screen" is the work area of one display
 * (the screen minus the menu bar and the Dock / taskbar).
 */
export interface MotionContext {
  now: number;
  /** size of the stage (the display's work area) in CSS pixels */
  screen: Size;
  /** size of SuJu's square box in CSS pixels */
  pet: Size;
  /** where SuJu's box (top-left corner) is now */
  current: Point;
  mood: Mood;
  /** true while a speech bubble is up: prefer 'sit' */
  talking: boolean;
  /** pin mode: SuJu stays exactly where you put her */
  pinned: boolean;
  /** the user switched wandering off in the menu */
  wanderEnabled: boolean;
  /** the user typed or moved the mouse in the last few seconds: don't start walking around */
  userBusy: boolean;
  /** the mouse pointer, if it is on this display (SuJu avoids walking right under it) */
  cursor?: Point | null;
}

export interface MotionStep {
  kind: MotionKind;
  /** where the move starts; only set when SuJu should jump there first (the 'enter' glide) */
  from?: Point;
  /** target top-left of SuJu's box (may be partly off-stage for peeks) */
  to: Point;
  /** how long the move takes; 0 = jump */
  durationMs: number;
  /** how long to stay after arriving before asking for the next step */
  holdMs: number;
  /** set Rive `walking` during the move */
  walking: boolean;
  /** Rive lookX / lookY while holding (-1..1) */
  look: Point;
  /** rotation of the whole box in radians (tilt for side peeks) */
  rotation: number;
  /** 1 = normal, -1 = mirrored horizontally (face the walking direction) */
  facing: 1 | -1;
  /** which edge a peek/enter uses */
  edge?: Edge;
}

export interface MotionPlanner {
  /** called when the previous step finished (and once at start) */
  next(ctx: MotionContext): MotionStep;
  /** forget the start time, so the calm first 10 minutes begin again (after "show SuJu") */
  restart(): void;
}

export interface MotionPlannerOptions {
  random?: () => number;
  /** how long SuJu stays calm near where she appeared before wandering (default 10 min) */
  wanderAfterMs?: number;
}
