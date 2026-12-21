export function buildViteServerOptions(env = process.env) {
  const isPreview = env.VITE_PREVIEW_MODE === '1';
  return {
    host: isPreview ? '0.0.0.0' : '127.0.0.1',
    allowedHosts: isPreview ? true : ['localhost', '127.0.0.1'],
  };
}
