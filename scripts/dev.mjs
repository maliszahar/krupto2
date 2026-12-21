import { spawn } from 'node:child_process';
import path from 'node:path';
import process from 'node:process';
import { createServer } from 'vite';
import { buildDevCommands, getLocalDevUrl } from './dev-config.mjs';

const root = process.cwd();
const commands = buildDevCommands(root);
const children = [];
let viteServer;
let shuttingDown = false;

async function shutdown(code = 0) {
  if (shuttingDown) return;
  shuttingDown = true;
  for (const child of children) if (!child.killed) child.kill();
  try { await viteServer?.close(); } catch (error) {
    console.error(`Не вдалося коректно зупинити Vite: ${error.message}`);
  }
  process.exit(code);
}

function run(command, args, options = {}) {
  const child = spawn(command, args, {
    cwd: root,
    stdio: 'inherit',
    env: { ...process.env, ...options.env },
    shell: false,
  });
  children.push(child);
  child.once('error', error => {
    console.error(`Не вдалося запустити компонент: ${error.message}`);
    void shutdown(1);
  });
  child.once('exit', (code, signal) => {
    if (shuttingDown) return;
    if (options.stopOnExit || (code !== 0 && code !== null)) void shutdown(code ?? 1);
    else if (signal) void shutdown(1);
  });
  return child;
}

process.on('SIGINT', () => { void shutdown(0); });
process.on('SIGTERM', () => { void shutdown(0); });

try {
  // Electron Main remains the sole owner of the backend/session token.
  // Vite binds to loopback and automatically chooses the next free port if needed.
  viteServer = await createServer({
    configFile: path.join(root, 'vite.config.ts'),
    server: { port: 5173, strictPort: false },
  });
  await viteServer.listen();
  const devUrl = getLocalDevUrl(viteServer.resolvedUrls);
  console.log('\nЛокальний Vite-сервер готовий:');
  viteServer.printUrls();
  run(commands.electron.command, commands.electron.args, {
    env: { VITE_DEV_SERVER_URL: devUrl },
    stopOnExit: true,
  });
} catch (error) {
  console.error(`Не вдалося запустити сервер розробки: ${error.message}`);
  await shutdown(1);
}
