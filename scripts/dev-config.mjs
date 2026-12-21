import path from 'node:path';
import process from 'node:process';

export function buildViteServerOptions(env = process.env) {
  const isPreview = env.VITE_PREVIEW_MODE === '1';
  return {
    host: isPreview ? '0.0.0.0' : '127.0.0.1',
    allowedHosts: isPreview ? true : ['localhost', '127.0.0.1'],
  };
}

// Launch package CLIs through Node directly rather than Windows .cmd shims.
// Passing paths as argv entries keeps project folders containing spaces intact.
export function buildDevCommands(root, nodeExecutable = process.execPath) {
  return {
    vite: {
      command: nodeExecutable,
      args: [path.join(root, 'node_modules', 'vite', 'bin', 'vite.js'), '--strictPort'],
    },
    electron: {
      command: nodeExecutable,
      args: [path.join(root, 'node_modules', 'electron', 'cli.js'), '.'],
    },
  };
}
