/**
 * How the two halves of the Electron app talk to each other.
 *
 *   main process   = the "back office" (Node.js): window, tray icon, settings file, spending data
 *   renderer       = the web page inside the window: Rive SuJu, speech bubbles, cost panel, brain
 *   preload        = a tiny bridge that hands the renderer ONLY the functions listed in SujuBridge
 *
 * Think of it like Flask routes: each channel name below is a "route", and
 * the payload types say what JSON goes in and out.
 */
import type { Point } from './brain/types';
import type { DesktopSettings } from './settings';
import type { SpendState, SpendUpdate } from './spend';

/** Channel names (one place, so main and preload can't drift apart). */
export const CH = {
  // renderer → main (invoke = ask and wait for an answer)
  ready: 'suju:ready',
  // renderer → main (send = fire and forget)
  setClickThrough: 'suju:set-click-through',
  updateSettings: 'suju:update-settings',
  petStatus: 'suju:pet-status',
  leaveDone: 'suju:leave-done',
  dropOnScreen: 'suju:drop-on-screen',
  smokeReport: 'suju:smoke-report',
  // main → renderer
  stage: 'suju:stage',
  settings: 'suju:settings',
  spend: 'suju:spend',
  idle: 'suju:idle',
  command: 'suju:command',
} as const;

/** The area SuJu lives in: the work area of one display. */
export interface StageInfo {
  displayId: number;
  /** size of the stage window in CSS pixels */
  width: number;
  height: number;
  /** where the stage's top-left corner is on the whole desktop (screen coordinates) */
  screenX: number;
  screenY: number;
  /** after moving to another display: put SuJu's box here (stage coordinates) */
  placeAt?: Point;
}

/** Everything the renderer needs when it starts. */
export interface InitPayload {
  settings: DesktopSettings;
  stage: StageInfo;
  spend: SpendState;
  platform: string;
  /** true only for `npm run smoke` (checks Rive loads, then quits) */
  smokeTest: boolean;
}

/** Orders from the tray menu. */
export type PetCommand = 'show' | 'hide' | 'quit' | 'hop' | 'wave';

/** What the renderer tells main about SuJu (for the tray menu label). */
export interface PetStatus {
  mood: string;
  visible: boolean;
}

/** Result of the hidden Rive check (`npm run smoke`). */
export interface SmokeReport {
  ok: boolean;
  riveLoaded: boolean;
  artboard: string | null;
  stateMachines: string[];
  viewModel: string | null;
  instance: string | null;
  propertiesFound: string[];
  propertiesMissing: string[];
  moodValues: string[];
  /** the mood read back from Rive after setting it to 'worried' and letting it advance */
  moodReadBack: string | null;
  errors: string[];
}

/**
 * The ONLY functions the web page can call (exposed as `window.suju` by the preload).
 * No file system, no Node.js, no network: just these.
 */
export interface SujuBridge {
  /** ask main for the starting state */
  ready(): Promise<InitPayload>;
  /** true = clicks go through to the apps underneath; false = SuJu catches the mouse */
  setClickThrough(through: boolean): void;
  /** change some settings (main validates and saves them, then broadcasts the result) */
  updateSettings(patch: Partial<DesktopSettings>): void;
  /** tell main SuJu's mood (shown in the tray menu) */
  petStatus(status: PetStatus): void;
  /** SuJu finished waving bye and poofed (main may now hide the window / quit) */
  leaveDone(): void;
  /** SuJu was dropped at this desktop point, outside the stage (maybe on another display) */
  dropOnScreen(screenPoint: Point): void;
  /** smoke test only */
  smokeReport(report: SmokeReport): void;

  onStage(listener: (stage: StageInfo) => void): void;
  onSettings(listener: (settings: DesktopSettings) => void): void;
  onSpend(listener: (update: SpendUpdate, state: SpendState) => void): void;
  /** operating-system idle time (no keyboard/mouse anywhere), sent every few seconds */
  onIdle(listener: (userIdleMs: number) => void): void;
  onCommand(listener: (command: PetCommand) => void): void;
}
