import path from 'node:path';
import process from 'node:process';

export function buildViteServerOptions(env = process.env) {
  const isPreview = env.VITE_PREVIEW_MODE === '1';
  return {
    host: isPreview ? '0.0.0.0' : '127.0.0.1',
    allowedHosts: isPreview ? true : ['localhost', '127.0.0.1'],
    fs: {
      strict: true,
      deny: ['.env', '.env.*', '*.{crt,pem}', '**/.git/**', '**/.local/**', '**/session.token', '**/*.db', '**/*.sqlite*'],
    },
  };
}

// Launch package CLIs through Node directly rather than Windows .cmd shims.
// Passing paths as argv entries keeps project folders containing spaces intact.
export function buildDevCommands(root, nodeExecutable = process.execPath) {
  return {
    electron: {
      command: nodeExecutable,
      args: [path.join(root, 'node_modules', 'electron', 'cli.js'), '.'],
    },
  };
}

export function getLocalDevUrl(resolvedUrls) {
  const candidates = resolvedUrls?.local ?? [];
  const selected = candidates.find(candidate => {
    try { return new URL(candidate).hostname === '127.0.0.1'; } catch { return false; }
  });
  if (!selected) throw new Error('Vite не повідомив локальну адресу 127.0.0.1.');
  const url = new URL(selected);
  if (url.protocol !== 'http:') throw new Error('Для локального Vite очікується HTTP loopback адреса.');
  return url.origin;
}
