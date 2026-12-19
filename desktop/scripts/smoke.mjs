// `npm run smoke`: start the PACKAGED app with --smoke-test.
//
// It opens NO visible window: the app makes a hidden, off-screen window, loads
// SuJu with the real Rive runtime, checks every view-model name, prints a
// one-line JSON report and quits. Exit code 0 = all good.
//
// Run `npm run package` first. (The packaged app is a menu-bar app, so it
// doesn't even show a Dock icon while it runs.)
import { spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const out = path.join(root, 'out', `SuJu-${process.platform}-${process.arch}`);
const exe =
  process.platform === 'darwin'
    ? path.join(out, 'SuJu.app', 'Contents', 'MacOS', 'SuJu')
    : path.join(out, process.platform === 'win32' ? 'SuJu.exe' : 'SuJu');

if (!existsSync(exe)) {
  console.error(`Not found: ${exe}\nRun "npm run package" first.`);
  process.exit(2);
}

const child = spawn(exe, ['--smoke-test'], { stdio: ['ignore', 'pipe', 'pipe'] });
let output = '';
child.stdout.on('data', (chunk) => (output += chunk));
child.stderr.on('data', (chunk) => (output += chunk));
const killer = setTimeout(() => child.kill('SIGKILL'), 45_000);

child.on('close', (code) => {
  clearTimeout(killer);
  const line = output.split('\n').find((l) => l.startsWith('SUJU_SMOKE_REPORT '));
  if (!line) {
    console.error('No report. App output:\n' + output);
    process.exit(1);
  }
  const report = JSON.parse(line.slice('SUJU_SMOKE_REPORT '.length));
  console.log(JSON.stringify(report, null, 2));
  process.exit(code ?? 1);
});
