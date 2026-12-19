/**
 * SujuRive: draws SuJu with the Rive web runtime (WebGL2) and pushes our
 * values into her view model. This is the desktop version of the phone's
 * mobile/src/components/SujuPet.tsx, using the same view-model names.
 *
 * Flow:
 *   1. tell Rive to load its WebAssembly from our own files (no internet / CDN)
 *   2. load suju_rive.riv, artboard "SuJu", state machine "SuJu Brain"
 *   3. take the "SuJu" view model's "Default" instance and bind it
 *   4. setters (setMood, setLook, …) write into that instance; values set
 *      before loading finishes are remembered and applied on load
 */
import {
  Alignment,
  Fit,
  Layout,
  Rive,
  RuntimeLoader,
  type ViewModelInstance,
} from '@rive-app/webgl2';
import { argbToNumber, type PetColors } from '../shared/coats';
import { RIVE, type Mood, type PetAction, type Point } from '../shared/brain/types';

const P = RIVE.props;

// Step 1: our copies of the runtime's WebAssembly, served from suju://app/.
// Without this, Rive would download them from a CDN on the internet.
RuntimeLoader.setWasmUrl(new URL('rive.wasm', document.baseURI).href);
RuntimeLoader.setWasmFallbackUrl(new URL('rive_fallback.wasm', document.baseURI).href);

/** The values we keep in sync with Rive. */
interface PetState {
  mood: Mood;
  look: Point;
  walking: boolean;
  dragged: boolean;
  visible: boolean;
  colors: PetColors | null;
}

export class SujuRive {
  private rive: Rive | null = null;
  private vmi: ViewModelInstance | null = null;
  private readonly state: PetState = {
    mood: 'happy',
    look: { x: 0, y: 0 },
    walking: false,
    dragged: false,
    visible: true,
    colors: null,
  };
  /** problems found while loading (shown in the smoke test, logged otherwise) */
  readonly errors: string[] = [];
  /** the exact text Rive uses for each mood in its enum (filled on load) */
  private moodValues: string[] = [];
  /** which view-model instance we bound ("Default", or "(default)" if found another way) */
  boundInstance: string | null = null;

  constructor(private readonly canvas: HTMLCanvasElement, private readonly src: string) {}

  /** Load the file. Resolves when SuJu is ready (or rejects if loading failed). */
  load(): Promise<void> {
    return new Promise((resolve, reject) => {
      const rive = new Rive({
        src: this.src,
        canvas: this.canvas,
        artboard: RIVE.artboard,
        stateMachine: RIVE.stateMachine,
        autoplay: true,
        autoBind: false, // we bind the instance ourselves (step 3)
        enableRiveAssetCDN: false, // never reach out to the internet
        layout: new Layout({ fit: Fit.Contain, alignment: Alignment.Center }),
        onLoad: () => {
          try {
            this.bind(rive);
            resolve();
          } catch (error) {
            reject(error instanceof Error ? error : new Error(String(error)));
          }
        },
        onLoadError: (event) => {
          const message = `Rive could not load ${this.src}: ${String(event.data ?? 'unknown error')}`;
          this.errors.push(message);
          reject(new Error(message));
        },
      });
      this.rive = rive;
    });
  }

  /** Step 3: bind the view model instance and push every value we know. */
  private bind(rive: Rive): void {
    rive.resizeDrawingSurfaceToCanvas();
    const vm = rive.viewModelByName(RIVE.viewModel);
    if (!vm) throw new Error(`View model "${RIVE.viewModel}" not found in the .riv file`);
    const named = vm.instanceByName(RIVE.instance);
    const vmi = named ?? vm.defaultInstance();
    if (!vmi) throw new Error(`View model "${RIVE.viewModel}" has no instance to bind`);
    this.boundInstance = named ? RIVE.instance : '(default)';
    rive.bindViewModelInstance(vmi);
    this.vmi = vmi;
    this.moodValues = vmi.enum(P.mood)?.values ?? [];
    this.applyAll();
  }

  get loaded(): boolean {
    return this.vmi !== null;
  }

  get instance(): ViewModelInstance | null {
    return this.vmi;
  }

  get runtime(): Rive | null {
    return this.rive;
  }

  /** The mood words the file accepts (for the smoke test). */
  get moods(): string[] {
    return [...this.moodValues];
  }

  // ───────────── setters (safe to call any time) ─────────────

  setMood(mood: Mood): void {
    this.state.mood = mood;
    this.applyMood();
  }

  setLook(look: Point): void {
    this.state.look = { x: clampLook(look.x), y: clampLook(look.y) };
    const vmi = this.vmi;
    if (!vmi) return;
    const x = vmi.number(P.lookX);
    const y = vmi.number(P.lookY);
    if (x) x.value = this.state.look.x;
    if (y) y.value = this.state.look.y;
  }

  setWalking(on: boolean): void {
    if (this.state.walking === on) return;
    this.state.walking = on;
    this.setBool(P.walking, on);
  }

  setDragged(on: boolean): void {
    if (this.state.dragged === on) return;
    this.state.dragged = on;
    this.setBool(P.dragged, on);
  }

  /** false plays "wave bye + poof"; true plays the ghost-style appear */
  setVisible(on: boolean): void {
    this.state.visible = on;
    this.setBool(P.visible, on);
  }

  setColors(colors: PetColors): void {
    this.state.colors = colors;
    this.applyColors();
  }

  /** Fire a one-off action (hop, wave or talk). Ignored until loaded. */
  fire(action: PetAction): void {
    this.vmi?.trigger(P[action])?.trigger();
  }

  /** Call after changing the canvas size, so the drawing stays sharp. */
  resize(): void {
    this.rive?.resizeDrawingSurfaceToCanvas();
  }

  dispose(): void {
    this.rive?.cleanup();
    this.rive = null;
    this.vmi = null;
  }

  // ───────────── internals ─────────────

  private setBool(name: string, value: boolean): void {
    const prop = this.vmi?.boolean(name);
    if (prop) prop.value = value;
  }

  private applyMood(): void {
    const prop = this.vmi?.enum(P.mood);
    if (!prop) return;
    // Match "happy" with whatever the file uses ("happy" or "Happy").
    const wanted = this.state.mood.toLowerCase();
    const match = this.moodValues.find((v) => v.toLowerCase() === wanted);
    if (match !== undefined) prop.value = match;
  }

  private applyColors(): void {
    const c = this.state.colors;
    const vmi = this.vmi;
    if (!c || !vmi) return;
    const fur = vmi.color(P.furColor);
    const shade = vmi.color(P.furShade);
    const eye = vmi.color(P.eyeColor);
    if (fur) fur.value = argbToNumber(c.furColor);
    if (shade) shade.value = argbToNumber(c.furShade);
    if (eye) eye.value = argbToNumber(c.eyeColor);
  }

  private applyAll(): void {
    this.applyMood();
    this.setLook(this.state.look);
    this.setBool(P.walking, this.state.walking);
    this.setBool(P.dragged, this.state.dragged);
    this.setBool(P.visible, this.state.visible);
    this.applyColors();
  }

  /** For the smoke test: which of our property names exist in the file? */
  checkProperties(): { found: string[]; missing: string[] } {
    const vmi = this.vmi;
    const found: string[] = [];
    const missing: string[] = [];
    if (!vmi) return { found, missing: Object.values(P) };
    const checks: [string, unknown][] = [
      [P.mood, vmi.enum(P.mood)],
      [P.lookX, vmi.number(P.lookX)],
      [P.lookY, vmi.number(P.lookY)],
      [P.walking, vmi.boolean(P.walking)],
      [P.dragged, vmi.boolean(P.dragged)],
      [P.visible, vmi.boolean(P.visible)],
      [P.furColor, vmi.color(P.furColor)],
      [P.furShade, vmi.color(P.furShade)],
      [P.eyeColor, vmi.color(P.eyeColor)],
      [P.hop, vmi.trigger(P.hop)],
      [P.wave, vmi.trigger(P.wave)],
      [P.talk, vmi.trigger(P.talk)],
    ];
    for (const [name, prop] of checks) (prop ? found : missing).push(name);
    return { found, missing };
  }
}

/** Keep look values inside Rive's expected -1..1 range. */
function clampLook(v: number): number {
  if (!Number.isFinite(v)) return 0;
  return Math.max(-1, Math.min(1, v));
}
