import { spawn } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import process from 'node:process';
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
  // Без `npm install` статичний імпорт vite падав із сирим стек-трейсом
  // ERR_MODULE_NOT_FOUND — перевіряємо залежності заздалегідь і кажемо прямо.
  if (!fs.existsSync(path.join(root, 'node_modules', 'vite', 'package.json'))) {
    throw new Error('DEPS_MISSING');
  }
  const { createServer } = await import('vite');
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
  if (error.message === 'DEPS_MISSING') {
    console.error('Не встановлено залежності Node (немає node_modules/vite). '
      + 'Запустіть SETUP.bat у корені проєкту (він також поставить Python-пакети у .venv), '
      + 'потім START.bat. Або вручну: npm install — потім npm run dev.');
  } else {
    console.error(`Не вдалося запустити сервер розробки: ${error.message}`);
  }
  await shutdown(1);
}
