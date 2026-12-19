// Build SuJu desktop into dist/ with esbuild.
//
//   dist/main.js            the main process (Node.js)
//   dist/preload.js         the bridge (runs in the sandbox, so it must be one file)
//   dist/renderer/          the web page: index.html, styles.css, renderer.js,
//                           rive.wasm + rive_fallback.wasm (our own copies, no CDN),
//                           assets/suju_rive.riv
//   dist/tray/              menu-bar / tray icons
//
// Usage: node scripts/build.mjs
import { build } from 'esbuild';
import { cp, mkdir, rm } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const dist = path.join(root, 'dist');
const rive = path.join(root, 'node_modules', '@rive-app', 'webgl2');

await rm(dist, { recursive: true, force: true });
await mkdir(path.join(dist, 'renderer', 'assets'), { recursive: true });

const common = { bundle: true, sourcemap: true, logLevel: 'info', legalComments: 'none' };

await Promise.all([
  // Electron 45 ships Node.js 24 and Chromium 156.
  build({
    ...common,
    entryPoints: [path.join(root, 'src/main/main.ts')],
    outfile: path.join(dist, 'main.js'),
    platform: 'node',
    format: 'cjs',
    target: 'node24',
    external: ['electron'],
  }),
  build({
    ...common,
    entryPoints: [path.join(root, 'src/preload/preload.ts')],
    outfile: path.join(dist, 'preload.js'),
    platform: 'node',
    format: 'cjs',
    target: 'chrome156',
    external: ['electron'],
  }),
  build({
    ...common,
    entryPoints: [path.join(root, 'src/renderer/main.ts')],
    outfile: path.join(dist, 'renderer', 'renderer.js'),
    platform: 'browser',
    format: 'iife',
    target: 'chrome156',
  }),
]);

// Static files.
const copies = [
  ['src/renderer/index.html', 'renderer/index.html'],
  ['src/renderer/styles.css', 'renderer/styles.css'],
  ['assets/suju_rive.riv', 'renderer/assets/suju_rive.riv'],
  ['assets/tray', 'tray'],
];
for (const [from, to] of copies) {
  await cp(path.join(root, from), path.join(dist, to), { recursive: true });
}
// The Rive runtime's WebAssembly must match the installed package version exactly.
await cp(path.join(rive, 'rive.wasm'), path.join(dist, 'renderer', 'rive.wasm'));
await cp(path.join(rive, 'rive_fallback.wasm'), path.join(dist, 'renderer', 'rive_fallback.wasm'));

console.log('SuJu built into dist/');
