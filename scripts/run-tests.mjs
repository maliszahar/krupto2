import { spawnSync } from 'node:child_process';
import path from 'node:path';
import process from 'node:process';

const forwarded = process.argv.slice(2).filter(arg => arg !== '--run');
const vitestCli = path.resolve('node_modules/vitest/vitest.mjs');
const commands = [
  [process.execPath, [vitestCli, 'run', 'frontend/src', ...forwarded]],
  [process.execPath, ['--test', 'test/security.test.mjs', 'test/electron-runtime.test.mjs', 'test/keep-awake.test.mjs', 'test/desktop-init-order.test.mjs']],
];
for (const [command, args] of commands) {
  const result = spawnSync(command, args, { stdio: 'inherit', cwd: process.cwd() });
  if (result.error) {
    console.error(result.error.message);
    process.exit(1);
  }
  if (result.status !== 0) process.exit(result.status ?? 1);
}
