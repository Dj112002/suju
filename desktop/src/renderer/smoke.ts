/**
 * The hidden self-check behind `npm run smoke`.
 *
 * The app starts with an invisible, off-screen window, loads SuJu's .riv file
 * with the real Rive runtime, checks every name in our contract
 * (Architecture §4.2) exists, tries the setters, and reports back. Then the
 * app quits. Nothing is ever shown on screen.
 */
import { resolveColors } from '../shared/coats';
import { MOODS } from '../shared/brain/types';
import type { SmokeReport, SujuBridge } from '../shared/ipc';
import { SujuRive } from './sujuRive';

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

export async function runSmokeTest(api: SujuBridge, canvas: HTMLCanvasElement, rivUrl: string): Promise<void> {
  canvas.style.width = '150px'; // a fixed size for the check
  canvas.style.height = '150px';
  const rive = new SujuRive(canvas, rivUrl);
  const errors: string[] = [];
  try {
    await Promise.race([
      rive.load(),
      sleep(20_000).then(() => {
        throw new Error('Rive did not finish loading within 20 s');
      }),
    ]);
  } catch (error) {
    errors.push(error instanceof Error ? error.message : String(error));
  }

  const runtime = rive.runtime;
  const props = rive.checkProperties();
  let moodReadBack: string | null = null;
  if (rive.loaded) {
    // Try every kind of setter once.
    rive.setMood('worried');
    rive.setLook({ x: 0.5, y: -0.2 });
    rive.setWalking(true);
    rive.setColors(resolveColors('light_pink', 'emerald'));
    rive.fire('hop');
    rive.fire('wave');
    rive.fire('talk');
    await sleep(600); // let the state machine advance a few frames
    moodReadBack = rive.instance?.enum('mood')?.value ?? null;
  }

  const moodValues = rive.moods;
  const allMoods = MOODS.every((m) => moodValues.some((v) => v.toLowerCase() === m));
  const report: SmokeReport = {
    ok: rive.loaded && props.missing.length === 0 && allMoods && errors.length === 0,
    riveLoaded: rive.loaded,
    artboard: runtime?.activeArtboard ?? null,
    stateMachines: runtime?.stateMachineNames ?? [],
    viewModel: rive.instance?.viewModelName ?? null,
    instance: rive.boundInstance,
    propertiesFound: props.found,
    propertiesMissing: props.missing,
    moodValues,
    moodReadBack,
    errors: [...errors, ...rive.errors.filter((e) => !errors.includes(e))],
  };
  if (!allMoods) report.errors.push(`mood enum is missing some of: ${MOODS.join(', ')}`);
  api.smokeReport(report);
}
