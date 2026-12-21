import { spawn } from 'node:child_process';
import path from 'node:path';
import process from 'node:process';
import { setTimeout as delay } from 'node:timers/promises';

const root = process.cwd();
const win = process.platform === 'win32';
const npm = win ? 'npm.cmd' : 'npm';
const electronBin = path.join(root, 'node_modules', '.bin', win ? 'electron.cmd' : 'electron');
const children = [];
let shuttingDown = false;

function shutdown(code = 0) {
  if (shuttingDown) return;
  shuttingDown = true;
  for (const child of children) if (!child.killed) child.kill();
  process.exit(code);
}

function run(command, args, options = {}) {
  const child = spawn(command, args, {
    cwd: root,
    stdio: 'inherit',
    env: { ...process.env, ...options.env },
    shell: win,
  });
  children.push(child);
  child.once('error', error => {
    console.error(`Не вдалося запустити компонент: ${error.message}`);
    shutdown(1);
  });
  child.once('exit', (code, signal) => {
    if (shuttingDown) return;
    if (options.stopOnExit || (code !== 0 && code !== null)) shutdown(code ?? 1);
    else if (signal) shutdown(1);
  });
  return child;
}

process.on('SIGINT', () => shutdown(0));
process.on('SIGTERM', () => shutdown(0));

// Electron Main Process is the only owner of the backend and session token.
// Vite is loopback-only and does not proxy protected API requests.
const vite = run(npm, ['run', 'dev:web', '--', '--strictPort']);
let ready = false;
for (let attempt = 0; attempt < 80 && !ready; attempt += 1) {
  if (vite.exitCode !== null) break;
  try {
    const response = await fetch('http://127.0.0.1:5173', { signal: AbortSignal.timeout(500) });
    ready = response.ok;
  } catch {}
  if (!ready) await delay(250);
}
if (!ready) {
  console.error('Vite не запустився. Перевірте Node.js залежності та порт 5173.');
  shutdown(1);
}
run(electronBin, ['.'], { env: { VITE_DEV_SERVER_URL: 'http://localhost:5173' }, stopOnExit: true });
