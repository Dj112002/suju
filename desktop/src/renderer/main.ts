/**
 * SuJu desktop: the WEB PAGE (renderer). This is where SuJu lives.
 *
 * Every frame (about 60 times a second) it:
 *   - moves SuJu along her current motion step (from the motion planner)
 *   - points her eyes at the mouse when it is near
 *   - decides whether the mouse is over SuJu (catch it) or not (let clicks through)
 *   - keeps the speech bubble and the cost panel next to her
 *
 * Every second it asks the message brain for her mood and maybe a line to say.
 *
 * It can only talk to the outside world through `window.suju` (see src/preload).
 */
import { CATALOGUE } from '../shared/brain/catalogue';
import { CLICK_SLOP, isClick, isNearPet, lookAt, pickDropLine, SHAKE_SPEED, swingAngle } from '../shared/brain/carry';
import {
  createDesktopBrain,
  dropMessage,
  toMessage,
  type DesktopBrainInput,
  type PetMessage,
} from '../shared/brain/messages';
import { clampToStage, createMotionPlanner, floorY } from '../shared/brain/motion';
import { tweenAt, type Tween } from '../shared/brain/tween';
import { RIVE_TIMING, type Mood, type MotionStep, type Point } from '../shared/brain/types';
import type { InitPayload, PetCommand, StageInfo, SujuBridge } from '../shared/ipc';
import { contains, petHitRect } from '../shared/layout';
import { petColors, type DesktopSettings } from '../shared/settings';
import { trustedState, type SpendState, type SpendUpdate, type UsageEvent } from '../shared/spend';
import { handOver, speechTarget } from '../shared/speech';
import { Bubble } from './bubble';
import { Panel } from './panel';
import { runSmokeTest } from './smoke';
import { SujuRive } from './sujuRive';

declare global {
  interface Window {
    /** the bridge from src/preload/preload.ts */
    suju: SujuBridge;
  }
}

const RIV_URL = 'assets/suju_rive.riv';
/** hover this long over SuJu before the cost panel opens */
const HOVER_OPEN_MS = 300;
/** the panel closes this long after the mouse leaves SuJu and the panel */
const HOVER_CLOSE_MS = 500;
/** she waves at most this often when you hover */
const WAVE_GAP_MS = 20_000;
/** "busy" = keyboard or mouse used within this time (then she doesn't start walking) */
const BUSY_MS = 4000;

function byId<T extends HTMLElement>(id: string): T {
  const node = document.getElementById(id);
  if (!node) throw new Error(`#${id} missing from index.html`);
  return node as T;
}

class PetApp {
  private readonly api: SujuBridge;
  private settings: DesktopSettings;
  private stage: StageInfo;
  private spend: SpendState;

  // pieces
  private readonly petEl = byId<HTMLDivElement>('pet');
  private readonly canvas = byId<HTMLCanvasElement>('suju-canvas');
  private readonly rive = new SujuRive(this.canvas, RIV_URL);
  private readonly bubble = new Bubble(byId('bubble'));
  private readonly panel: Panel;
  private readonly planner = createMotionPlanner();
  private readonly brain = createDesktopBrain();

  // where SuJu is
  private pos: Point = { x: 0, y: 0 };
  private rotation = 0;
  private facing: 1 | -1 = 1;
  private tween: Tween | null = null;
  private step: MotionStep | null = null;
  /** performance.now() time when the current hold ends */
  private holdUntil = 0;

  // how she feels
  private mood: Mood = 'happy';
  private visible = true;
  private leaving = false;
  /** false until Rive has loaded and its free-plan splash is over */
  private ready = false;

  // the mouse
  private pointer: Point | null = null;
  private clickThrough = true;
  private hoverSince: number | null = null;
  private outsideSince: number | null = null;
  private lastWaveAt = 0;
  private press: { start: Point; startAt: number; grab: Point } | null = null;
  private dragging = false;
  private lastMove: { p: Point; t: number } | null = null;
  private vx = 0;
  private maxSpeed = 0;
  private lastDropLine: string | null = null;

  // brain inputs
  private lastInteractionAt = 0;
  private sessionStartedAt = Date.now();
  private userIdleMs = 0;
  private pendingEvents: UsageEvent[] = [];
  private creditsAdded = false;

  constructor(api: SujuBridge, init: InitPayload) {
    this.api = api;
    this.settings = init.settings;
    this.stage = init.stage;
    this.spend = init.spend;
    this.panel = new Panel(byId('panel'), () => this.api.updateSettings({ pinned: !this.settings.pinned }));
  }

  start(): void {
    this.applySize();
    this.rive.setColors(petColors(this.settings));
    this.rive.setVisible(false); // hidden until the first 'enter' step makes her appear
    this.rive
      .load()
      .then(() =>
        // Wait out the free-plan "RIVE" splash, then show the canvas and let her glide in.
        setTimeout(() => {
          this.ready = true;
          this.canvas.classList.add('ready');
        }, RIVE_TIMING.splashMs),
      )
      .catch((error: unknown) => console.error('[SuJu] Rive failed to load:', error));

    // Start where she was pinned (if on this display), otherwise on the floor.
    const pin = this.settings.pinnedAt;
    const size = this.size;
    if (this.settings.pinned && pin && pin.displayId === this.stage.displayId) {
      this.pos = clampToStage(pin, this.geo());
    } else {
      this.pos = { x: (this.stage.width - size) / 2, y: floorY(this.geo()) };
    }

    this.api.onSpend((update, state) => this.onSpend(update, state));
    this.api.onSettings((settings) => this.onSettings(settings));
    this.api.onStage((stage) => this.onStage(stage));
    this.api.onIdle((ms) => (this.userIdleMs = ms));
    this.api.onCommand((command) => this.onCommand(command));
    this.listenToMouse();

    requestAnimationFrame((t) => this.frame(t));
    setInterval(() => this.brainTick(), 1000);
  }

  // ───────────────────────────── helpers ─────────────────────────────

  private get size(): number {
    return this.settings.petSize;
  }

  private geo() {
    return { screen: { width: this.stage.width, height: this.stage.height }, pet: { width: this.size, height: this.size } };
  }

  private applySize(): void {
    const px = `${this.size}px`;
    this.petEl.style.width = px;
    this.petEl.style.height = px;
    this.canvas.style.width = px;
    this.canvas.style.height = px;
    this.rive.resize();
  }

  private brainInput(): DesktopBrainInput {
    // Normal mode = just a companion: the brain never sees money (no spend moods or lines).
    const developer = this.settings.mode === 'developer';
    return {
      now: Date.now(),
      settings: this.settings,
      spend: developer ? trustedState(this.spend) : null, // no stale numbers when unreachable
      newEvents: developer ? this.pendingEvents : [],
      creditsAdded: developer && this.creditsAdded,
      userIdleMs: this.userIdleMs,
      lastInteractionAt: this.lastInteractionAt,
      sessionStartedAt: this.sessionStartedAt,
    };
  }

  // ───────────────────────────── every frame ─────────────────────────────

  private frame(now: number): void {
    requestAnimationFrame((t) => this.frame(t));

    if (this.tween) {
      const r = tweenAt(this.tween, now);
      this.pos = r.pos;
      this.rotation = r.rotation;
      if (r.done) {
        this.tween = null;
        this.rive.setWalking(false);
        this.holdUntil = now + (this.step?.holdMs ?? 3000);
      }
    } else if (this.ready && this.visible && !this.leaving && !this.dragging && now >= this.holdUntil) {
      this.nextStep(now);
    }

    this.rive.setLook(this.currentLook());
    this.updateHover(now);
    this.render();
  }

  /** Ask the planner where to go next and start moving there. */
  private nextStep(now: number): void {
    const step = this.planner.next({
      now: Date.now(),
      ...this.geo(),
      current: this.pos,
      mood: this.mood,
      talking: this.bubble.isVisible || this.panel.isTalking,
      pinned: this.settings.pinned,
      wanderEnabled: this.settings.wander,
      userBusy: this.userIdleMs < BUSY_MS,
      cursor: this.pointer,
    });
    this.step = step;
    // Turn around only when moving; sitting keeps the way she faces (no sudden flips).
    if (step.kind !== 'sit') this.facing = step.facing;
    if (step.from) this.pos = { ...step.from };
    if (step.kind === 'enter') {
      this.rive.setVisible(true); // the ghost-style appear
      this.sessionStartedAt = Date.now();
    }
    this.tween = {
      from: { ...this.pos },
      to: step.to,
      fromRotation: this.rotation,
      toRotation: step.rotation,
      startAt: now,
      durationMs: step.durationMs,
      steady: step.walking,
    };
    this.rive.setWalking(step.walking && step.durationMs > 0);
  }

  private currentLook(): Point {
    if (this.dragging) return { x: Math.max(-1, Math.min(1, this.vx * 0.6)), y: 0.3 };
    if (this.pointer && isNearPet(this.pointer, this.pos, this.size)) {
      return lookAt(this.pointer, this.pos, this.size);
    }
    return this.step?.look ?? { x: 0, y: 0 };
  }

  private render(): void {
    const { x, y } = this.pos;
    this.petEl.style.transform = `translate(${x.toFixed(1)}px, ${y.toFixed(1)}px) rotate(${this.rotation.toFixed(3)}rad)`;
    this.canvas.style.transform = this.facing === -1 ? 'scaleX(-1)' : '';
    const stageSize = { width: this.stage.width, height: this.stage.height };
    this.bubble.follow(this.pos, this.size, stageSize);
    this.panel.follow(this.pos, this.size, stageSize);
  }

  // ───────────────────────────── the mouse ─────────────────────────────

  private listenToMouse(): void {
    // Mouse moves arrive even while clicks pass through (Electron "forwards" them).
    window.addEventListener('mousemove', (e) => (this.pointer = { x: e.clientX, y: e.clientY }));
    document.addEventListener('mouseleave', () => (this.pointer = null));

    const root = document.documentElement;
    root.addEventListener('pointerdown', (e) => {
      if (e.button !== 0 || !this.ready || !this.visible || this.leaving) return;
      const p = { x: e.clientX, y: e.clientY };
      if (!contains(petHitRect(this.pos, this.size), p)) return; // the panel's own button handles itself
      this.press = { start: p, startAt: performance.now(), grab: { x: p.x - this.pos.x, y: p.y - this.pos.y } };
      this.lastMove = { p, t: performance.now() };
      root.setPointerCapture(e.pointerId); // keep getting moves even outside the window
      e.preventDefault();
    });

    root.addEventListener('pointermove', (e) => {
      if (!this.press) return;
      const p = { x: e.clientX, y: e.clientY };
      const moved = Math.hypot(p.x - this.press.start.x, p.y - this.press.start.y);
      if (!this.dragging && moved > CLICK_SLOP) this.startDrag();
      if (this.dragging) this.dragTo(p);
    });

    root.addEventListener('pointerup', (e) => {
      const press = this.press;
      if (!press) return;
      this.press = null;
      if (root.hasPointerCapture(e.pointerId)) root.releasePointerCapture(e.pointerId);
      if (this.dragging) this.endDrag(e, press.grab);
      else if (isClick(e.clientX - press.start.x, e.clientY - press.start.y, performance.now() - press.startAt)) {
        this.onClick();
      }
    });
  }

  /** Catch the mouse over SuJu or the panel; let it through everywhere else. Open/close the panel. */
  private updateHover(now: number): void {
    const p = this.pointer;
    const overPet = !!p && this.ready && this.visible && !this.leaving && contains(petHitRect(this.pos, this.size), p);
    const overPanel = !!p && contains(this.panel.rect(), p);
    const wantMouse = overPet || overPanel || this.press !== null;
    if (wantMouse === this.clickThrough) {
      this.clickThrough = !wantMouse;
      this.api.setClickThrough(this.clickThrough);
    }

    if (overPet && !this.dragging) {
      this.hoverSince ??= now;
      if (!this.panel.isOpen && now - this.hoverSince >= HOVER_OPEN_MS) this.openPanel();
    } else if (!overPet) {
      this.hoverSince = null;
    }

    if (this.panel.isOpen) {
      if (overPet || overPanel) this.outsideSince = null;
      else {
        this.outsideSince ??= now;
        if (now - this.outsideSince >= HOVER_CLOSE_MS || this.dragging) this.panel.hide();
      }
    }
  }

  private openPanel(): void {
    this.panel.update(this.spend, this.mood, this.settings.pinned, this.settings.mode);
    this.panel.show();
    // One thing at a time: a message still in the bubble moves into the panel.
    const moved = handOver(this.bubble.current(), Date.now());
    this.bubble.hide();
    if (moved) this.panel.say(moved.text, moved.durationMs);
    this.lastInteractionAt = Date.now();
    if (Date.now() - this.lastWaveAt > WAVE_GAP_MS) {
      this.lastWaveAt = Date.now();
      this.rive.fire('wave');
    }
  }

  private onClick(): void {
    this.lastInteractionAt = Date.now();
    this.say(this.brain.onClick(this.brainInput()));
  }

  private startDrag(): void {
    this.dragging = true;
    this.tween = null;
    this.maxSpeed = 0;
    this.vx = 0;
    this.lastInteractionAt = Date.now();
    this.rive.setWalking(false);
    this.rive.setDragged(true);
    this.panel.hide();
  }

  private dragTo(p: Point): void {
    if (!this.press) return;
    const t = performance.now();
    if (this.lastMove) {
      const dt = Math.max(1, t - this.lastMove.t);
      const vx = (p.x - this.lastMove.p.x) / dt;
      const speed = Math.hypot(p.x - this.lastMove.p.x, p.y - this.lastMove.p.y) / dt;
      this.vx = this.vx * 0.7 + vx * 0.3; // smooth it a little
      this.maxSpeed = Math.max(this.maxSpeed, speed);
    }
    this.lastMove = { p, t };
    this.pos = clampToStage({ x: p.x - this.press.grab.x, y: p.y - this.press.grab.y }, this.geo());
    this.rotation = this.rotation * 0.8 + swingAngle(this.vx) * 0.2;
  }

  /** "Drop where released" (Architecture §4.5). */
  private endDrag(e: PointerEvent, grab: Point): void {
    this.dragging = false;
    this.rive.setDragged(false);
    this.lastInteractionAt = Date.now();
    const now = performance.now();
    // Settle the swing back to upright.
    this.tween = { from: { ...this.pos }, to: { ...this.pos }, fromRotation: this.rotation, toRotation: 0, startAt: now, durationMs: 250, steady: false };
    this.step = { kind: 'sit', to: { ...this.pos }, durationMs: 250, holdMs: 4000, walking: false, look: { x: 0, y: 0.2 }, rotation: 0, facing: this.facing };

    const outside = e.clientX < 0 || e.clientY < 0 || e.clientX > window.innerWidth || e.clientY > window.innerHeight;
    if (outside) {
      // Maybe dropped on another monitor: main moves the stage there (box top-left in screen coordinates).
      this.api.dropOnScreen({ x: e.screenX - grab.x, y: e.screenY - grab.y });
      return;
    }
    const line = pickDropLine(Math.random, this.maxSpeed > SHAKE_SPEED, this.lastDropLine);
    this.lastDropLine = line;
    this.say(dropMessage(line));
    if (this.settings.pinned) this.savePin();
  }

  // ───────────────────────────── the brain ─────────────────────────────

  private brainTick(): void {
    // Not on screen yet (Rive still loading / splash): don't let the greeting go unheard.
    if (!this.ready) return;
    const out = this.brain.update(this.brainInput());
    this.pendingEvents = [];
    this.creditsAdded = false;
    if (out.mood !== this.mood) {
      this.mood = out.mood;
      this.rive.setMood(out.mood);
      this.api.petStatus({ mood: out.mood, visible: this.visible });
      if (this.panel.isOpen) this.panel.update(this.spend, this.mood, this.settings.pinned, this.settings.mode);
    }
    if (out.message && this.ready && this.visible && !this.leaving && !this.dragging) this.say(out.message);
  }

  /**
   * Show her message and play its actions: a hop or wave first, then the talking nod.
   * In the bubble normally; inside the panel while it's open (they'd overlap otherwise).
   */
  private say(message: PetMessage): void {
    if (speechTarget(this.panel.isOpen) === 'panel') this.panel.say(message.text, message.durationMs);
    else this.bubble.show(message.text, message.durationMs);
    const move = message.actions.find((a) => a !== 'talk');
    if (move) this.rive.fire(move);
    if (message.actions.includes('talk')) setTimeout(() => this.rive.fire('talk'), move ? 600 : 0);
  }

  // ───────────────────────────── messages from main ─────────────────────────────

  private onSpend(update: SpendUpdate, state: SpendState): void {
    this.spend = state;
    if (update.type === 'usage' && this.pendingEvents.length < 100) this.pendingEvents.push(update.event);
    if (update.type === 'credits') this.creditsAdded = true;
    if (this.panel.isOpen) this.panel.update(this.spend, this.mood, this.settings.pinned, this.settings.mode);
  }

  private onSettings(next: DesktopSettings): void {
    const before = this.settings;
    this.settings = next;
    if (JSON.stringify(petColors(before)) !== JSON.stringify(petColors(next))) {
      this.rive.setColors(petColors(next));
    }
    if (before.petSize !== next.petSize) {
      // Keep her feet where they were.
      const feetX = this.pos.x + before.petSize / 2;
      const feetY = this.pos.y + before.petSize;
      this.applySize();
      this.pos = clampToStage({ x: feetX - next.petSize / 2, y: feetY - next.petSize }, this.geo());
    }
    if (next.pinned && !before.pinned) this.savePin();
    if (next.pinned !== before.pinned || next.wander !== before.wander) {
      if (!this.tween) this.holdUntil = 0; // re-plan now
    }
    if (this.panel.isOpen) this.panel.update(this.spend, this.mood, next.pinned, next.mode);
  }

  private onStage(next: StageInfo): void {
    this.stage = next;
    this.tween = null;
    this.pos = clampToStage(next.placeAt ?? this.pos, this.geo());
    this.holdUntil = performance.now() + 3000;
    if (next.placeAt) {
      const line = pickDropLine(Math.random, false, this.lastDropLine);
      this.lastDropLine = line;
      this.say(dropMessage(line));
    }
    if (this.settings.pinned) this.savePin();
  }

  private onCommand(command: PetCommand): void {
    switch (command) {
      case 'hide':
      case 'quit':
        this.leave();
        break;
      case 'show':
        this.appear();
        break;
      case 'hop':
        this.rive.fire('hop');
        break;
      case 'wave': {
        const line = CATALOGUE.greeting.find((l) => l.id === 'greeting.hello') ?? CATALOGUE.greeting[0];
        this.say(toMessage(line, line.text));
        break;
      }
    }
  }

  /** Wave bye and poof (Rive `visible=false`), then tell main it may hide/quit. */
  private leave(): void {
    this.leaving = true;
    this.visible = false;
    this.tween = null;
    this.bubble.hide();
    this.panel.hide();
    this.rive.setWalking(false);
    this.rive.setDragged(false);
    this.rive.setVisible(false);
    this.api.petStatus({ mood: this.mood, visible: false });
    setTimeout(() => this.api.leaveDone(), RIVE_TIMING.disappearMs + 150);
  }

  /** Switch back on: glide in again from a random edge (or reappear at the pin). */
  private appear(): void {
    this.leaving = false;
    this.visible = true;
    this.planner.restart();
    this.holdUntil = 0;
    this.api.petStatus({ mood: this.mood, visible: true });
  }

  private savePin(): void {
    this.api.updateSettings({
      pinnedAt: { displayId: this.stage.displayId, x: Math.round(this.pos.x), y: Math.round(this.pos.y) },
    });
  }
}

async function boot(): Promise<void> {
  const api = window.suju;
  const init = await api.ready();
  if (init.smokeTest) {
    await runSmokeTest(api, byId<HTMLCanvasElement>('suju-canvas'), RIV_URL);
    return;
  }
  new PetApp(api, init).start();
}

void boot();
