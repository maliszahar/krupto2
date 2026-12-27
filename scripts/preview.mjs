import { spawn } from 'node:child_process';
import process from 'node:process';

// Public sandbox preview shows the interface only. It intentionally does not
// start a protected backend and never injects a session token into a network proxy.
const command = process.platform === 'win32' ? 'npm.cmd' : 'npm';
const child = spawn(command, ['run', 'dev:web', '--', '--strictPort'], {
  cwd: process.cwd(),
  stdio: 'inherit',
  env: { ...process.env, VITE_PREVIEW_MODE: '1', VITE_ENABLE_DEV_PROXY: '0' },
  shell: process.platform === 'win32',
});
child.once('error', error => { console.error(error.message); process.exitCode = 1; });
child.once('exit', code => { process.exitCode = code ?? 1; });
process.on('SIGINT', () => child.kill());
process.on('SIGTERM', () => child.kill());
