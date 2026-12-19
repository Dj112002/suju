// Package SuJu as a stand-alone app for THIS computer (e.g. out/SuJu-darwin-arm64/SuJu.app).
// Run `npm run package` (it builds first).
//
// Only dist/ and package.json go into the app: everything is already bundled,
// so no node_modules are needed at run time.
//
// The backend goes in too (Contents/Resources/suju-backend/): it is first turned into a
// stand-alone program with PyInstaller (backend/packaging/suju-backend.spec), so the app
// needs no Python. The app starts it by itself (src/main/backendProcess.ts).
import { packager } from '@electron/packager';
import { spawnSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const pkg = JSON.parse(await readFile(path.join(root, 'package.json'), 'utf8'));

// 1. Build the backend program.
const backendDir = path.resolve(root, '..', 'backend');
const pyinstaller = path.join(backendDir, '.venv', 'bin', 'pyinstaller');
if (!existsSync(pyinstaller)) {
  console.error(`Missing ${pyinstaller}.\nInstall it once: cd ../backend && .venv/bin/pip install -r requirements-build.txt`);
  process.exit(1);
}
console.log('Building the backend program (PyInstaller, about a minute)…');
const built = spawnSync(
  pyinstaller,
  ['--noconfirm', '--log-level', 'ERROR', '--distpath', 'dist', '--workpath', 'build', 'packaging/suju-backend.spec'],
  { cwd: backendDir, stdio: 'inherit' },
);
if (built.status !== 0) process.exit(built.status ?? 1);
const backendBundle = path.join(backendDir, 'dist', 'suju-backend');

// 2. Package the app with the backend inside.

const paths = await packager({
  dir: root,
  out: path.join(root, 'out'),
  overwrite: true,
  asar: true,
  name: 'SuJu',
  appBundleId: 'local.suju.desktop',
  appVersion: pkg.version,
  electronVersion: pkg.devDependencies.electron,
  icon: path.join(root, 'assets', 'icon'), // .icns on macOS (Windows would need icon.ico)
  // Keep only what the app needs at run time.
  ignore: (file) => {
    if (file === '' || file === '/package.json') return false;
    return !file.startsWith('/dist');
  },
  // macOS: a menu-bar app (no Dock icon, never steals focus when it starts).
  extendInfo: { LSUIElement: true },
  extraResource: [backendBundle], // → SuJu.app/Contents/Resources/suju-backend/
  quiet: true,
});

console.log('Packaged:', paths.join(', '));
